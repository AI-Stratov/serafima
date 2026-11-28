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
from serafima_plugin_sdk import validate_sc_collect_input, validate_sc_collect_output


class StaticContextPlugin:
    api_version = "0.1"
    plugin_id = "serafima.assistant.static-context"
    requires: dict[str, str] = {}
    contributions: tuple = ()

    def __init__(self, config: JsonObject) -> None:
        self._output = json_copy(validate_sc_collect_output(config, "config"))
        self._chars = sum(
            len(block["source_ref"]) + len(block["text"])
            for block in cast("list[JsonObject]", self._output["blocks"])
        )
        self.provides = {"assistant.context.collect.v1": self._collect}

    async def open(self) -> None:
        pass

    async def close(self) -> None:
        pass

    async def _collect(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        try:
            validated = validate_sc_collect_input(payload, "input")
        except (ConfigError, ValueError) as exc:
            raise ServiceError("bad_request", str(exc), {}) from exc
        if self._chars > cast(int, validated["max_chars"]):
            raise ServiceError(
                "assistant_context_limit",
                "настроенный контекст превышает max_chars",
                {},
            )
        return json_copy(self._output)


def create(config: JsonObject, env: PluginEnv) -> StaticContextPlugin:
    return StaticContextPlugin(config)
