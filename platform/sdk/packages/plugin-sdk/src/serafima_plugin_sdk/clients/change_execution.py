from __future__ import annotations

import base64
from typing import TYPE_CHECKING, cast
from serafima_plugin_api import JsonObject, ServiceError
from serafima_plugin_api.context import CallContext
from ..contracts import change_execution as e
from ._service import call

if TYPE_CHECKING:
    from . import Caller


def _correlate(condition: bool) -> None:
    if not condition:
        raise ServiceError(
            "change_protocol_error", "CH response does not match the request", {}
        )


def _stage_receipt(payload: JsonObject, result: JsonObject) -> None:
    reference = cast(JsonObject, result["job_ref"])
    key = cast(JsonObject, reference["key"])
    stage = cast(JsonObject, payload["stage_ref"])
    _correlate(
        key["job_id"] == stage["stage_id"]
        and reference["job_sha256"] == e.job_sha256(key, payload["spec"])
    )


class ChangeExecutionClient:
    def __init__(self, caller: Caller) -> None:
        self._caller = caller

    async def profiles_read(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            e.validate_profiles_input,
            e.validate_profiles_output,
            "change_protocol_error",
        )
        _correlate(
            cast(JsonObject, cast(JsonObject, result["checks_profile"])["ref"])["id"]
            == payload["checks_profile_id"]
        )
        _correlate(
            cast(JsonObject, cast(JsonObject, result["execution_profile"])["ref"])["id"]
            == payload["execution_profile_id"]
        )
        return result

    async def submit(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            e.validate_execution_submit_input,
            e.validate_execution_admission,
            "change_protocol_error",
        )
        _stage_receipt(payload, result)
        return result

    async def read(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            e.validate_execution_read_input,
            e.validate_execution_snapshot,
            "change_protocol_error",
        )
        _correlate(result["job_ref"] == payload["job_ref"])
        return result

    async def cancel(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            e.validate_execution_submit_input,
            e.validate_execution_cancel_output,
            "change_protocol_error",
        )
        _stage_receipt(payload, result)
        return result

    async def release(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            e.validate_execution_release_input,
            e.validate_execution_release_output,
            "change_protocol_error",
        )
        _correlate(result["job_ref"] == payload["job_ref"])
        return result

    async def artifact_read(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            e.validate_execution_artifact_input,
            e.validate_artifact_chunk,
            "change_protocol_error",
        )
        _correlate(
            result["artifact_ref"] == payload["artifact_ref"]
            and result["offset"] == payload["offset"]
        )
        _correlate(
            len(base64.b64decode(str(result["data_base64"])))
            <= int(cast(int, payload["max_bytes"]))
        )
        return result
