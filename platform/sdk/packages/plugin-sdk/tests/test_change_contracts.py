from __future__ import annotations

import copy
import json
from importlib.resources import files

import pytest

from serafima_plugin_api import ConfigError, ServiceError
from serafima_plugin_sdk.contracts import _change_shapes
from serafima_plugin_sdk.contracts._change_validation import finalize
from serafima_plugin_sdk.contracts.change_execution import (
    canonical_change_bytes,
    change_sha256,
    decode_request,
    decode_response,
    encode_request,
    encode_response,
    parse_change_json,
    unittest_outcome,
)
from serafima_plugin_sdk.contracts.execution import decode_execution_request
from serafima_plugin_sdk.clients.change import ChangeClient
from serafima_plugin_sdk.clients.change import ChangeCoordinatorClient
from serafima_plugin_sdk.clients.change_execution import ChangeExecutionClient
from serafima_plugin_sdk.contracts.change import decode_author_output

RESOURCE = files("serafima_plugin_sdk").joinpath("resources/code_change")
VECTORS = json.loads(RESOURCE.joinpath("vectors.json").read_bytes())
EXAMPLES = {
    row["contract"]: row["value"]
    for row in VECTORS
    if row["id"] == "valid-" + row["contract"]
}


@pytest.mark.parametrize("vector", VECTORS, ids=lambda v: v["id"])
def test_closed_ch_contracts(vector):
    def validate():
        result = getattr(_change_shapes, "_shape_" + vector["contract"])(
            vector["value"], "vector"
        )
        return finalize(result, "vector")

    if vector["valid"]:
        validate()
        assert canonical_change_bytes(vector["value"]).decode() == vector["canonical"]
        assert change_sha256(vector["value"]) == vector["sha256"]
    else:
        with pytest.raises(ConfigError):
            validate()


@pytest.mark.parametrize(
    "vector",
    json.loads(RESOURCE.joinpath("canonical.json").read_bytes()),
    ids=lambda v: v["id"],
)
def test_ch_canonical_vectors(vector):
    assert canonical_change_bytes(vector["value"]).decode() == vector["canonical"]
    assert change_sha256(vector["value"]) == vector["sha256"]


@pytest.mark.parametrize(
    "vector",
    json.loads(RESOURCE.joinpath("invalid_json.json").read_bytes()),
    ids=lambda v: v["id"],
)
def test_raw_json_rejects_duplicate_float_out_of_range_and_invalid_unicode(vector):
    with pytest.raises(ConfigError):
        parse_change_json(vector["raw"].encode())


def test_wire2_preserves_wire1_and_correlates_responses():
    request = {
        "wire_version": 2,
        "request_id": "r1",
        "op": "profiles.get",
        "input": EXAMPLES["profiles_input"],
    }
    frame = encode_request(request)
    assert decode_request(frame) == request
    with pytest.raises(ConfigError):
        decode_execution_request(frame)
    response = {
        "wire_version": 2,
        "request_id": "r1",
        "result": EXAMPLES["profiles_output"],
    }
    assert (
        decode_response(
            encode_response(response, op="profiles.get"),
            op="profiles.get",
            request_id="r1",
        )
        == response
    )
    with pytest.raises(ConfigError):
        decode_response(
            encode_response(response, op="profiles.get"),
            op="profiles.get",
            request_id="other",
        )
    for malformed in (
        frame[:-1],
        frame[:-1] + b"\r\n",
        b"\n",
        frame + b"\n",
        b'{"wire_version":2,"wire_version":2}\n',
    ):
        with pytest.raises(ConfigError):
            decode_request(malformed)
    old = dict(request, wire_version=1)
    with pytest.raises(ConfigError):
        encode_request(old)


def test_author_raw_bytes_and_required_nullable_fields_are_bounded():
    assert (
        decode_author_output(b'{"summary":"fixture","closure":null}')["closure"] is None
    )
    for raw in (
        b'{"summary":"fixture"}',
        b'{"summary":"fixture","closure":null}' + b" " * 262144,
    ):
        with pytest.raises(ConfigError):
            decode_author_output(raw)


@pytest.mark.parametrize(
    "status,category,exit_code,expected",
    [
        ("pass", None, 0, "pass"),
        ("pass", None, 1, "unknown"),
        ("fail", "assertion", 1, "assertion_failure"),
        ("fail", "assertion", 0, "unknown"),
        ("fail", "infrastructure", 1, "unknown"),
        ("skipped", None, 0, "unknown"),
    ],
)
def test_unittest_proof_does_not_guess_from_exit_code(
    status, category, exit_code, expected
):
    report = {
        "version": 1,
        "cases": [{"id": "case", "status": status, "category": category}],
    }
    assert unittest_outcome(report, exit_code, expected_case_id="case") == expected
    assert (
        unittest_outcome(report, exit_code, expected_case_id="different") == "unknown"
    )
    assert unittest_outcome({"version": 1, "cases": []}, exit_code) == "unknown"


@pytest.mark.asyncio
async def test_typed_clients_preserve_context_copy_input_and_reject_foreign_reply():
    context = object()
    payload = copy.deepcopy(EXAMPLES["execution_submit_input"])
    expected = copy.deepcopy(EXAMPLES["execution_admission"])
    seen = []

    async def caller(value, actual_context):
        seen.append(actual_context)
        value["spec"]["stage_id"] = "caller_mutation"
        return expected

    client = ChangeExecutionClient(caller)
    assert await client.submit(payload, context) == expected
    assert payload["spec"]["stage_id"] == "edit1"
    assert seen == [context]
    expected["job_ref"]["key"]["job_id"] = "other"
    with pytest.raises(ServiceError, match="does not match"):
        await client.submit(payload, context)


@pytest.mark.asyncio
async def test_admission_client_requires_full_v2_intent_hash():
    payload = copy.deepcopy(EXAMPLES["accept_input"])
    receipt = copy.deepcopy(EXAMPLES["admission"])
    receipt["intent_sha256"] = change_sha256(payload)

    async def caller(value, context):
        return receipt

    client = ChangeClient(caller)
    assert await client.accept(payload) == receipt
    receipt["intent_sha256"] = "f" * 64
    with pytest.raises(ServiceError):
        await client.accept(payload)


@pytest.mark.asyncio
async def test_change_coordinator_client_correlates_work_reference():
    result = copy.deepcopy(EXAMPLES["work_view"])
    seen = []

    async def caller(payload, context):
        seen.append(context)
        return result

    context = object()
    client = ChangeCoordinatorClient(caller)
    payload = {"work_ref": copy.deepcopy(result["work_ref"])}
    assert await client.advance(payload, context) == result
    assert seen == [context]
    result["work_ref"]["work_id"] = "different"
    with pytest.raises(ServiceError):
        await client.advance(payload, context)
