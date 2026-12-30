"""Configured tool ownership with bounded optional catalog reads and MCP bridges."""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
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
    validate_call_v1_input,
    validate_list_v1_input,
    validate_tool_spec,
    validate_tools_list_v2_output,
)

from .mcp_adapter import McpClient, McpServerSpec, parse_mcp_servers
from .plugin import ToolsRouterPlugin, _ALIAS
from .services import RouterServices

SECONDS = 1.0
_TOOL_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}\Z")


@dataclass(frozen=True)
class Provider:
    alias: str
    optional: bool
    names: tuple[str, ...]


def _providers(config: JsonObject) -> tuple[Provider, ...]:
    allowed_keys = {"providers", "mcp_servers"}
    if (
        not set(config).issubset(allowed_keys)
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
            or not _ALIAS.fullmatch(alias)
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


class AvailableRouter(RouterServices):
    def __init__(
        self,
        providers: tuple[Provider, ...],
        env: PluginEnv,
        mcp_servers: tuple[McpServerSpec, ...] = (),
    ) -> None:
        super().__init__(tuple(row.alias for row in providers), env)
        self.providers = providers
        self._mcp_clients: tuple[McpClient, ...] = tuple(
            McpClient(spec) for spec in mcp_servers
        )
        self._mcp_routes: dict[str, McpClient] = {}

    async def close(self) -> None:
        for client in self._mcp_clients:
            await client.close()

    def _owners(self) -> dict[str, str]:
        self._bindings()
        own = next(
            row
            for row in cast(
                list[JsonObject], self._env.composition().to_json()["instances"]
            )
            if row["instance_id"] == self._env.instance_id
        )
        bindings = cast(JsonObject, own["bindings"])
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
        owners = self._owners()
        deadline = asyncio.get_running_loop().time() + SECONDS
        invocation = cast(JsonObject | None, request["invocation_context"])

        async def read(row: Provider) -> tuple[JsonObject | None, JsonObject | None]:
            client = self._clients[row.alias]
            if not row.optional:
                return await client.list_v1(invocation, context), None
            reason = self._reason(owners[row.alias])
            if reason is not None:
                return None, reason
            timeout = asyncio.timeout_at(deadline)
            try:
                async with timeout:
                    response = await client.list_v1(invocation, context)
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
                specs = cast(list[JsonObject], response["tools"])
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
                name = cast(str, spec["name"])
                if not _TOOL_NAME_RE.fullmatch(name):
                    continue
                if name in claimed_names or name in alias_routes:
                    continue
                claimed_names.add(name)
                alias_routes[name] = mcp_client
                accepted_names.append(name)
                tools.append(spec)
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
        validate_tools_list_v2_output(output, "output")
        return output

    async def call(self, payload: JsonObject, context: CallContext) -> JsonObject:
        try:
            request = json_copy(validate_call_v1_input(payload, "input"))
        except (ConfigError, ValueError) as exc:
            raise ServiceError("bad_request", str(exc), {}) from exc
        owners = self._owners()
        name = cast(str, request["name"])
        row = next((row for row in self.providers if name in row.names), None)
        if row is not None:
            if row.optional and self._reason(owners[row.alias]) is not None:
                return {
                    "status": "error",
                    "code": "unavailable",
                    "message": "Возможность временно недоступна",
                }
            return await self._clients[row.alias].call_v1(
                name,
                cast(JsonObject, request["arguments"]),
                cast(str, request["tool_call_id"]),
                cast(JsonObject | None, request["invocation_context"]),
                context,
            )
        mcp_client = self._mcp_routes.get(name)
        if mcp_client is not None:
            return await mcp_client.call_tool(
                name, cast(JsonObject, request["arguments"])
            )
        return {
            "status": "error",
            "code": "unknown_tool",
            "message": "Неизвестный инструмент",
        }


def create(config: JsonObject, env: PluginEnv) -> ToolsRouterPlugin:
    mcp_specs = parse_mcp_servers(config.get("mcp_servers"))
    services = AvailableRouter(_providers(config), env, mcp_servers=mcp_specs)
    plugin = ToolsRouterPlugin(services, (), close_hook=services.close)
    del plugin.provides["tools.list.v1"]
    plugin.provides["tools.list.v2"] = services.list
    return plugin
