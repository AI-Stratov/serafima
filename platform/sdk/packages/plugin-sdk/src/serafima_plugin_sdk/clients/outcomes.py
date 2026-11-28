from __future__ import annotations

from typing import TYPE_CHECKING

from serafima_plugin_api import ServiceError
from serafima_plugin_api.context import CallContext, JsonObject

from ..contracts.assistant_outcomes import (
    failure_event_sha256,
    validate_entry_view_v3,
    validate_failure_event_payload,
    validate_failure_event_receipt,
    validate_history_v3_input,
    validate_history_v3_output,
)
from ..contracts.assistant_sc import validate_sc_turn_id_input
from ..contracts.work_failure import (
    validate_work_failure_read_input,
    validate_work_failure_read_output,
)
from ._service import call

if TYPE_CHECKING:
    from . import Caller


class WorkFailureClient:
    def __init__(self, caller: Caller) -> None:
        self._caller = caller

    async def failure_read(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            validate_work_failure_read_input,
            validate_work_failure_read_output,
            "work_protocol_error",
        )
        if result["failure_ref"] != payload["failure_ref"]:
            raise ServiceError(
                "work_protocol_error", "output.failure_ref другого failure", {}
            )
        return result


class AssistantOutcomesClient:
    def __init__(self, caller: Caller) -> None:
        self._caller = caller

    async def failure_accept(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            validate_failure_event_payload,
            validate_failure_event_receipt,
            "assistant_protocol_error",
        )
        if any(
            result[field] != payload[field]
            for field in ("event_id", "conversation_ref", "failure_ref")
        ) or result["event_sha256"] != failure_event_sha256(payload):
            raise ServiceError(
                "assistant_protocol_error",
                "failure receipt не соответствует event payload",
                {},
            )
        return result

    async def get_v3(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            validate_sc_turn_id_input,
            validate_entry_view_v3,
            "assistant_protocol_error",
        )
        if any(
            result[field] != payload[field] for field in ("conversation_id", "turn_id")
        ):
            raise ServiceError(
                "assistant_protocol_error", "entry другого conversation/turn", {}
            )
        return result

    async def history_v3(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            validate_history_v3_input,
            validate_history_v3_output,
            "assistant_protocol_error",
        )
        if result["conversation_id"] != payload["conversation_id"]:
            raise ServiceError(
                "assistant_protocol_error", "history другого conversation", {}
            )
        return result
