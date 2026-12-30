from __future__ import annotations

from typing import TYPE_CHECKING, cast

from serafima_plugin_api.context import CallContext, JsonObject

from ..contracts.assistant_sc import (
    validate_admission_receipt,
    validate_ensure_input,
    validate_ensure_output,
    validate_sc_cancel_output,
    validate_sc_collect_input,
    validate_sc_collect_output,
    validate_sc_history_input,
    validate_sc_history_output,
    validate_sc_process_output,
    validate_sc_submit_input,
    validate_sc_turn_id_input,
    validate_sc_turn_view,
)
from ._service import call, correlate

if TYPE_CHECKING:
    from . import Caller

_PROTOCOL_ERROR = "assistant_protocol_error"


class ScopedAssistantClient:
    def __init__(self, caller: Caller) -> None:
        self._caller = caller

    async def ensure(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            validate_ensure_input,
            validate_ensure_output,
            _PROTOCOL_ERROR,
        )
        ref = cast(JsonObject, result["conversation_ref"])
        correlate(
            ref["conversation_id"] == payload["conversation_id"],
            _PROTOCOL_ERROR,
            "output.conversation_ref.conversation_id должен совпадать с input.conversation_id",
        )
        return result

    async def submit(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            validate_sc_submit_input,
            validate_admission_receipt,
            _PROTOCOL_ERROR,
        )
        correlate(
            result["conversation_id"] == payload["conversation_id"],
            _PROTOCOL_ERROR,
            "output.conversation_id должен совпадать с input.conversation_id",
        )
        correlate(
            result["input_id"] == payload["input_id"],
            _PROTOCOL_ERROR,
            "output.input_id должен совпадать с input.input_id",
        )
        return result

    async def get(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            validate_sc_turn_id_input,
            validate_sc_turn_view,
            _PROTOCOL_ERROR,
        )
        correlate(
            result["conversation_id"] == payload["conversation_id"],
            _PROTOCOL_ERROR,
            "output.conversation_id должен совпадать с input.conversation_id",
        )
        correlate(
            result["turn_id"] == payload["turn_id"],
            _PROTOCOL_ERROR,
            "output.turn_id должен совпадать с input.turn_id",
        )
        return result

    async def cancel(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            validate_sc_turn_id_input,
            validate_sc_cancel_output,
            _PROTOCOL_ERROR,
        )
        correlate(
            result["conversation_id"] == payload["conversation_id"],
            _PROTOCOL_ERROR,
            "output.conversation_id должен совпадать с input.conversation_id",
        )
        correlate(
            result["turn_id"] == payload["turn_id"],
            _PROTOCOL_ERROR,
            "output.turn_id должен совпадать с input.turn_id",
        )
        return result

    async def history(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            validate_sc_history_input,
            validate_sc_history_output,
            _PROTOCOL_ERROR,
        )
        correlate(
            result["conversation_id"] == payload["conversation_id"],
            _PROTOCOL_ERROR,
            "output.conversation_id должен совпадать с input.conversation_id",
        )
        return result

    async def process(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            validate_sc_turn_id_input,
            validate_sc_process_output,
            _PROTOCOL_ERROR,
        )
        correlate(
            result["conversation_id"] == payload["conversation_id"],
            _PROTOCOL_ERROR,
            "output.conversation_id должен совпадать с input.conversation_id",
        )
        correlate(
            result["turn_id"] == payload["turn_id"],
            _PROTOCOL_ERROR,
            "output.turn_id должен совпадать с input.turn_id",
        )
        return result


class ScopedAssistantContextClient:
    def __init__(self, caller: Caller) -> None:
        self._caller = caller

    async def collect(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        return await call(
            self._caller,
            payload,
            context,
            validate_sc_collect_input,
            validate_sc_collect_output,
            _PROTOCOL_ERROR,
        )
