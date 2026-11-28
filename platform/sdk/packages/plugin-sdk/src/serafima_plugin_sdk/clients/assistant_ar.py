from __future__ import annotations

from typing import TYPE_CHECKING, cast

from serafima_plugin_api import ServiceError
from serafima_plugin_api.context import CallContext, JsonObject

from ..contracts.assistant_ar import (
    event_sha256,
    validate_entry_view,
    validate_event_payload,
    validate_event_receipt,
    validate_history_v2_input,
    validate_history_v2_output,
    validate_origin_read_input,
    validate_origin_read_output,
    validate_result_get_input,
    validate_result_get_output,
)
from ..contracts.assistant_sc import validate_sc_turn_id_input
from ._service import call

if TYPE_CHECKING:
    from . import Caller

_PROTOCOL_ERROR = "assistant_protocol_error"


def _correlate(condition: bool, message: str) -> None:
    if not condition:
        raise ServiceError(_PROTOCOL_ERROR, message, {})


class ARAssistantClient:
    def __init__(self, caller: Caller) -> None:
        self._caller = caller

    async def result_accept(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            validate_event_payload,
            validate_event_receipt,
            _PROTOCOL_ERROR,
        )
        _correlate(
            result["event_id"] == payload["event_id"],
            "output.event_id должен совпадать с input.event_id",
        )
        _correlate(
            result["conversation_ref"] == payload["conversation_ref"],
            "output.conversation_ref должен совпадать с input.conversation_ref",
        )
        _correlate(
            result["accepted_result_ref"] == payload["accepted_result_ref"],
            "output.accepted_result_ref должен совпадать с input.accepted_result_ref",
        )
        _correlate(
            result["event_sha256"] == event_sha256(payload),
            "output.event_sha256 должен быть sha256 canonical JSON EventPayload",
        )
        return result

    async def result_get(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            validate_result_get_input,
            validate_result_get_output,
            _PROTOCOL_ERROR,
        )
        entry = cast(JsonObject, result["entry"])
        receipt = cast(JsonObject, result["receipt"])
        _correlate(
            entry["conversation_id"] == payload["conversation_id"],
            "output.entry.conversation_id должен совпадать с input.conversation_id",
        )
        _correlate(
            receipt["event_id"] == payload["event_id"],
            "output.receipt.event_id должен совпадать с input.event_id",
        )
        return result

    async def get_v2(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            validate_sc_turn_id_input,
            validate_entry_view,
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

    async def history_v2(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            validate_history_v2_input,
            validate_history_v2_output,
            _PROTOCOL_ERROR,
        )
        _correlate(
            result["conversation_id"] == payload["conversation_id"],
            "output.conversation_id должен совпадать с input.conversation_id",
        )
        return result

    async def origin_read(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            validate_origin_read_input,
            validate_origin_read_output,
            _PROTOCOL_ERROR,
        )
        origin = cast(JsonObject, result["origin"])
        ref = cast(JsonObject, origin["conversation_ref"])
        _correlate(
            ref["conversation_id"] == payload["conversation_id"],
            "output.origin.conversation_ref.conversation_id должен совпадать с input.conversation_id",
        )
        _correlate(
            origin["turn_id"] == payload["turn_id"],
            "output.origin.turn_id должен совпадать с input.turn_id",
        )
        return result
