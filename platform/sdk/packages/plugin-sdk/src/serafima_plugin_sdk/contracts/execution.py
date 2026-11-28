from __future__ import annotations

import hashlib
import json
from typing import Literal, NoReturn, TypedDict

from serafima_plugin_api import ConfigError
from serafima_plugin_api.context import JsonObject

from ._primitives import exact_object as _object
from .assistant_sc import _id
from .delivery import validate_intent_sha256
from .work import validate_work_ref

WIRE_VERSION = 1
FRAME_MAX_BYTES = 1_048_576
JSON_INT_MIN = -(2**63)
JSON_INT_MAX = 2**64 - 1
EXECUTION_RECIPE = "repo-report.v0"
JOB_GOAL_MAX_CHARS = 8000
JOB_CONTEXT_MAX_CHARS = 16000
REPORT_MAX_CHARS = 64000
FEEDBACK_MAX_CHARS = 4000
JOB_BUDGET_SECONDS = 900
EXECUTION_OUTCOMES = ("done", "incomplete", "failed", "cancelled")
EXECUTION_STATES = (
    "admitted",
    "running",
    "stopping",
    "reported",
    "unknown",
    "cancelled_before_start",
)
EXECUTION_CLEANUP = ("not_requested", "pending", "done", "unknown")
WIRE_ERROR_CODES = (
    "bad_request",
    "incompatible",
    "unsupported_recipe",
    "busy",
    "job_conflict",
    "job_not_found",
    "identity_mismatch",
    "report_conflict",
    "not_terminal",
    "source_unavailable",
    "store_error",
    "internal_error",
)


class ExecutionSource(TypedDict):
    repository_id: str
    commit_sha: str


class AttemptRef(TypedDict):
    work_ref: JsonObject
    attempt_id: str


class JobKey(TypedDict):
    issuer_instance_id: str
    job_id: str


class JobRef(TypedDict):
    runner_id: str
    ledger_id: str
    key: JobKey
    job_sha256: str


class JobSpec(TypedDict):
    attempt_id: str
    plan_sha256: str
    source: ExecutionSource
    goal: str
    context_text: str
    previous_report: str | None
    feedback: str | None
    recipe: Literal["repo-report.v0"]
    budget_seconds: int


class ExecutionReport(TypedDict):
    outcome: Literal["done", "incomplete", "failed", "cancelled"]
    text: str
    source: ExecutionSource


class ExecutionSnapshot(TypedDict):
    job_ref: JobRef
    seq: int
    state: Literal[
        "admitted",
        "running",
        "stopping",
        "reported",
        "unknown",
        "cancelled_before_start",
    ]
    cancel_requested: bool
    report: ExecutionReport | None
    report_sha256: str | None
    report_acked: bool
    cleanup: Literal["not_requested", "pending", "done", "unknown"]


def _text(
    value: object, where: str, maximum: int, *, minimum: int = 0, nonblank: bool = False
) -> str:
    if not isinstance(value, str) or not minimum <= len(value) <= maximum:
        raise ConfigError(f"{where} должен быть строкой длиной {minimum}..{maximum}")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ConfigError(f"{where} содержит непарный surrogate") from exc
    if nonblank and not value.strip():
        raise ConfigError(f"{where} должен быть непустым после strip")
    return value


def _integer(value: object, where: str, minimum: int, maximum: int) -> int:
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not minimum <= value <= maximum
    ):
        raise ConfigError(f"{where} должен быть целым числом {minimum}..{maximum}")
    return value


def _boolean(value: object, where: str) -> bool:
    if not isinstance(value, bool):
        raise ConfigError(f"{where} должен быть булевым")
    return value


def _choice(value: object, choices: tuple[str, ...], where: str) -> str:
    if not isinstance(value, str) or value not in choices:
        raise ConfigError(f"{where} должен быть одним из: {', '.join(choices)}")
    return value


def _json(value: object, where: str) -> None:
    if value is None or isinstance(value, bool):
        return
    if isinstance(value, int):
        _integer(value, where, JSON_INT_MIN, JSON_INT_MAX)
    elif isinstance(value, str):
        _text(value, where, len(value))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            _json(item, f"{where}[{index}]")
    elif isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise ConfigError(f"{where}: ключи должны быть строками")
            _text(key, f"{where}.key", len(key))
            _json(item, f"{where}.{key}")
    else:
        raise ConfigError(f"{where}: значение не является PE JSON")


def canonical_execution_bytes(value: object) -> bytes:
    try:
        _json(value, "value")
    except RecursionError as exc:
        raise ConfigError(
            "PE JSON содержит цикл или слишком глубокую вложенность"
        ) from exc
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def execution_sha256(value: object) -> str:
    return hashlib.sha256(canonical_execution_bytes(value)).hexdigest()


