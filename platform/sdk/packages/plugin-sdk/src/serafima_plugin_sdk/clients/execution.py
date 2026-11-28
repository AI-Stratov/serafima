from __future__ import annotations

from typing import TYPE_CHECKING, cast

from serafima_plugin_api import ServiceError
from serafima_plugin_api.context import CallContext, JsonObject

from ..contracts.execution import (
    job_sha256,
    validate_execution_admission,
    validate_execution_cancel_output,
    validate_execution_read_input,
    validate_execution_release_input,
    validate_execution_release_output,
    validate_execution_snapshot,
    validate_execution_submit_input,
)
from ._service import call

if TYPE_CHECKING:
    from . import Caller

_PROTOCOL_ERROR = "execution_protocol_error"


def _correlate(condition: bool, message: str) -> None:
    if not condition:
        raise ServiceError(_PROTOCOL_ERROR, message, {})


def _attempt_receipt(payload: JsonObject, result: JsonObject) -> None:
    ref = cast(JsonObject, result["job_ref"])
    key = cast(JsonObject, ref["key"])
    attempt = cast(JsonObject, payload["attempt_ref"])
    _correlate(key["job_id"] == attempt["attempt_id"], "output.job_ref другого attempt")
    _correlate(
        ref["job_sha256"] == job_sha256(key, cast(JsonObject, payload["spec"])),
        "output.job_ref не соответствует spec",
    )


class ExecutionClient:
    def __init__(self, caller: Caller) -> None:
        self._caller = caller

    async def submit(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            validate_execution_submit_input,
            validate_execution_admission,
            _PROTOCOL_ERROR,
        )
        _attempt_receipt(payload, result)
        return result

    async def read(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            validate_execution_read_input,
            validate_execution_snapshot,
            _PROTOCOL_ERROR,
        )
        _correlate(
            result["job_ref"] == payload["job_ref"],
            "output.job_ref должен совпадать с input.job_ref",
        )
        return result

    async def cancel(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            validate_execution_submit_input,
            validate_execution_cancel_output,
            _PROTOCOL_ERROR,
        )
        _attempt_receipt(payload, result)
        return result

    async def release(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            validate_execution_release_input,
            validate_execution_release_output,
            _PROTOCOL_ERROR,
        )
        _correlate(
            result["job_ref"] == payload["job_ref"],
            "output.job_ref должен совпадать с input.job_ref",
        )
        return result
