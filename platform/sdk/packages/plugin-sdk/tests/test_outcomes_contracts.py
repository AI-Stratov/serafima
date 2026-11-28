import copy
import json
from pathlib import Path

import pytest

from serafima_plugin_api import ConfigError, ServiceError
from serafima_plugin_sdk import (
    AssistantOutcomesClient,
    WorkFailureClient,
    failure_event_id_from_ref,
    failure_event_sha256,
    validate_entry_trigger,
    validate_entry_trigger_v3,
    validate_entry_view_v3,
    validate_failure_event_payload,
    validate_failure_event_receipt,
    validate_history_v3_output,
    validate_text_trigger,
    validate_text_trigger_v2,
    validate_work_failure_read_output,
    work_failure_id,
    work_failure_snapshot_sha256,
)

WORK = {"provider_instance_id": "work", "work_id": "w1"}
CONVERSATION = {"provider_instance_id": "assistant", "conversation_id": "a"}
TARGET = {"route": "fixture", "destination": "owner"}


def snapshot(goal="Подготовить отчёт"):
    preimage = {
        "work_ref": WORK,
        "admission": {
            "key": {"issuer_instance_id": "tools", "launch_id": "a" * 64},
            "work_ref": WORK,
            "intent_sha256": "b" * 64,
        },
        "goal": goal,
        "phase": "failed",
        "reason": {
            "code": "repair_exhausted",
            "message": "Проверка не пройдена",
            "details": None,
        },
        "assistant_return": {"conversation_ref": CONVERSATION, "reply_to": TARGET},
    }
    ref = {
        "work_ref": WORK,
        "failure_id": work_failure_id(WORK),
        "sha256": work_failure_snapshot_sha256(preimage),
    }
    return {
        "failure_ref": ref,
        **{key: value for key, value in preimage.items() if key != "work_ref"},
    }


def event():
    ref = snapshot()["failure_ref"]
    return {
        "event_id": failure_event_id_from_ref(ref),
        "failure_ref": ref,
        "conversation_ref": CONVERSATION,
        "reply_to": TARGET,
    }


def receipt(payload=None):
    payload = payload or event()
    return {key: value for key, value in payload.items() if key != "reply_to"} | {
        "event_sha256": failure_event_sha256(payload),
        "turn_id": "t1",
        "accepted_seq": 1,
    }


def trigger():
    payload = event()
    return {
        key: value for key, value in payload.items() if key != "conversation_ref"
    } | {"source_kind": "work_failure", "goal": snapshot()["goal"]}


def entry():
    return {
        "turn_id": "t1",
        "state": "answered",
        "cancel_requested": False,
        "reply_id": "reply1",
        "text": "Не удалось подготовить проверенный отчёт.",
        "handoff": "pending",
        "receipt": None,
        "error": None,
        "delivery_error": None,
        "conversation_id": "a",
        "accepted_seq": 1,
        "execution_seq": 1,
        "requested_mode": "queued",
        "effective_mode": "queued",
        "target_turn_id": None,
        "context_revision": 1,
        "context_basis_sha256": "c" * 64,
        "prepared_sha256": "d" * 64,
        "trigger": trigger(),
    }


def test_failure_snapshot_ref_and_separate_v3_trigger():
    value = snapshot()
    assert validate_work_failure_read_output(value, "output") == value
    assert validate_failure_event_payload(event(), "input") == event()
    assert validate_failure_event_receipt(receipt(), "output") == receipt()
    assert validate_entry_view_v3(entry(), "output") == entry()
    assert validate_entry_trigger_v3(trigger(), "trigger") == trigger()
    with pytest.raises(ConfigError):
        validate_entry_trigger(trigger(), "legacy")
    assert "accepted_result_ref" not in value
    assert "accepted_result_ref" not in event()


@pytest.mark.parametrize(
    "field,value",
    [
        ("goal", "Другой текст"),
        ("phase", "blocked"),
        ("reason", None),
        ("assistant_return", None),
        ("cleanup", []),
    ],
)
def test_frozen_snapshot_tampering_or_mutable_fields_rejected(field, value):
    payload = snapshot()
    payload[field] = value
    with pytest.raises(ConfigError):
        validate_work_failure_read_output(payload, "output")


def test_failure_event_identity_and_admission_are_correlated():
    payload = event()
    payload["event_id"] = "work:w1:result1"
    with pytest.raises(ConfigError):
        validate_failure_event_payload(payload, "input")
    payload = copy.deepcopy(snapshot())
    payload["admission"]["work_ref"]["work_id"] = "other"
    with pytest.raises(ConfigError):
        validate_work_failure_read_output(payload, "output")


