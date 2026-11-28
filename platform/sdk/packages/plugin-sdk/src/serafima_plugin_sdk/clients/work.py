from __future__ import annotations

from typing import TYPE_CHECKING, cast

from serafima_plugin_api import ServiceError
from serafima_plugin_api.context import CallContext, JsonObject

from ..contracts.work import (
    validate_work_accept_input,
    validate_work_admission,
    validate_work_lookup_input,
    validate_work_lookup_output,
    validate_work_result_read_input,
    validate_work_result_read_output,
    validate_work_result_read_output_v0,
)
from ._service import call

if TYPE_CHECKING:
    from . import Caller

_PROTOCOL_ERROR = "work_protocol_error"


def _correlate(condition: bool, message: str) -> None:
    if not condition:
        raise ServiceError(_PROTOCOL_ERROR, message, {})


class WorkClient:
    def __init__(self, caller: Caller) -> None:
        self._caller = caller

    async def accept(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            validate_work_accept_input,
            validate_work_admission,
            _PROTOCOL_ERROR,
        )
        _correlate(
            result["key"] == payload["key"],
            "output.key должен совпадать с input.key",
        )
        return result

    async def lookup(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            validate_work_lookup_input,
            validate_work_lookup_output,
            _PROTOCOL_ERROR,
        )
        if result["status"] == "found":
            admission = cast(JsonObject, result["admission"])
            _correlate(
                admission["key"] == payload["key"],
                "output.admission.key должен совпадать с input.key",
            )
        return result

    async def result_read(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            validate_work_result_read_input,
            validate_work_result_read_output,
            _PROTOCOL_ERROR,
        )
        _correlate(
            result["accepted_result_ref"] == payload["accepted_result_ref"],
            "output.accepted_result_ref должен совпадать с input.accepted_result_ref",
        )
        return result

    async def result_read_v0(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            validate_work_result_read_input,
            validate_work_result_read_output_v0,
            _PROTOCOL_ERROR,
        )
        _correlate(
            result["accepted_result_ref"] == payload["accepted_result_ref"],
            "output.accepted_result_ref должен совпадать с input.accepted_result_ref",
        )
        return result
