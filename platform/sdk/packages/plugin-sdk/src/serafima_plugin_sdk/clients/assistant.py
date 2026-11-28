from __future__ import annotations

from typing import TYPE_CHECKING

from serafima_plugin_api.context import CallContext, JsonObject

from ..contracts.assistant import (
    validate_cancel_output,
    validate_collect_input,
    validate_collect_output,
    validate_history_input,
    validate_history_output,
    validate_process_output,
    validate_submit_input,
    validate_submit_output,
    validate_turn_id_input,
    validate_turn_view,
)
from ._service import call

if TYPE_CHECKING:
    from . import Caller

_PROTOCOL_ERROR = "assistant_protocol_error"


class AssistantClient:
    def __init__(self, caller: Caller) -> None:
        self._caller = caller

    async def submit(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        return await call(
            self._caller,
            payload,
            context,
            validate_submit_input,
            validate_submit_output,
            _PROTOCOL_ERROR,
        )

    async def get(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        return await call(
            self._caller,
            payload,
            context,
            validate_turn_id_input,
            validate_turn_view,
            _PROTOCOL_ERROR,
        )

    async def cancel(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        return await call(
            self._caller,
            payload,
            context,
            validate_turn_id_input,
            validate_cancel_output,
            _PROTOCOL_ERROR,
        )

    async def history(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        return await call(
            self._caller,
            payload,
            context,
            validate_history_input,
            validate_history_output,
            _PROTOCOL_ERROR,
        )

    async def process(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        return await call(
            self._caller,
            payload,
            context,
            validate_turn_id_input,
            validate_process_output,
            _PROTOCOL_ERROR,
        )


class AssistantContextClient:
    def __init__(self, caller: Caller) -> None:
        self._caller = caller

    async def collect(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        return await call(
            self._caller,
            payload,
            context,
            validate_collect_input,
            validate_collect_output,
            _PROTOCOL_ERROR,
        )
