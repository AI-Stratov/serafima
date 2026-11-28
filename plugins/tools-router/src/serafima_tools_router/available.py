"""Configured tool ownership with bounded optional catalog reads."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import cast

from serafima_plugin_api import (
    CallContext,
    ConfigError,
    JsonObject,
    PluginEnv,
    ServiceError,
)
from serafima_plugin_sdk import validate_tools_list_v2_output
from serafima_plugin_api.context import json_copy
from serafima_plugin_sdk import (
    validate_call_v1_input,
    validate_list_v1_input,
    validate_tool_spec,
)

from .plugin import ToolsRouterPlugin, _ALIAS
from .services import RouterServices

SECONDS = 1.0


@dataclass(frozen=True)
class Provider:
    alias: str
    optional: bool
    names: tuple[str, ...]


def _providers(config: JsonObject) -> tuple[Provider, ...]:
    if (
        set(config) != {"providers"}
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
    def __init__(self, providers: tuple[Provider, ...], env: PluginEnv) -> None:
        super().__init__(tuple(row.alias for row in providers), env)
        self.providers = providers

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
        tools: list[JsonObject] = []
        providers: list[JsonObject] = []
        for row in self.providers:
            reason = self._reason(owners[row.alias]) if row.optional else None
            response: JsonObject | None = None
            if reason is None:
                if not row.optional:
                    response = await self._clients[row.alias].list_v1(
                        cast(JsonObject | None, request["invocation_context"]), context
                    )
                elif asyncio.get_running_loop().time() >= deadline:
                    reason = {"code": "read_deadline", "area_id": None}
                else:
                    timeout = asyncio.timeout_at(deadline)
                    owner_timeout = False
                    try:
                        async with timeout:
                            try:
                                response = await self._clients[row.alias].list_v1(
                                    cast(
                                        JsonObject | None, request["invocation_context"]
                                    ),
                                    context,
                                )
                            except TimeoutError:
                                owner_timeout = True
                                raise
                            if asyncio.get_running_loop().time() >= deadline:
                                response = None
                                reason = {"code": "read_deadline", "area_id": None}
                    except TimeoutError:
                        if owner_timeout or not timeout.expired():
                            raise
                        reason = {"code": "read_deadline", "area_id": None}
            if response is not None:
                specs = cast(list[JsonObject], response["tools"])
                if [spec["name"] for spec in specs] != list(row.names):
                    raise ServiceError(
                        "tools_protocol_error",
                        "Каталог не совпадает с владельцем инструментов",
                        {},
                    )
                tools.extend(specs)
            providers.append(
                {
                    "provider_instance_id": owners[row.alias],
                    "tool_names": list(row.names),
                    "status": "available" if response is not None else "unavailable",
                    "reason": reason,
                }
            )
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
        if row is None:
            return {
                "status": "error",
                "code": "unknown_tool",
                "message": "Неизвестный инструмент",
            }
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


def create(config: JsonObject, env: PluginEnv) -> ToolsRouterPlugin:
    services = AvailableRouter(_providers(config), env)
    plugin = ToolsRouterPlugin(services, ())
    del plugin.provides["tools.list.v1"]
    plugin.provides["tools.list.v2"] = services.list
    return plugin
