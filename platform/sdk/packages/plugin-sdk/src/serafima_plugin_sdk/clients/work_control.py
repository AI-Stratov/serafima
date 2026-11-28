from __future__ import annotations

from typing import TYPE_CHECKING, cast

from serafima_plugin_api import ServiceError
from serafima_plugin_api.context import CallContext, JsonObject

from ..contracts.verification import validate_verification
from ..contracts.work_control import (
    validate_orchestration_advance_output,
    validate_work_action_receipt,
    validate_work_admission_read_output,
    validate_work_apply_input,
    validate_work_assistant_return_output,
    validate_work_candidate_read_input,
    validate_work_candidate_read_output,
    validate_work_control_input,
    validate_work_flush_assistant_output,
    validate_work_flush_cleanup_output,
    validate_work_flush_workspace_output,
    validate_work_read_input,
    validate_work_ready_input,
    validate_work_ready_output,
    validate_work_review_read_input,
    validate_work_view,
)
from ._service import call

if TYPE_CHECKING:
    from . import Caller

_PROTOCOL_ERROR = "work_protocol_error"


def _correlate(condition: bool, message: str) -> None:
    if not condition:
        raise ServiceError(_PROTOCOL_ERROR, message, {})


def _action(payload: JsonObject, result: JsonObject, id_field: str) -> None:
    _correlate(
        result["action_id"] == payload[id_field],
        "receipt action_id не совпадает с input",
    )
    _correlate(
        result["before_revision"] == payload["expected_revision"],
        "receipt before_revision не совпадает с input",
    )
    _correlate(
        cast(JsonObject, result["result"])["work_ref"] == payload["work_ref"],
        "receipt другого work",
    )


def _lane(payload: JsonObject, result: JsonObject) -> None:
    if result["receipt"] is not None:
        receipt = cast(JsonObject, result["receipt"])
        accepted = cast(JsonObject, receipt["accepted_result_ref"])
        _correlate(
            accepted["work_ref"] == payload["work_ref"], "lane receipt другого work"
        )


class WorkControlClient:
    def __init__(self, caller: Caller) -> None:
        self._caller = caller

    async def read(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            validate_work_read_input,
            validate_work_view,
            _PROTOCOL_ERROR,
        )
        _correlate(
            result["work_ref"] == payload["work_ref"], "output.work_ref другого work"
        )
        return result

    async def admission_read(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            validate_work_read_input,
            validate_work_admission_read_output,
            _PROTOCOL_ERROR,
        )
        _correlate(
            cast(JsonObject, result["admission"])["work_ref"] == payload["work_ref"],
            "output.admission другого work",
        )
        return result

    async def ready(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            validate_work_ready_input,
            validate_work_ready_output,
            _PROTOCOL_ERROR,
        )
        items = cast(list[JsonObject], result["items"])
        _correlate(
            len(items) <= cast(int, payload["limit"]),
            "output.items превышает input.limit",
        )
        if payload["after_id"] is not None:
            _correlate(
                all(
                    cast(str, item["work_id"]) > cast(str, payload["after_id"])
                    for item in items
                ),
                "output.items нарушает after_id",
            )
        return result

    async def apply(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            validate_work_apply_input,
            validate_work_action_receipt,
            _PROTOCOL_ERROR,
        )
        _action(payload, result, "action_id")
        return result

    async def cancel(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            validate_work_control_input,
            validate_work_action_receipt,
            _PROTOCOL_ERROR,
        )
        _action(payload, result, "request_id")
        return result

    async def wake(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            validate_work_control_input,
            validate_work_action_receipt,
            _PROTOCOL_ERROR,
        )
        _action(payload, result, "request_id")
        return result

    async def candidate_read(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            validate_work_candidate_read_input,
            validate_work_candidate_read_output,
            _PROTOCOL_ERROR,
        )
        _correlate(
            result["candidate_ref"] == payload["candidate_ref"],
            "output.candidate_ref другого candidate",
        )
        return result

    async def review_read(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            validate_work_review_read_input,
            validate_verification,
            _PROTOCOL_ERROR,
        )
        _correlate(
            cast(JsonObject, result["candidate_ref"])["work_ref"]
            == payload["work_ref"],
            "output.verification другого work",
        )
        return result

    async def assistant_return_read(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            validate_work_read_input,
            validate_work_assistant_return_output,
            _PROTOCOL_ERROR,
        )
        _correlate(
            result["work_ref"] == payload["work_ref"], "output.work_ref другого work"
        )
        return result

    async def flush_assistant(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            validate_work_read_input,
            validate_work_flush_assistant_output,
            _PROTOCOL_ERROR,
        )
        _lane(payload, result)
        return result

    async def flush_workspace(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            validate_work_read_input,
            validate_work_flush_workspace_output,
            _PROTOCOL_ERROR,
        )
        _lane(payload, result)
        return result

    async def flush_cleanup(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        return await call(
            self._caller,
            payload,
            context,
            validate_work_read_input,
            validate_work_flush_cleanup_output,
            _PROTOCOL_ERROR,
        )


class OrchestrationClient:
    def __init__(self, caller: Caller) -> None:
        self._caller = caller

    async def advance(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            validate_work_read_input,
            validate_orchestration_advance_output,
            "orchestration_protocol_error",
        )
        if result["work_ref"] != payload["work_ref"]:
            raise ServiceError(
                "orchestration_protocol_error", "output.work_ref другого work", {}
            )
        return result
