from __future__ import annotations

from serafima_plugin_api import JsonObject

from ._change_validation import finalize
from . import _change_shapes
from .execution import canonical_execution_bytes, execution_sha256
from .execution import _decode_frame, _encode_frame, _object, _integer
from .assistant_sc import _id
from ._change_validation import require
import json
from .execution import _pairs, _reject_float
from serafima_plugin_api import ConfigError
from typing import cast
from ._change_validation import stage_result

WIRE_VERSION = 2
RECIPE = "code-change.v1"
ARTIFACT_MAX_BYTES = 33_554_432
CHUNK_MAX_BYTES = 262_144
FRAME_MAX_BYTES = 1_048_576


def validate_source(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_source(value, where), where)


def validate_profile_ref(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_profile_ref(value, where), where)


def validate_checks_profile(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_checks_profile(value, where), where)


def validate_execution_profile(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_execution_profile(value, where), where)


def validate_checks_profile_bundle(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_checks_profile_bundle(value, where), where)


def validate_execution_profile_bundle(
    value: object, where: str = "value"
) -> JsonObject:
    return finalize(_change_shapes._shape_execution_profile_bundle(value, where), where)


def validate_profiles_input(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_profiles_input(value, where), where)


def validate_profiles_output(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_profiles_output(value, where), where)


def validate_stage_ref(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_stage_ref(value, where), where)


def validate_job_key(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_job_key(value, where), where)


def validate_job_ref(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_job_ref(value, where), where)


def validate_job_spec(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_job_spec(value, where), where)


def validate_report(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_report(value, where), where)


def validate_execution_snapshot(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_execution_snapshot(value, where), where)


def validate_execution_submit_input(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_execution_submit_input(value, where), where)


def validate_execution_admission(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_execution_admission(value, where), where)


def validate_execution_read_input(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_execution_read_input(value, where), where)


def validate_execution_release_input(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_execution_release_input(value, where), where)


def validate_execution_release_output(
    value: object, where: str = "value"
) -> JsonObject:
    return finalize(_change_shapes._shape_execution_release_output(value, where), where)


def validate_execution_cancel_output(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_execution_cancel_output(value, where), where)


def validate_artifact_ref(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_artifact_ref(value, where), where)


def validate_artifact_chunk(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_artifact_chunk(value, where), where)


def validate_wire_artifact_input(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_wire_artifact_input(value, where), where)


def validate_execution_artifact_input(
    value: object, where: str = "value"
) -> JsonObject:
    return finalize(_change_shapes._shape_execution_artifact_input(value, where), where)


def validate_wire_hello_input(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_wire_hello_input(value, where), where)


def validate_wire_hello_output(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_wire_hello_output(value, where), where)


def validate_wire_submit_input(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_wire_submit_input(value, where), where)


def validate_wire_lookup_input(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_wire_lookup_input(value, where), where)


def validate_wire_lookup_output(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_wire_lookup_output(value, where), where)


def validate_wire_cancel_input(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_wire_cancel_input(value, where), where)


def validate_wire_ack_output(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_wire_ack_output(value, where), where)


def validate_wire_error(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_wire_error(value, where), where)


def validate_checkpoint(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_checkpoint(value, where), where)


def validate_cases(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_cases(value, where), where)


def validate_check_report(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_check_report(value, where), where)


def validate_probe_spec(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_probe_spec(value, where), where)


def validate_probe_report(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_probe_report(value, where), where)


def validate_inventory(value: object, where: str = "value") -> JsonObject:
    return finalize(_change_shapes._shape_inventory(value, where), where)


def spec_sha256(value: object) -> str:
    return execution_sha256(validate_job_spec(value))


def report_sha256(value: object) -> str:
    return execution_sha256(validate_report(value))


def job_sha256(key: object, spec: object) -> str:
    return execution_sha256(validate_wire_submit_input({"key": key, "spec": spec}))


canonical_change_bytes = canonical_execution_bytes
change_sha256 = execution_sha256

WIRE_INPUTS = {
    "hello": validate_wire_hello_input,
    "profiles.get": validate_profiles_input,
    "submit": validate_wire_submit_input,
    "lookup": validate_wire_lookup_input,
    "cancel": validate_wire_cancel_input,
    "ack_report": validate_execution_release_input,
    "release": validate_execution_release_input,
    "artifact.read": validate_wire_artifact_input,
}
WIRE_OUTPUTS = {
    "hello": validate_wire_hello_output,
    "profiles.get": validate_profiles_output,
    "submit": validate_execution_admission,
    "lookup": validate_wire_lookup_output,
    "cancel": validate_execution_cancel_output,
    "ack_report": validate_wire_ack_output,
    "release": validate_execution_release_output,
    "artifact.read": validate_artifact_chunk,
}


def validate_wire_request(value: object, where: str = "request") -> JsonObject:
    request = _object(value, {"wire_version", "request_id", "op", "input"}, where)
    _integer(request["wire_version"], where, 2, 2)
    _id(request["request_id"], where)
    op = request["op"]
    require(isinstance(op, str) and op in WIRE_INPUTS, where, "unknown wire2 op")
    WIRE_INPUTS[str(op)](request["input"], where)
    return request


def validate_wire_response(value: object, *, op: str) -> JsonObject:
    require(op in WIRE_OUTPUTS, "response", "unknown wire2 op")
    keys = {
        "wire_version",
        "request_id",
        "error" if isinstance(value, dict) and "error" in value else "result",
    }
    response = _object(value, keys, "response")
    _integer(response["wire_version"], "response", 2, 2)
    _id(response["request_id"], "response")
    if "error" in response:
        validate_wire_error(response["error"])
    else:
        WIRE_OUTPUTS[op](response["result"])
    return response


def encode_request(value: JsonObject) -> bytes:
    return _encode_frame(validate_wire_request(value))


def decode_request(frame: bytes) -> JsonObject:
    return validate_wire_request(_decode_frame(frame))


def encode_response(value: JsonObject, *, op: str) -> bytes:
    return _encode_frame(validate_wire_response(value, op=op))


def decode_response(frame: bytes, *, op: str, request_id: str) -> JsonObject:
    response = validate_wire_response(_decode_frame(frame), op=op)
    require(
        response["request_id"] == request_id, "response", "request identity mismatch"
    )
    return response


def parse_change_json(raw: bytes) -> object:
    require(
        isinstance(raw, bytes) and len(raw) <= FRAME_MAX_BYTES,
        "JSON",
        "CH JSON byte limit",
    )
    try:
        value = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=_pairs,
            parse_float=_reject_float,
            parse_constant=_reject_float,
        )
        canonical_change_bytes(value)
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise ConfigError("invalid CH JSON") from exc
    return value


def unittest_outcome(
    value: object, exit_code: int | None, *, expected_case_id: str | None = None
) -> str:
    report = validate_cases(value)
    cases = cast(list[dict[str, object]], report["cases"])
    if not cases or type(exit_code) is not int:
        return "unknown"
    if expected_case_id is not None and (
        len(cases) != 1 or cases[0]["id"] != expected_case_id
    ):
        return "unknown"
    if any(
        c["status"] == "skipped" or c["category"] == "infrastructure" for c in cases
    ):
        return "unknown"
    failures = [c for c in cases if c["status"] == "fail"]
    if exit_code == 0 and not failures:
        return "pass"
    if type(exit_code) is int and exit_code != 0 and failures:
        return "assertion_failure"
    return "unknown"


def validate_stage_result(spec: object, report: object) -> None:
    stage_result(validate_job_spec(spec), validate_report(report), "stage result")
