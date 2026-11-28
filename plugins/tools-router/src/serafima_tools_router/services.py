from __future__ import annotations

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
    Caller,
    ToolsV1Client,
    validate_call_v1_input,
    validate_list_v1_input,
)


class RouterServices:
    def __init__(self, providers: tuple[str, ...], env: PluginEnv) -> None:
        self._providers = providers
        self._env = env
        self.requires = {
            f"{alias}_{operation}": f"tools.{operation}.v1"
            for alias in providers
            for operation in ("list", "call")
        }
        self._clients = {
            alias: ToolsV1Client(
                self._caller(f"{alias}_list"), self._caller(f"{alias}_call")
            )
            for alias in providers
        }

    def _caller(self, alias: str) -> Caller:
        async def call(payload: JsonObject, context: CallContext | None) -> JsonObject:
            return await self._env.call(alias, payload, context)

        return call

    def _bindings(self) -> None:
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
        for alias in self._providers:
            listed = bindings.get(f"{alias}_list")
            if not listed or listed != bindings.get(f"{alias}_call"):
                raise ServiceError(
                    "tools_configuration_error",
                    f"bindings {alias}_list и {alias}_call должны указывать на один provider",
                    {},
                )

    async def _catalog(
        self, envelope: JsonObject | None, context: CallContext
    ) -> tuple[list[JsonObject], dict[str, ToolsV1Client]]:
        self._bindings()
        tools: list[JsonObject] = []
        routes: dict[str, ToolsV1Client] = {}
        for alias in self._providers:
            client = self._clients[alias]
            response = await client.list_v1(envelope, context)
            try:
                copied = json_copy(response)
            except ValueError as exc:
                raise ServiceError(
                    "tools_protocol_error", "Каталог provider не является JSON", {}
                ) from exc
            for tool in cast(list[JsonObject], copied["tools"]):
                name = cast(str, tool["name"])
                if name in routes:
                    raise ServiceError(
                        "tools_protocol_error", f"Повтор имени инструмента: {name}", {}
                    )
                tools.append(tool)
                routes[name] = client
        return tools, routes

    async def list(self, payload: JsonObject, context: CallContext) -> JsonObject:
        try:
            copied = json_copy(validate_list_v1_input(payload, "input"))
        except (ConfigError, ValueError) as exc:
            raise ServiceError("bad_request", str(exc), {}) from exc
        tools, _routes = await self._catalog(
            cast(JsonObject | None, copied["invocation_context"]), context
        )
        return {"tools": cast(list, tools)}

    async def call(self, payload: JsonObject, context: CallContext) -> JsonObject:
        try:
            copied = json_copy(validate_call_v1_input(payload, "input"))
        except (ConfigError, ValueError) as exc:
            raise ServiceError("bad_request", str(exc), {}) from exc
        envelope = cast(JsonObject | None, copied["invocation_context"])
        _tools, routes = await self._catalog(envelope, context)
        name = cast(str, copied["name"])
        client = routes.get(name)
        if client is None:
            return {
                "status": "error",
                "code": "unknown_tool",
                "message": f"Неизвестный инструмент: {name}",
            }
        result = await client.call_v1(
            name,
            cast(JsonObject, copied["arguments"]),
            cast(str, copied["tool_call_id"]),
            envelope,
            context,
        )
        try:
            return json_copy(result)
        except ValueError as exc:
            raise ServiceError(
                "tools_protocol_error", "Ответ provider не является JSON", {}
            ) from exc