def validate_execution_source(value: object, where: str) -> JsonObject:
    source = _object(value, {"repository_id", "commit_sha"}, where)
    _id(source["repository_id"], f"{where}.repository_id")
    commit = source["commit_sha"]
    if (
        not isinstance(commit, str)
        or len(commit) not in (40, 64)
        or any(char not in "0123456789abcdef" for char in commit)
    ):
        raise ConfigError(f"{where}.commit_sha должен быть полным lowerhex commit40/64")
    return source


def validate_attempt_ref(value: object, where: str) -> JsonObject:
    ref = _object(value, {"work_ref", "attempt_id"}, where)
    validate_work_ref(ref["work_ref"], f"{where}.work_ref")
    _id(ref["attempt_id"], f"{where}.attempt_id")
    return ref


def validate_job_key(value: object, where: str) -> JsonObject:
    key = _object(value, {"issuer_instance_id", "job_id"}, where)
    for field in ("issuer_instance_id", "job_id"):
        _id(key[field], f"{where}.{field}")
    return key


def validate_job_ref(value: object, where: str) -> JsonObject:
    ref = _object(value, {"runner_id", "ledger_id", "key", "job_sha256"}, where)
    for field in ("runner_id", "ledger_id"):
        _id(ref[field], f"{where}.{field}")
    validate_job_key(ref["key"], f"{where}.key")
    validate_intent_sha256(ref["job_sha256"], f"{where}.job_sha256")
    return ref


def validate_job_spec(value: object, where: str) -> JsonObject:
    spec = _object(
        value,
        {
            "attempt_id",
            "plan_sha256",
            "source",
            "goal",
            "context_text",
            "previous_report",
            "feedback",
            "recipe",
            "budget_seconds",
        },
        where,
    )
    _id(spec["attempt_id"], f"{where}.attempt_id")
    validate_intent_sha256(spec["plan_sha256"], f"{where}.plan_sha256")
    validate_execution_source(spec["source"], f"{where}.source")
    _text(spec["goal"], f"{where}.goal", JOB_GOAL_MAX_CHARS, minimum=1, nonblank=True)
    _text(spec["context_text"], f"{where}.context_text", JOB_CONTEXT_MAX_CHARS)
    for field, maximum in (
        ("previous_report", REPORT_MAX_CHARS),
        ("feedback", FEEDBACK_MAX_CHARS),
    ):
        if spec[field] is not None:
            _text(spec[field], f"{where}.{field}", maximum)
    _choice(spec["recipe"], (EXECUTION_RECIPE,), f"{where}.recipe")
    _integer(
        spec["budget_seconds"],
        f"{where}.budget_seconds",
        JOB_BUDGET_SECONDS,
        JOB_BUDGET_SECONDS,
    )
    return spec


def spec_sha256(spec: object) -> str:
    return execution_sha256(validate_job_spec(spec, "spec"))


def job_sha256(key: object, spec: object) -> str:
    payload = validate_wire_submit_input({"key": key, "spec": spec}, "job")
    return execution_sha256(payload)


def validate_execution_report(value: object, where: str) -> JsonObject:
    report = _object(value, {"outcome", "text", "source"}, where)
    _choice(report["outcome"], EXECUTION_OUTCOMES, f"{where}.outcome")
    _text(
        report["text"],
        f"{where}.text",
        REPORT_MAX_CHARS,
        nonblank=report["outcome"] == "done",
    )
    validate_execution_source(report["source"], f"{where}.source")
    return report


def report_sha256(report: object) -> str:
    return execution_sha256(validate_execution_report(report, "report"))


def validate_execution_snapshot(value: object, where: str) -> JsonObject:
    snapshot = _object(
        value,
        {
            "job_ref",
            "seq",
            "state",
            "cancel_requested",
            "report",
            "report_sha256",
            "report_acked",
            "cleanup",
        },
        where,
    )
    validate_job_ref(snapshot["job_ref"], f"{where}.job_ref")
    _integer(snapshot["seq"], f"{where}.seq", 1, JSON_INT_MAX)
    state = _choice(snapshot["state"], EXECUTION_STATES, f"{where}.state")
    _boolean(snapshot["cancel_requested"], f"{where}.cancel_requested")
    _boolean(snapshot["report_acked"], f"{where}.report_acked")
    _choice(snapshot["cleanup"], EXECUTION_CLEANUP, f"{where}.cleanup")
    if state == "reported":
        report = validate_execution_report(snapshot["report"], f"{where}.report")
        if snapshot["report_sha256"] != report_sha256(report):
            raise ConfigError(f"{where}.report_sha256 не совпадает с Report")
    elif (
        snapshot["report"] is not None
        or snapshot["report_sha256"] is not None
        or snapshot["report_acked"]
    ):
        raise ConfigError(f"{where}: только reported содержит report/hash/ACK")
    if state == "cancelled_before_start" and (
        not snapshot["cancel_requested"] or snapshot["cleanup"] != "done"
    ):
        raise ConfigError(f"{where}: tombstone должен быть cancelled с cleanup=done")
    return snapshot


