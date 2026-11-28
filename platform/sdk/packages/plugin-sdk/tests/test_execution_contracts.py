import copy
import hashlib
import json
from pathlib import Path

import pytest
from serafima_plugin_api import ConfigError, ServiceError
from serafima_plugin_sdk import (
    ExecutionClient,
    canonical_execution_bytes,
    decode_execution_request,
    decode_execution_response,
    encode_execution_request,
    encode_execution_response,
    execution_sha256,
    job_sha256,
    report_sha256,
    spec_sha256,
    validate_execution_snapshot,
    validate_execution_report,
    validate_execution_wire_error,
    validate_execution_wire_request,
    validate_job_spec,
)
from serafima_plugin_sdk.contracts.verification import candidate_sha256, plan_sha256

from pe_examples import HASHES, VECTORS, WORK_REF, snapshot, vector


def test_frozen_recipe_and_distinct_hashes_are_byte_exact():
    recipe = (
        Path(__file__).parent / "fixtures/production-report-recipe.json"
    ).read_bytes()
    assert recipe.endswith(b"\n")
    assert hashlib.sha256(recipe).hexdigest() == VECTORS["recipe_sha256"]
    actual = []
    for item in VECTORS["hash_vectors"]:
        assert canonical_execution_bytes(item["preimage"]) == item["canonical"].encode(
            "utf-8"
        )
        assert execution_sha256(item["preimage"]) == item["sha256"]
    actual.extend(
        [
            plan_sha256(vector("plan")),
            spec_sha256(vector("spec")),
            job_sha256(vector("job")["key"], vector("spec")),
            report_sha256(vector("report")),
            candidate_sha256(vector("candidate")),
        ]
    )
    actual.append(
        hashlib.sha256(VECTORS["accepted_text"]["text"].encode("utf-8")).hexdigest()
    )
    assert len(set(actual)) == 6
    assert actual[-1] == VECTORS["accepted_text"]["sha256"]
    assert (
        VECTORS["accepted_text"]["text"].encode("utf-8").hex()
        == VECTORS["accepted_text"]["utf8_hex"]
    )
    assert (
        HASHES["unicode_composed"]["sha256"] != HASHES["unicode_decomposed"]["sha256"]
    )


@pytest.mark.parametrize(
    "value",
    [
        1.0,
        float("nan"),
        float("inf"),
        "\ud800",
        {"x": "\udfff"},
        {1: "x"},
        {"number": -(2**63) - 1},
        {"number": 2**64},
    ],
)
def test_pe_canonical_rejects_unsupported_json(value):
    with pytest.raises(ConfigError):
        canonical_execution_bytes(value)


def test_integer_edges_and_bool_are_preserved():
    value = {"low": -(2**63), "high": 2**64 - 1, "flag": True}
    assert json.loads(canonical_execution_bytes(value)) == value


@pytest.mark.parametrize(
    "case", VECTORS["invalid_spec_cases"], ids=lambda item: item["id"]
)
def test_frozen_invalid_specs(case):
    spec = vector("spec")
    spec[case["field"]] = case["value"]
    with pytest.raises(ConfigError):
        validate_job_spec(spec, "spec")


@pytest.mark.parametrize(
    "field,limit",
    [
        ("goal", 8000),
        ("context_text", 16000),
        ("previous_report", 64000),
        ("feedback", 4000),
    ],
)
def test_spec_unicode_limits_count_scalars(field, limit):
    spec = vector("spec")
    spec[field] = "😀" * limit
    validate_job_spec(spec, "spec")
    spec[field] += "😀"
    with pytest.raises(ConfigError):
        validate_job_spec(spec, "spec")


def test_nullable_repair_fields_are_independent():
    for previous, feedback in [(None, ""), ("", None), ("", "")]:
        spec = vector("spec")
        spec.update(previous_report=previous, feedback=feedback)
        validate_job_spec(spec, "spec")


@pytest.mark.parametrize(
    "over",
    [
        {"seq": True},
        {"seq": 0},
        {"seq": 2**64},
        {"report_sha256": "0" * 64},
        {"state": "running"},
        {"report": None},
        {"extra": 1},
    ],
)
def test_snapshot_rejects_bad_state_or_hash(over):
    value = snapshot()
    value.update(over)
    with pytest.raises(ConfigError):
        validate_execution_snapshot(value, "snapshot")


def test_tombstone_has_no_invented_report():
    value = snapshot()
    value.update(
        state="cancelled_before_start",
        seq=1,
        cancel_requested=True,
        report=None,
        report_sha256=None,
        cleanup="done",
    )
    validate_execution_snapshot(value, "snapshot")
    value["cancel_requested"] = False
    with pytest.raises(ConfigError):
        validate_execution_snapshot(value, "snapshot")


def test_blank_done_is_rejected_but_incomplete_text_is_preserved():
    report = vector("report")
    report["text"] = " \n"
    with pytest.raises(ConfigError):
        validate_execution_report(report, "report")
    report["outcome"] = "incomplete"
    assert validate_execution_report(report, "report")["text"] == " \n"


