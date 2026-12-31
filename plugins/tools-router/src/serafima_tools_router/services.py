"""Configured tool ownership with bounded optional catalog reads and MCP bridges."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path
import re
from typing import cast

from serafima_plugin_api import (
    CallContext,
    ConfigError,
    JsonObject,
    PluginEnv,
    ServiceError,
)
from serafima_plugin_api.context import json_copy
from serafima_plugin_sdk import (
    ToolsV1Client,
    validate_call_v1_input,
    validate_list_v1_input,
    validate_tool_spec,
    validate_tools_list_v2_output,
)
from serafima_plugin_sdk.bindings import bind_caller
from serafima_plugin_sdk.intent_ledger import (
    GateEvalMode,
    ProvenanceTaint,
    TrustedIntentLedger,
    evaluate_deterministic_gate,
)

from .idempotency import ToolIdempotencyGuard, make_tool_intent_key
from .mcp_adapter import McpClient, McpServerSpec, has_file_read_tool

ALIAS_RE = re.compile(r"[a-z][a-z0-9_]*\Z")
SECONDS = 1.0
_TOOL_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}\Z")
_GATE_MODES = ("off", "taint_only", "intent_ledger")


@dataclass(frozen=True)
class Provider:
    alias: str
    optional: bool
    names: tuple[str, ...]


def parse_providers(config: JsonObject) -> tuple[Provider, ...]:
    allowed_keys = {
        "providers",
        "mcp_servers",
        "gate_mode",
        "idempotency_guard",
        "microcompact",
        "offload_dir",
    }
    if (
        not isinstance(config, dict)
        or not set(config).issubset(allowed_keys)
        or "providers" not in config
        or not isinstance(config["providers"], list)
        or len(config["providers"]) > 64
    ):
        raise ConfigError("Укажите владельцев инструментов")
    has_mcp = isinstance(config.get("mcp_servers"), list) and bool(
        config["mcp_servers"]
    )
    if not config["providers"] and not has_mcp:
        raise ConfigError("Укажите владельцев инструментов")
    values: list[Provider] = []
    aliases: set[str] = set()
    names: set[str] = set()
    for raw in config["providers"]:
        if not isinstance(raw, dict) or set(raw) != {"alias", "optional", "tool_names"}:
            raise ConfigError("Некорректный владелец инструментов")
        alias, optional, local = raw["alias"], raw["optional"], raw["tool_names"]
        if (
            not isinstance(alias, str)
            or not ALIAS_RE.fullmatch(alias)
            or alias in aliases
            or type(optional) is not bool
            or not isinstance(local, list)
            or not local
        ):
            raise ConfigError("Некорректный владелец инструментов")
        for name in local:
            validate_tool_spec(
                {
                    "name": name,
                    "description": "Возможность",
                    "input_schema": {"type": "object"},
                },
                "config",
            )
            if not isinstance(name, str) or name in names:
                raise ConfigError("Имя инструмента имеет нескольких владельцев")
            names.add(name)
        aliases.add(alias)
        values.append(Provider(alias, optional, tuple(cast(list[str], local))))
    if len(names) > 512:
        raise ConfigError("Слишком много инструментов")
    return tuple(values)


def parse_router_options(
    config: JsonObject, *, default_state_dir: Path | None = None
) -> tuple[GateEvalMode, bool, bool, Path | None]:
    raw_gate = config.get("gate_mode", "intent_ledger")
    if not isinstance(raw_gate, str) or raw_gate not in _GATE_MODES:
        raise ConfigError("gate_mode должен быть off, taint_only или intent_ledger")
    raw_idem = config.get("idempotency_guard", True)
    if type(raw_idem) is not bool:
        raise ConfigError("idempotency_guard должен быть булевым")
    raw_micro = config.get("microcompact", True)
    if type(raw_micro) is not bool:
        raise ConfigError("microcompact должен быть булевым")
    raw_offload = config.get("offload_dir")
    offload_dir: Path | None = None
    if raw_offload is not None:
        if not isinstance(raw_offload, str) or not raw_offload.strip():
            raise ConfigError("offload_dir должен быть непустой строкой или null")
        offload_dir = Path(raw_offload).resolve()
    elif raw_micro and default_state_dir is not None:
        offload_dir = default_state_dir / "tool-outputs"
    return cast(GateEvalMode, raw_gate), raw_idem, raw_micro, offload_dir


class RouterServices:
    def __init__(
        self,
        providers: tuple[Provider, ...],
        env: PluginEnv,
        mcp_servers: tuple[McpServerSpec, ...] = (),
        *,
        gate_mode: GateEvalMode = "intent_ledger",
        idempotency_guard: bool = True,
        microcompact: bool = True,
        offload_dir: Path | None = None,
    ) -> None:
        self.providers = providers
        self._env = env
        self._gate_mode: GateEvalMode = gate_mode
        self._idempotency_enabled = idempotency_guard
        self._guard: ToolIdempotencyGuard | None = (
            ToolIdempotencyGuard(env.state_dir / "tool_idempotency.sqlite3")
            if idempotency_guard and mcp_servers
            else None
        )
        self.requires = {
            f"{row.alias}_{operation}": f"tools.{operation}.v1"
            for row in providers
            for operation in ("list", "call")
        }
        self._clients = {
            row.alias: ToolsV1Client(
                bind_caller(env, f"{row.alias}_list"),
                bind_caller(env, f"{row.alias}_call"),
            )
            for row in providers
        }
        self._mcp_clients: tuple[McpClient, ...] = tuple(
            McpClient(
                spec,
                offload_dir=offload_dir,
                microcompact=microcompact,
            )
            for spec in mcp_servers
        )
        self._mcp_routes: dict[str, McpClient] = {}

    async def close(self) -> None:
        for client in self._mcp_clients:
            await client.close()
        if self._guard is not None:
            self._guard.close()

    def _bindings(self) -> dict[str, str]:
        snapshot = self._env.composition().to_json()
        instances = cast(list[JsonObject], snapshot["instances"])
        own = [
            item for item in instances if item["instance_id"] == self._env.instance_id
        ]
        if len(own) != 1:
            raise ServiceError(
                "tools_configuration_error", "Router отсутствует в composition", {}
            )
        bindings = cast(JsonObject, own[0]["bindings"])
        for row in self.providers:
            listed = bindings.get(f"{row.alias}_list")
            if not listed or listed != bindings.get(f"{row.alias}_call"):
                raise ServiceError(
                    "tools_configuration_error",
                    f"bindings {row.alias}_list и {row.alias}_call должны указывать на один provider",
                    {},
                )
        owners = {
            row.alias: cast(str, bindings[row.alias + "_list"])
            for row in self.providers
        }
        if len(set(owners.values())) != len(owners):
            raise ServiceError(
                "tools_configuration_error", "Владелец инструментов указан дважды", {}
            )
        return owners

    def _reason(self, provider: str) -> JsonObject | None:
        snapshot = self._env.availability().to_json()
        rows = cast(list[JsonObject], snapshot["instances"])
        current = next((row for row in rows if row["instance_id"] == provider), None)
        if current is None:
            raise ServiceError(
                "tools_configuration_error", "Владелец инструментов отсутствует", {}
            )
        if current["status"] == "available":
            return None
        area = next(
            row
            for row in cast(list[JsonObject], snapshot["areas"])
            if row["area_id"] == current["area_id"]
        )
        return {
            "code": (
                "area_unavailable"
                if area["status"] != "available"
                else "instance_unavailable"
            ),
            "area_id": current["area_id"],
        }

    def _has_file_read_capability(self) -> bool:
        active_names: list[str] = []
        for row in self.providers:
            active_names.extend(row.names)
        for tool_name, mcp_client in self._mcp_routes.items():
            if mcp_client.spec.transport == "stdio":
                active_names.append(tool_name)
        return has_file_read_tool(active_names)

    async def list(self, payload: JsonObject, context: CallContext) -> JsonObject:
        try:
            request = json_copy(validate_list_v1_input(payload, "input"))
        except (ConfigError, ValueError) as exc:
            raise ServiceError("bad_request", str(exc), {}) from exc
        owners = self._bindings()
        deadline = asyncio.get_running_loop().time() + SECONDS
        invocation = cast(JsonObject | None, request["invocation_context"])

        async def read(row: Provider) -> tuple[JsonObject | None, JsonObject | None]:
            client = self._clients[row.alias]
            invocation_copy = json_copy(invocation) if invocation is not None else None
            if not row.optional:
                return await client.list_v1(invocation_copy, context), None
            reason = self._reason(owners[row.alias])
            if reason is not None:
                return None, reason
            timeout = asyncio.timeout_at(deadline)
            try:
                async with timeout:
                    response = await client.list_v1(invocation_copy, context)
                    if asyncio.get_running_loop().time() < deadline:
                        return response, None
            except TimeoutError:
                if not timeout.expired():
                    raise
            return None, {"code": "read_deadline", "area_id": None}

        pending = [asyncio.create_task(read(row)) for row in self.providers]
        try:
            results = await asyncio.gather(*pending)
        finally:
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)

        tools: list[JsonObject] = []
        providers: list[JsonObject] = []
        claimed_names: set[str] = set()
        for row, (response, reason) in zip(self.providers, results, strict=True):
            if response is not None:
                try:
                    copied = json_copy(response)
                except ValueError as exc:
                    raise ServiceError(
                        "tools_protocol_error", "Каталог provider не является JSON", {}
                    ) from exc
                specs = cast(list[JsonObject], copied["tools"])
                if [spec["name"] for spec in specs] != list(row.names):
                    raise ServiceError(
                        "tools_protocol_error",
                        "Каталог не совпадает с владельцем инструментов",
                        {},
                    )
                tools.extend(specs)
            claimed_names.update(row.names)
            providers.append(
                {
                    "provider_instance_id": owners[row.alias],
                    "tool_names": list(row.names),
                    "status": "available" if response is not None else "unavailable",
                    "reason": reason,
                }
            )

        mcp_results = await asyncio.gather(
            *(mcp_client.list_tools() for mcp_client in self._mcp_clients)
        )
        merged_routes: dict[str, McpClient] = dict(self._mcp_routes)
        for mcp_client, (mcp_specs, mcp_reason) in zip(
            self._mcp_clients, mcp_results, strict=True
        ):
            provider_id = f"mcp_{mcp_client.spec.alias}"
            if mcp_specs is None:
                providers.append(
                    {
                        "provider_instance_id": provider_id,
                        "tool_names": [f"{provider_id}_tools"],
                        "status": "unavailable",
                        "reason": mcp_reason
                        or {
                            "code": "instance_unavailable",
                            "area_id": provider_id,
                        },
                    }
                )
                continue
            accepted_names: list[str] = []
            alias_routes: dict[str, McpClient] = {}
            for spec in mcp_specs:
                raw_name = spec.get("name")
                if not isinstance(raw_name, str) or not _TOOL_NAME_RE.fullmatch(
                    raw_name
                ):
                    continue
                if raw_name in claimed_names or raw_name in alias_routes:
                    continue
                try:
                    safe_spec = json_copy(validate_tool_spec(spec, "mcp"))
                except (ConfigError, ValueError):
                    continue
                claimed_names.add(raw_name)
                alias_routes[raw_name] = mcp_client
                accepted_names.append(raw_name)
                tools.append(safe_spec)
            merged_routes = {
                k: v for k, v in merged_routes.items() if v is not mcp_client
            }
            merged_routes.update(alias_routes)
            if not accepted_names:
                providers.append(
                    {
                        "provider_instance_id": provider_id,
                        "tool_names": [f"{provider_id}_tools"],
                        "status": "unavailable",
                        "reason": {
                            "code": "instance_unavailable",
                            "area_id": provider_id,
                        },
                    }
                )
                continue
            providers.append(
                {
                    "provider_instance_id": provider_id,
                    "tool_names": accepted_names,
                    "status": "available",
                    "reason": None,
                }
            )
        self._mcp_routes = merged_routes
        file_read_available = self._has_file_read_capability()
        for mcp_client in self._mcp_clients:
            mcp_client.set_file_read_available(file_read_available)

        output: JsonObject = {
            "tools": cast(list, tools),
            "providers": cast(list, providers),
        }
        try:
            validate_tools_list_v2_output(output, "output")
        except ConfigError as exc:
            raise ServiceError("tools_protocol_error", str(exc), {}) from exc
        return output

    async def call(self, payload: JsonObject, context: CallContext) -> JsonObject:
        try:
            request = json_copy(validate_call_v1_input(payload, "input"))
        except (ConfigError, ValueError) as exc:
            raise ServiceError("bad_request", str(exc), {}) from exc
        owners = self._bindings()
        name = cast(str, request["name"])
        row = next((row for row in self.providers if name in row.names), None)
        if row is not None:
            if row.optional and self._reason(owners[row.alias]) is not None:
                return {
                    "status": "error",
                    "code": "unavailable",
                    "execution_state": "rejected_before_execution",
                    "message": "Возможность временно недоступна",
                }
            result = await self._clients[row.alias].call_v1(
                name,
                cast(JsonObject, request["arguments"]),
                cast(str, request["tool_call_id"]),
                cast(JsonObject | None, request["invocation_context"]),
                context,
            )
            try:
                return json_copy(result)
            except ValueError as exc:
                raise ServiceError(
                    "tools_protocol_error", "Ответ provider не является JSON", {}
                ) from exc
        mcp_client = self._mcp_routes.get(name)
        if mcp_client is not None:
            arguments = cast(JsonObject, request["arguments"])
            inv_ctx = cast("JsonObject | None", request["invocation_context"])
            is_mutating = mcp_client.is_mutating_tool(name)
            if is_mutating and self._gate_mode != "off":
                taint = (
                    ProvenanceTaint.from_json(inv_ctx.get("taint"))
                    if isinstance(inv_ctx, dict)
                    else None
                )
                ledger = (
                    TrustedIntentLedger.from_json(inv_ctx.get("trusted_intent"))
                    if isinstance(inv_ctx, dict)
                    else None
                )
                target = str(
                    arguments.get("target")
                    or arguments.get("path")
                    or arguments.get("file_path")
                    or arguments.get("url")
                    or name
                )
                recipient = (
                    str(arguments["recipient"])
                    if isinstance(arguments.get("recipient"), str)
                    else None
                )
                decision = evaluate_deterministic_gate(
                    action_kind=name,
                    target=target,
                    payload=arguments,
                    recipient=recipient,
                    taint=taint,
                    ledger=ledger,
                    mode=self._gate_mode,
                )
                if not decision.allowed:
                    return {
                        "status": "error",
                        "code": "rejected_before_execution",
                        "execution_state": "rejected_before_execution",
                        "message": f"rejected_before_execution: {decision.reason}",
                    }
            intent_key: str | None = None
            if is_mutating and self._idempotency_enabled and self._guard is not None:
                scope_id = (
                    str(
                        inv_ctx.get("turn_id")
                        or inv_ctx.get("run_id")
                        or context.run_id
                    )
                    if isinstance(inv_ctx, dict)
                    else context.run_id
                )
                intent_key = make_tool_intent_key(
                    scope_id=scope_id,
                    tool_name=name,
                    arguments=arguments,
                )
                action, cached = self._guard.reserve(intent_key, name)
                if action == "cached" and cached is not None:
                    return json_copy(cached)
                if action == "blocked_ambiguous":
                    return {
                        "status": "error",
                        "code": "ambiguous_execution_timeout",
                        "execution_state": "ambiguous_execution_timeout",
                        "message": (
                            "Duplicate mutating call blocked after prior ambiguous timeout; "
                            "perform read-back first."
                        ),
                    }
                if action == "in_progress":
                    return {
                        "status": "error",
                        "code": "in_progress",
                        "execution_state": "rejected_before_execution",
                        "message": "Identical mutating tool call is already in flight.",
                    }
            try:
                if isinstance(mcp_client, McpClient):
                    result = await mcp_client.call_tool(
                        name,
                        arguments,
                        allow_file_offload_hint=self._has_file_read_capability(),
                    )
                else:
                    result = await mcp_client.call_tool(name, arguments)
                copied = json_copy(result)
            except ValueError as exc:
                if intent_key is not None and self._guard is not None:
                    self._guard.record_ambiguous(intent_key)
                raise ServiceError(
                    "tools_protocol_error", "Ответ MCP tool не является JSON", {}
                ) from exc
            except BaseException:
                if intent_key is not None and self._guard is not None:
                    self._guard.record_ambiguous(intent_key)
                raise
            if intent_key is not None and self._guard is not None:
                if copied.get("status") == "ok":
                    self._guard.record_success(intent_key, copied)
                elif copied.get("execution_state") == "ambiguous_execution_timeout":
                    self._guard.record_ambiguous(intent_key)
                elif copied.get("execution_state") == "rejected_before_execution":
                    self._guard.release(intent_key)
                else:
                    self._guard.record_ambiguous(intent_key)
            return copied
        return {
            "status": "error",
            "code": "unknown_tool",
            "execution_state": "rejected_before_execution",
            "message": "Неизвестный инструмент",
        }