def validate_execution_submit_input(value: object, where: str) -> JsonObject:
    payload = _object(value, {"attempt_ref", "spec"}, where)
    ref = validate_attempt_ref(payload["attempt_ref"], f"{where}.attempt_ref")
    spec = validate_job_spec(payload["spec"], f"{where}.spec")
    if ref["attempt_id"] != spec["attempt_id"]:
        raise ConfigError(f"{where}: attempt_ref/spec attempt_id не совпадают")
    return payload


def validate_execution_read_input(value: object, where: str) -> JsonObject:
    payload = _object(value, {"job_ref"}, where)
    validate_job_ref(payload["job_ref"], f"{where}.job_ref")
    return payload


def validate_execution_release_input(value: object, where: str) -> JsonObject:
    payload = _object(value, {"job_ref", "report_sha256"}, where)
    validate_job_ref(payload["job_ref"], f"{where}.job_ref")
    validate_intent_sha256(payload["report_sha256"], f"{where}.report_sha256")
    return payload


def validate_execution_admission(value: object, where: str) -> JsonObject:
    receipt = _object(value, {"job_ref", "admission"}, where)
    validate_job_ref(receipt["job_ref"], f"{where}.job_ref")
    _choice(receipt["admission"], ("accepted", "cancelled"), f"{where}.admission")
    return receipt


def validate_execution_cancel_output(value: object, where: str) -> JsonObject:
    receipt = _object(value, {"job_ref", "cancel_requested"}, where)
    validate_job_ref(receipt["job_ref"], f"{where}.job_ref")
    _boolean(receipt["cancel_requested"], f"{where}.cancel_requested")
    return receipt


def validate_execution_release_output(value: object, where: str) -> JsonObject:
    receipt = _object(value, {"job_ref", "cleanup"}, where)
    validate_job_ref(receipt["job_ref"], f"{where}.job_ref")
    _choice(receipt["cleanup"], ("done",), f"{where}.cleanup")
    return receipt


validate_execution_cancel_input = validate_execution_submit_input


def validate_wire_hello_input(value: object, where: str) -> JsonObject:
    return _object(value, set(), where)


def validate_wire_hello_output(value: object, where: str) -> JsonObject:
    hello = _object(value, {"runner_id", "ledger_id", "capacity", "recipes"}, where)
    _id(hello["runner_id"], f"{where}.runner_id")
    _id(hello["ledger_id"], f"{where}.ledger_id")
    _integer(hello["capacity"], f"{where}.capacity", 1, 1)
    if hello["recipes"] != [EXECUTION_RECIPE]:
        raise ConfigError(f"{where}.recipes должен быть [repo-report.v0]")
    return hello


def validate_wire_submit_input(value: object, where: str) -> JsonObject:
    payload = _object(value, {"key", "spec"}, where)
    key = validate_job_key(payload["key"], f"{where}.key")
    spec = validate_job_spec(payload["spec"], f"{where}.spec")
    if key["job_id"] != spec["attempt_id"]:
        raise ConfigError(f"{where}: key.job_id/spec.attempt_id не совпадают")
    return payload


def validate_wire_lookup_input(value: object, where: str) -> JsonObject:
    payload = _object(value, {"key"}, where)
    validate_job_key(payload["key"], f"{where}.key")
    return payload