def test_error_details_limit_counts_canonical_utf8_bytes():
    error = {
        "code": "busy",
        "message": "Нет свободного слота",
        "details": {"x": "é" * 4092},
    }
    assert (
        len(
            json.dumps(
                error["details"], ensure_ascii=False, separators=(",", ":")
            ).encode("utf-8")
        )
        == 8192
    )
    validate_execution_wire_error(error, "error")
    error["details"]["x"] += "é"
    with pytest.raises(ConfigError):
        validate_execution_wire_error(error, "error")
    error = {"code": "not_a_wire_code", "message": "Ошибка", "details": None}
    with pytest.raises(ConfigError):
        validate_execution_wire_error(error, "error")


def test_json_surrogate_pair_decodes_to_one_scalar_without_normalization():
    request = {
        "wire_version": 1,
        "request_id": "rpc_1",
        "op": "submit",
        "input": vector("job"),
    }
    request["input"]["spec"]["goal"] = "😀 é"
    frame = json.dumps(request, ensure_ascii=True).encode("ascii") + b"\n"
    assert decode_execution_request(frame) == request


def test_correlated_wire_errors_round_trip():
    response = {
        "wire_version": 1,
        "request_id": "rpc_1",
        "error": {
            "code": "incompatible",
            "message": "Неподдержанная версия",
            "details": None,
        },
    }
    assert (
        decode_execution_response(
            encode_execution_response(response, op="hello"),
            op="hello",
            request_id="rpc_1",
        )
        == response
    )


@pytest.mark.parametrize("case", VECTORS["frame_boundaries"]["cases"])
def test_frozen_frame_boundaries(case):
    base = VECTORS["frame_boundaries"]["base_json"].encode()
    payload = base + b" " * (case.get("payload_bytes", len(base)) - len(base))
    frame = payload + bytes.fromhex(case["delimiter_hex"])
    if case["framing_accept"]:
        assert decode_execution_request(frame)["op"] == "hello"
    else:
        with pytest.raises(ConfigError):
            decode_execution_request(frame)


@pytest.mark.parametrize(
    "frame",
    [
        b"\n",
        b"{\xff}\n",
        b'{"wire_version":1,"request_id":"rpc_1","op":"hello","input":{},"op":"lookup"}\n',
        b'{"wire_version":1,\n"request_id":"rpc_1","op":"hello","input":{}}\n',
        b'{"wire_version":1.0,"request_id":"rpc_1","op":"hello","input":{}}\n',
        b'{"wire_version":1,"request_id":"rpc_1","op":"hello","input":{"x":"\\ud800"}}\n',
    ],
)
def test_invalid_frames_reject(frame):
    with pytest.raises(ConfigError):
        decode_execution_request(frame)


def test_wire_all_operations_round_trip_and_response_correlation():
    job = vector("candidate")["job_ref"]
    key = vector("job")["key"]
    operations = {
        "hello": (
            {},
            {
                "runner_id": "runner_a",
                "ledger_id": "ledger_a",
                "capacity": 1,
                "recipes": ["repo-report.v0"],
            },
        ),
        "submit": (
            {"key": key, "spec": vector("spec")},
            {"job_ref": job, "admission": "accepted"},
        ),
        "lookup": ({"key": key}, {"status": "found", "snapshot": snapshot()}),
        "cancel": (
            {"key": key, "job_sha256": job["job_sha256"]},
            {"job_ref": job, "cancel_requested": True},
        ),
        "ack_report": (
            {"job_ref": job, "report_sha256": HASHES["report"]["sha256"]},
            {
                "job_ref": job,
                "report_sha256": HASHES["report"]["sha256"],
                "report_acked": True,
            },
        ),
        "release": (
            {"job_ref": job, "report_sha256": HASHES["report"]["sha256"]},
            {"job_ref": job, "cleanup": "done"},
        ),
    }
    for op, (payload, result) in operations.items():
        request = {"wire_version": 1, "request_id": "rpc_1", "op": op, "input": payload}
        assert decode_execution_request(encode_execution_request(request)) == request
        response = {"wire_version": 1, "request_id": "rpc_1", "result": result}
        frame = encode_execution_response(response, op=op)
        assert decode_execution_response(frame, op=op, request_id="rpc_1") == response
        with pytest.raises(ConfigError):
            decode_execution_response(frame, op=op, request_id="other")
        with pytest.raises(ConfigError):
            validate_execution_wire_request({**request, "extra": None}, "request")


@pytest.mark.asyncio
async def test_execution_client_rejects_changed_attempt_and_wrong_read_ref():
    payload = {
        "attempt_ref": {"work_ref": dict(WORK_REF), "attempt_id": "attempt_1"},
        "spec": vector("spec"),
    }
    job = vector("candidate")["job_ref"]

    async def submit(value, context):
        assert value == payload
        return {"job_ref": copy.deepcopy(job), "admission": "accepted"}

    assert (await ExecutionClient(submit).submit(payload))["job_ref"] == job

    async def wrong_submit(value, context):
        result = copy.deepcopy(job)
        result["job_sha256"] = "0" * 64
        return {"job_ref": result, "admission": "accepted"}

    with pytest.raises(ServiceError, match="spec") as exc:
        await ExecutionClient(wrong_submit).submit(payload)
    assert exc.value.code == "execution_protocol_error"

    async def wrong_read(value, context):
        result = snapshot()
        result["job_ref"]["ledger_id"] = "different"
        return result

    with pytest.raises(ServiceError):
        await ExecutionClient(wrong_read).read({"job_ref": job})
