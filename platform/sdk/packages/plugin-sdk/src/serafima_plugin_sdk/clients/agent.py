from __future__ import annotations

from typing import TYPE_CHECKING, cast

from serafima_plugin_api.context import CallContext, JsonObject

from ..contracts.agent import (
    _history_call_ids,
    validate_execute_input,
    validate_execute_output,
    validate_execute_v1_input,
)
from ._service import call

if TYPE_CHECKING:
    from . import Caller


class AgentClient:
    def __init__(self, caller: Caller) -> None:
        self._caller = caller

    async def execute(
        self, messages: list[JsonObject], context: CallContext | None = None
    ) -> JsonObject:
        payload = cast(JsonObject, {"messages": messages})
        return await call(
            self._caller,
            payload,
            context,
            validate_execute_input,
            lambda result, where: validate_execute_output(
                result, where, used_ids=_history_call_ids(messages)
            ),
            "agent_protocol_error",
        )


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
        return await call(
            self._caller,
            payload,
            context,
            validate_execute_v1_input,
            lambda result, where: validate_execute_output(
                result, where, used_ids=_history_call_ids(messages)
            ),
            "agent_protocol_error",
        )
