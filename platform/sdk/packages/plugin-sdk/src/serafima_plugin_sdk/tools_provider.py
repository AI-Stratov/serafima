"""Canonical tools.list.v1 and tools.call.v1 dispatcher for tool-owning plugins."""

from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import cast

from serafima_plugin_api import CallContext, ConfigError, JsonObject, ServiceError
from serafima_plugin_api.context import canonical_json, json_copy

from .contracts.action_gate import ActionNotAppliedError
from .contracts.tools import (
    validate_call_v1_input,
    validate_list_v1_input,
    validate_tool_spec,
)

ToolHandler = Callable[
    [JsonObject, CallContext | None],
    JsonObject | Awaitable[JsonObject],
]


class ToolProviderRouter:
    def __init__(
        self,
        specs: Sequence[JsonObject],
        handlers: Mapping[str, ToolHandler],
        *,
        unknown_tool_message: str = "Неизвестный инструмент",
    ) -> None:
        validated_specs: list[JsonObject] = []
        spec_names: list[str] = []
        for idx, spec in enumerate(specs):
            checked = json_copy(validate_tool_spec(spec, f"specs[{idx}]"))
            name = cast(str, checked["name"])
            if name in spec_names:
                raise ConfigError(f"Дубликат спецификации инструмента: {name}")
            spec_names.append(name)
            validated_specs.append(checked)
        if set(spec_names) != set(handlers):
            raise ConfigError("Набор обработчиков не совпадает со списком спецификаций")
        self._specs: tuple[JsonObject, ...] = tuple(validated_specs)
        self._handlers: dict[str, ToolHandler] = dict(handlers)
        self._unknown_tool_message = unknown_tool_message

    @property
    def tool_names(self) -> tuple[str, ...]:
        return tuple(cast(str, spec["name"]) for spec in self._specs)

    async def list(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        try:
            validate_list_v1_input(payload, "input")
        except ConfigError as exc:
            raise ServiceError("bad_request", str(exc), {}) from exc
        return {"tools": [json_copy(spec) for spec in self._specs]}

    async def call(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        try:
            value = validate_call_v1_input(payload, "input")
        except ConfigError as exc:
            raise ServiceError("bad_request", str(exc), {}) from exc
        name = cast(str, value["name"])
        arguments = cast(JsonObject, value["arguments"])
        handler = self._handlers.get(name)
        if handler is None:
            return {
                "status": "error",
                "code": "unknown_tool",
                "message": self._unknown_tool_message,
                "execution_state": "rejected_before_execution",
            }
        try:
            outcome = handler(arguments, context)
            data = await outcome if inspect.isawaitable(outcome) else outcome
        except ActionNotAppliedError as exc:
            return {
                "status": "error",
                "code": exc.code,
                "message": exc.message,
                "execution_state": "rejected_before_execution",
            }
        except ServiceError as exc:
            exec_state = (
                "ambiguous_execution_timeout"
                if "timeout" in exc.code or exc.code == "outcome_unknown"
                else "failed_during_execution"
            )
            return {
                "status": "error",
                "code": exc.code,
                "message": exc.message,
                "execution_state": exec_state,
            }
        return {"status": "ok", "content": canonical_json(data)}

    def provides_entries(self) -> dict[str, Callable[..., Awaitable[JsonObject]]]:
        return {
            "tools.list.v1": self.list,
            "tools.call.v1": self.call,
        }
