from __future__ import annotations

from typing import TYPE_CHECKING

from serafima_plugin_api import ServiceError
from serafima_plugin_api.context import CallContext, JsonObject

from ..contracts.assistant_ar import (
    validate_entry_view,
    validate_history_v2_input,
    validate_history_v2_output,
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
