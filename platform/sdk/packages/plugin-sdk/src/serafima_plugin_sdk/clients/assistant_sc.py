from __future__ import annotations

from typing import TYPE_CHECKING, cast

from serafima_plugin_api import ServiceError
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
from ._service import call

if TYPE_CHECKING:
    from . import Caller

_PROTOCOL_ERROR = "assistant_protocol_error"


def _correlate(condition: bool, message: str) -> None:
    if not condition:
        raise ServiceError(_PROTOCOL_ERROR, message, {})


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
        _correlate(
            ref["conversation_id"] == payload["conversation_id"],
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
        _correlate(
            result["conversation_id"] == payload["conversation_id"],
            "output.conversation_id должен совпадать с input.conversation_id",
        )
        _correlate(
            result["input_id"] == payload["input_id"],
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
        _correlate(
            result["conversation_id"] == payload["conversation_id"],
            "output.conversation_id должен совпадать с input.conversation_id",
        )
        _correlate(
            result["turn_id"] == payload["turn_id"],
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
        _correlate(
            result["conversation_id"] == payload["conversation_id"],
            "output.conversation_id должен совпадать с input.conversation_id",
        )
        _correlate(
            result["turn_id"] == payload["turn_id"],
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
        _correlate(
            result["conversation_id"] == payload["conversation_id"],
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
        _correlate(
            result["conversation_id"] == payload["conversation_id"],
            "output.conversation_id должен совпадать с input.conversation_id",
        )
        _correlate(
            result["turn_id"] == payload["turn_id"],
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