def validate_wire_lookup_output(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    status = value.get("status")
    payload = _object(
        value, {"status", "snapshot"} if status == "found" else {"status"}, where
    )
    _choice(status, ("found", "not_found"), f"{where}.status")
    if status == "found":
        validate_execution_snapshot(payload["snapshot"], f"{where}.snapshot")
    return payload


def validate_wire_cancel_input(value: object, where: str) -> JsonObject:
    payload = _object(value, {"key", "job_sha256"}, where)
    validate_job_key(payload["key"], f"{where}.key")
    validate_intent_sha256(payload["job_sha256"], f"{where}.job_sha256")
    return payload


def validate_wire_ack_output(value: object, where: str) -> JsonObject:
    receipt = _object(value, {"job_ref", "report_sha256", "report_acked"}, where)
    validate_job_ref(receipt["job_ref"], f"{where}.job_ref")
    validate_intent_sha256(receipt["report_sha256"], f"{where}.report_sha256")
    if receipt["report_acked"] is not True:
        raise ConfigError(f"{where}.report_acked должен быть true")
    return receipt


def validate_execution_wire_error(value: object, where: str) -> JsonObject:
    error = _object(value, {"code", "message", "details"}, where)
    _choice(error["code"], WIRE_ERROR_CODES, f"{where}.code")
    _text(error["message"], f"{where}.message", 4000, minimum=1)
    if error["details"] is not None:
        if (
            not isinstance(error["details"], dict)
            or len(canonical_execution_bytes(error["details"])) > 8192
        ):
            raise ConfigError(
                f"{where}.details должен быть объектом до 8192 canonical bytes либо null"
            )
    return error


_WIRE_INPUTS = {
    "hello": validate_wire_hello_input,
    "submit": validate_wire_submit_input,
    "lookup": validate_wire_lookup_input,
    "cancel": validate_wire_cancel_input,
    "ack_report": validate_execution_release_input,
    "release": validate_execution_release_input,
}
_WIRE_OUTPUTS = {
    "hello": validate_wire_hello_output,
    "submit": validate_execution_admission,
    "lookup": validate_wire_lookup_output,
    "cancel": validate_execution_cancel_output,
    "ack_report": validate_wire_ack_output,
    "release": validate_execution_release_output,
}


def validate_execution_wire_request(value: object, where: str) -> JsonObject:
    request = _object(value, {"wire_version", "request_id", "op", "input"}, where)
    _integer(request["wire_version"], f"{where}.wire_version", 1, 1)
    _id(request["request_id"], f"{where}.request_id")
    op = _choice(request["op"], tuple(_WIRE_INPUTS), f"{where}.op")
    _WIRE_INPUTS[op](request["input"], f"{where}.input")
    return request


def validate_execution_wire_response(
    value: object, where: str, *, op: str
) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    response = _object(
        value,
        {"wire_version", "request_id", "error" if "error" in value else "result"},
        where,
    )
    _integer(response["wire_version"], f"{where}.wire_version", 1, 1)
    _id(response["request_id"], f"{where}.request_id")
    _choice(op, tuple(_WIRE_OUTPUTS), f"{where}.op")
    if "error" in response:
        validate_execution_wire_error(response["error"], f"{where}.error")
    else:
        _WIRE_OUTPUTS[op](response["result"], f"{where}.result")
    return response


def _pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    value: dict[str, object] = {}
    for key, item in pairs:
        if key in value:
            raise ConfigError(f"JSON содержит повторный ключ: {key}")
        value[key] = item
    return value


def _reject_float(value: str) -> NoReturn:
    raise ConfigError("PE JSON не допускает float/non-finite")


def _decode_frame(frame: bytes) -> object:
    if (
        not isinstance(frame, bytes)
        or not frame.endswith(b"\n")
        or frame.endswith(b"\r\n")
        or len(frame) - 1 > FRAME_MAX_BYTES
        or frame == b"\n"
        or b"\n" in frame[:-1]
    ):
        raise ConfigError("невалидный NDJSON frame")
    try:
        value = json.loads(
            frame[:-1].decode("utf-8"),
            object_pairs_hook=_pairs,
            parse_float=_reject_float,
            parse_constant=_reject_float,
        )
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise ConfigError("невалидный JSON/UTF-8 frame") from exc
    _json(value, "frame")
    return value


def _encode_frame(value: JsonObject) -> bytes:
    payload = canonical_execution_bytes(value)
    if len(payload) > FRAME_MAX_BYTES:
        raise ConfigError("NDJSON payload превышает 1048576 bytes")
    return payload + b"\n"


def encode_execution_request(value: JsonObject) -> bytes:
    return _encode_frame(validate_execution_wire_request(value, "request"))


def decode_execution_request(frame: bytes) -> JsonObject:
    return validate_execution_wire_request(_decode_frame(frame), "request")


def encode_execution_response(value: JsonObject, *, op: str) -> bytes:
    return _encode_frame(validate_execution_wire_response(value, "response", op=op))


def decode_execution_response(frame: bytes, *, op: str, request_id: str) -> JsonObject:
    response = validate_execution_wire_response(_decode_frame(frame), "response", op=op)
    if response["request_id"] != request_id:
        raise ConfigError("response.request_id не совпадает с request")
    return response
