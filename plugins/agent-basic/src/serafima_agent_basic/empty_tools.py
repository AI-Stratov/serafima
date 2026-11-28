from __future__ import annotations

from serafima_plugin_api import (
    CallContext,
    ConfigError,
    JsonObject,
    PluginEnv,
    ServiceError,
)
from serafima_plugin_sdk import validate_call_input


class EmptyToolsPlugin:
    api_version = "0.1"
    plugin_id = "serafima.agent-basic.empty-tools"
    requires: dict[str, str] = {}
    contributions: tuple = ()

    def __init__(self) -> None:
        self.provides = {"tools.list.v0": self._list, "tools.call.v0": self._call}

    async def open(self) -> None:
        pass

    async def close(self) -> None:
        pass

    async def _list(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        if not isinstance(payload, dict) or payload:
            raise ServiceError("bad_request", "list принимает пустой объект", {})
        return {"tools": []}

    async def _call(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        try:
            validated = validate_call_input(payload, "input")
        except (ConfigError, ValueError) as exc:
            raise ServiceError("bad_request", str(exc), {}) from exc
        return {
            "status": "error",
            "code": "unknown_tool",
            "message": f"неизвестный инструмент: {validated['name']}",
        }


def create(config: JsonObject, env: PluginEnv) -> EmptyToolsPlugin:
    if not isinstance(config, dict) or config:
        raise ConfigError("config должен быть пустым объектом")
    return EmptyToolsPlugin()
