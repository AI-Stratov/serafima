from __future__ import annotations

import base64
from typing import TYPE_CHECKING, cast
from serafima_plugin_api import JsonObject, ServiceError
from serafima_plugin_api.context import CallContext
from ..contracts import change as c
from ..contracts import change_execution as e
from ._service import call

if TYPE_CHECKING:
    from . import Caller


def _correlate(condition: bool) -> None:
    if not condition:
        raise ServiceError(
            "change_protocol_error", "CH response does not match the request", {}
        )


class ChangeClient:
    def __init__(self, caller: Caller) -> None:
        self._caller = caller

    async def flush_cleanup(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            c.validate_read_input,
            c.validate_work_view,
            "change_protocol_error",
        )
        _correlate(result["work_ref"] == payload["work_ref"])
        return result

    async def accept(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            c.validate_accept_input,
            c.validate_admission,
            "change_protocol_error",
        )
        _correlate(
            result["key"] == payload["key"]
            and result["intent_sha256"] == e.change_sha256(payload)
        )
        return result

    async def admission_read(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            c.validate_admission_read_input,
            c.validate_admission_read_output,
            "change_protocol_error",
        )
        _correlate(
            cast(JsonObject, result["admission"])["work_ref"] == payload["work_ref"]
        )
        return result

    async def lookup(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            c.validate_lookup_input,
            c.validate_lookup_output,
            "change_protocol_error",
        )
        if result["status"] == "found":
            _correlate(cast(JsonObject, result["admission"])["key"] == payload["key"])
        return result

    async def read(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            c.validate_read_input,
            c.validate_work_view,
            "change_protocol_error",
        )
        _correlate(result["work_ref"] == payload["work_ref"])
        return result

    async def ready(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            c.validate_ready_input,
            c.validate_ready_output,
            "change_protocol_error",
        )
        return result

    async def apply(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            c.validate_apply_input,
            c.validate_action_receipt,
            "change_protocol_error",
        )
        _correlate(
            result["action_id"] == payload["action_id"]
            and result["before_revision"] == payload["expected_revision"]
        )
        _correlate(
            cast(JsonObject, result["result"])["work_ref"] == payload["work_ref"]
        )
        return result

    async def cancel(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            c.validate_control_input,
            c.validate_action_receipt,
            "change_protocol_error",
        )
        _correlate(
            result["action_id"] == payload["request_id"]
            and result["before_revision"] == payload["expected_revision"]
        )
        _correlate(
            cast(JsonObject, result["result"])["work_ref"] == payload["work_ref"]
        )
        return result

    async def wake(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            c.validate_control_input,
            c.validate_action_receipt,
            "change_protocol_error",
        )
        _correlate(
            result["action_id"] == payload["request_id"]
            and result["before_revision"] == payload["expected_revision"]
        )
        _correlate(
            cast(JsonObject, result["result"])["work_ref"] == payload["work_ref"]
        )
        return result

    async def candidate_read(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            c.validate_candidate_read_input,
            c.validate_candidate_read_output,
            "change_protocol_error",
        )
        _correlate(result["candidate_ref"] == payload["candidate_ref"])
        return result

    async def evidence_read(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            c.validate_evidence_read_input,
            c.validate_evidence_read_output,
            "change_protocol_error",
        )
        _correlate(result["evidence_ref"] == payload["evidence_ref"])
        return result

    async def packet_read(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            c.validate_packet_read_input,
            c.validate_packet_read_output,
            "change_protocol_error",
        )
        return result

    async def result_read(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            c.validate_result_read_input,
            c.validate_result_read_output,
            "change_protocol_error",
        )
        _correlate(result["accepted_result_ref"] == payload["accepted_result_ref"])
        return result

    async def artifact_read(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            c.validate_artifact_read_input,
            c.validate_artifact_read_output,
            "change_protocol_error",
        )
        _correlate(
            result["sha256"] == payload["sha256"]
            and result["offset"] == payload["offset"]
        )
        _correlate(
            len(base64.b64decode(str(result["data_base64"])))
            <= int(cast(int, payload["max_bytes"]))
        )
        return result


class VerificationChangeClient:
    def __init__(self, caller: Caller) -> None:
        self._caller = caller

    async def packet(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            c.validate_verification_packet_input,
            c.validate_packet,
            "change_protocol_error",
        )
        return result

    async def review(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            c.validate_verification_review_input,
            c.validate_verification_review_output,
            "change_protocol_error",
        )
        review = cast(JsonObject, result["review"])
        packet = cast(JsonObject, result["packet"])
        _correlate(
            review["candidate_ref"] == payload["candidate_ref"]
            and review["packet_sha256"] == e.change_sha256(packet)
        )
        return result

    async def closure(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            c.validate_verification_closure_input,
            c.validate_verification_closure_output,
            "change_protocol_error",
        )
        closure = cast(JsonObject, result["closure"])
        _correlate(
            closure["review_ref"] == payload["review_ref"]
            and closure["to_candidate_ref"] == payload["to_candidate_ref"]
        )
        _correlate(
            closure["manifest_sha256"] == e.change_sha256(payload["manifest"])
            and closure["packet_sha256"] == e.change_sha256(result["packet"])
        )
        return result


class ChangeCoordinatorClient:
    def __init__(self, caller: Caller) -> None:
        self._caller = caller

    async def advance(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            c.validate_read_input,
            c.validate_work_view,
            "change_protocol_error",
        )
        _correlate(result["work_ref"] == payload["work_ref"])
        return result
