from __future__ import annotations

from typing import TYPE_CHECKING, cast

from serafima_plugin_api import ConfigError, ServiceError
from serafima_plugin_api.context import CallContext, JsonObject, json_copy

from ..contracts.agent import (
    _history_call_ids,
    validate_execute_input,
    validate_execute_output,
    validate_execute_v1_input,
)

if TYPE_CHECKING:
    from . import Caller


class AgentClient:
    def __init__(self, caller: Caller) -> None:
        self._caller = caller

    async def execute(
        self, messages: list[JsonObject], context: CallContext | None = None
    ) -> JsonObject:
        payload = cast(JsonObject, {"messages": messages})
        try:
            validate_execute_input(payload, "input")
            outbound = json_copy(payload)
        except (ConfigError, ValueError) as exc:
            raise ServiceError("bad_request", str(exc), {}) from exc
        result = await self._caller(outbound, context)
        try:
            validate_execute_output(
                result, "output", used_ids=_history_call_ids(messages)
            )
        except ConfigError as exc:
            raise ServiceError("agent_protocol_error", str(exc), {}) from exc
        return result


class AgentV1Client:
    def __init__(self, caller: Caller) -> None:
        self._caller = caller

    async def execute_v1(
        self,
        messages: list[JsonObject],
        invocation_context: JsonObject | None,
        context: CallContext | None = None,
    ) -> JsonObject:
        payload = cast(
            JsonObject,
            {"messages": messages, "invocation_context": invocation_context},
        )
        try:
            validate_execute_v1_input(payload, "input")
            outbound = json_copy(payload)
        except (ConfigError, ValueError) as exc:
            raise ServiceError("bad_request", str(exc), {}) from exc
        result = await self._caller(outbound, context)
        try:
            validate_execute_output(
                result, "output", used_ids=_history_call_ids(messages)
            )
        except ConfigError as exc:
            raise ServiceError("agent_protocol_error", str(exc), {}) from exc
        return result