@pytest.mark.asyncio
async def test_clients_reject_valid_but_uncorrelated_source_receipt_get_and_history():
    async def source(_payload, _context):
        return snapshot("Другой snapshot")

    with pytest.raises(ServiceError, match="failure_ref"):
        await WorkFailureClient(source).failure_read(
            {"failure_ref": snapshot()["failure_ref"]}
        )

    async def accepted(_payload, _context):
        changed = receipt()
        changed["event_sha256"] = "e" * 64
        return changed

    with pytest.raises(ServiceError, match="receipt"):
        await AssistantOutcomesClient(accepted).failure_accept(event())

    async def get(_payload, _context):
        return entry() | {"conversation_id": "other"}

    with pytest.raises(ServiceError, match="conversation"):
        await AssistantOutcomesClient(get).get_v3(
            {"conversation_id": "a", "turn_id": "t1"}
        )

    async def history(_payload, _context):
        return {
            "conversation_id": "other",
            "entries": [],
            "next_before_entry_seq": None,
        }

    with pytest.raises(ServiceError, match="conversation"):
        await AssistantOutcomesClient(history).history_v3(
            {"conversation_id": "a", "before_entry_seq": None, "limit": 1}
        )


@pytest.mark.asyncio
async def test_clients_accept_exact_correlated_failure_source_and_receipt():
    async def source(_payload, _context):
        return snapshot()

    async def accepted(_payload, _context):
        return receipt()

    assert (
        await WorkFailureClient(source).failure_read(
            {"failure_ref": snapshot()["failure_ref"]}
        )
        == snapshot()
    )
    assert await AssistantOutcomesClient(accepted).failure_accept(event()) == receipt()
    page = {"conversation_id": "a", "entries": [entry()], "next_before_entry_seq": None}
    assert validate_history_v3_output(page, "page") == page


def programmatic():
    return {
        "kind": "programmatic",
        "event_id": "opaque:event",
        "source_ref": "opaque:source",
        "event_kind": "future.domain.v7",
        "payload": {"text": "данные", "list": [None, True, 1.5]},
    }


def test_v2_transport_is_bounded_and_does_not_own_business_event_kinds():
    assert validate_text_trigger_v2(programmatic(), "trigger") == programmatic()
    with pytest.raises(ConfigError):
        validate_text_trigger(programmatic(), "legacy")
    user = {"kind": "user_input", "input_id": "input1", "text": "Привет"}
    assert validate_text_trigger_v2(user, "trigger") == user
    maximum = programmatic() | {"payload": {"x": "x" * 65535}}
    assert validate_text_trigger_v2(maximum, "trigger") == maximum
    maximum["payload"]["x"] += "x"
    with pytest.raises(ConfigError):
        validate_text_trigger_v2(maximum, "trigger")


@pytest.mark.parametrize(
    "field,value",
    [
        ("event_id", ""),
        ("source_ref", "x" * 4097),
        ("event_kind", "я" * 129),
        ("accepted_result_ref", {}),
        ("payload", []),
        ("payload", {"n": 2**53}),
        ("payload", {"n": float("nan")}),
        ("payload", {"n": object()}),
    ],
)
def test_v2_transport_malformed_or_oversize_rejected(field, value):
    with pytest.raises(ConfigError):
        validate_text_trigger_v2(programmatic() | {field: value}, "trigger")


def test_v2_transport_depth_is_bounded():
    payload = {}
    for _ in range(17):
        payload = {"nested": payload}
    with pytest.raises(ConfigError):
        validate_text_trigger_v2(programmatic() | {"payload": payload}, "trigger")


@pytest.mark.parametrize(
    "case",
    json.loads((Path(__file__).parent / "fixtures/text-v2-vectors.json").read_text())[
        "cases"
    ],
    ids=lambda case: case["id"],
)
def test_shared_text_v2_vectors(case):
    if case["valid"]:
        assert validate_text_trigger_v2(case["trigger"], "trigger") == case["trigger"]
    else:
        with pytest.raises(ConfigError):
            validate_text_trigger_v2(case["trigger"], "trigger")


def test_v2_payload_budget_counts_values_and_utf8_strings_including_keys():
    payload = {"x": [None] * 4094}
    assert validate_text_trigger_v2(programmatic() | {"payload": payload}, "trigger")
    payload["x"].append(None)
    with pytest.raises(ConfigError):
        validate_text_trigger_v2(programmatic() | {"payload": payload}, "trigger")
    payload = {"🐈": "я" * 32766}
    assert validate_text_trigger_v2(programmatic() | {"payload": payload}, "trigger")
    payload["🐈"] += "x"
    with pytest.raises(ConfigError):
        validate_text_trigger_v2(programmatic() | {"payload": payload}, "trigger")
