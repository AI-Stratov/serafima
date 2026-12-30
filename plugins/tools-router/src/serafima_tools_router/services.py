"""Configured tool ownership with bounded optional catalog reads and MCP bridges."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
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

from .mcp_adapter import McpClient, McpServerSpec

ALIAS_RE = re.compile(r"[a-z][a-z0-9_]*\Z")
SECONDS = 1.0
_TOOL_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}\Z")


@dataclass(frozen=True)
class Provider:
    alias: str
    optional: bool
    names: tuple[str, ...]


def parse_providers(config: JsonObject) -> tuple[Provider, ...]:
    allowed_keys = {"providers", "mcp_servers"}
    if (
        not isinstance(config, dict)
        or not set(config).issubset(allowed_keys)
        or "providers" not in config
        or not isinstance(config["providers"], list)
        or not 1 <= len(config["providers"]) <= 64
    ):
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


class RouterServices:
    def __init__(
        self,
        providers: tuple[Provider, ...],
        env: PluginEnv,
        mcp_servers: tuple[McpServerSpec, ...] = (),
    ) -> None:
        self.providers = providers
        self._env = env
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
            McpClient(spec) for spec in mcp_servers
        )
        self._mcp_routes: dict[str, McpClient] = {}

    async def close(self) -> None:
        for client in self._mcp_clients:
            await client.close()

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
            result = await mcp_client.call_tool(
                name, cast(JsonObject, request["arguments"])
            )
            try:
                return json_copy(result)
            except ValueError as exc:
                raise ServiceError(
                    "tools_protocol_error", "Ответ MCP tool не является JSON", {}
                ) from exc
        return {
            "status": "error",
            "code": "unknown_tool",
            "message": "Неизвестный инструмент",
        }
