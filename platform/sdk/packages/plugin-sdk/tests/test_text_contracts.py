import hashlib
import json

import pytest

from serafima_plugin_api import ConfigError
from serafima_plugin_sdk import (
    validate_text_entry,
    validate_text_error,
    validate_text_reply,
    validate_text_request,
    validate_text_response,
    validate_text_trigger,
)

VECTOR_TEXT = "Привет\nСима 🐈"
VECTOR_CANONICAL = (
    '{"mutation":{"conversation_id":"a","input_id":"input_1","mode":"queued",'
    '"op":"submit","text":"Привет\\nСима 🐈"},"server_id":"fixture_server"}'
)
VECTOR_UTF8_HEX = (
    "7b226d75746174696f6e223a7b22636f6e766572736174696f6e5f6964223a2261222c"
    "22696e7075745f6964223a22696e7075745f31222c226d6f6465223a22717565756564"
    "222c226f70223a227375626d6974222c2274657874223a22d09fd180d0b8d0b2d0b5d1"
    "825c6ed0a1d0b8d0bcd0b020f09f9088227d2c227365727665725f6964223a22666978"
    "747572655f736572766572227d"
)
VECTOR_SHA256 = "cae2b7e71465fee164957c9a19172791ecea1e75b1710e2fae526cd24e6096aa"
VECTOR_BYTE_COUNT = 153


def submit_request(**overrides):
    payload = {
        "request_id": "req_1",
        "op": "submit",
        "conversation_id": "a",
        "input_id": "input_1",
        "text": VECTOR_TEXT,
        "mode": "queued",
    }
    payload.update(overrides)
    return payload


def turn_request(**overrides):
    payload = {
        "request_id": "req_1",
        "op": "get",
        "conversation_id": "a",
        "turn_id": "t1",
    }
    payload.update(overrides)
    return payload


def history_request(**overrides):
    payload = {
        "request_id": "req_3",
        "op": "history",
        "conversation_id": "a",
        "before_seq": None,
        "limit": 10,
    }
    payload.update(overrides)
    return payload


def ok_response(**overrides):
    payload = {"request_id": "req_1", "ok": True, "result": {"turn_id": "t1"}}
    payload.update(overrides)
    return payload


def error_response(**overrides):
    payload = {
        "request_id": "req_1",
        "ok": False,
        "error": {"code": "not_found", "message": "turn отсутствует"},
    }
    payload.update(overrides)
    return payload


def user_trigger(**overrides):
    payload = {"kind": "user_input", "input_id": "input_1", "text": VECTOR_TEXT}
    payload.update(overrides)
    return payload


def work_trigger(**overrides):
    payload = {
        "kind": "work_result",
        "event_id": "event_1",
        "accepted_result_ref": "work:exec:1:result",
        "goal": "Собрать отчёт.",
    }
    payload.update(overrides)
    return payload


def reply(**overrides):
    payload = {
        "reply_id": "assistant-1:a:t1:reply",
        "text": "Ответ a1.",
        "handoff": "accepted",
    }
    payload.update(overrides)
    return payload


def entry(**overrides):
    payload = {
        "conversation_id": "a",
        "turn_id": "t1",
        "accepted_seq": 1,
        "execution_seq": 1,
        "state": "answered",
        "cancel_requested": False,
        "trigger": user_trigger(),
        "reply": reply(),
        "error": None,
    }
    payload.update(overrides)
    return payload


@pytest.mark.parametrize(
    "request_value",
    [submit_request(), submit_request(mode="interrupt", target_turn_id="t1")],
)
def test_submit_request_accepted(request_value):
    assert validate_text_request(request_value, "req") == request_value


@pytest.mark.parametrize("op", ["cancel", "get"])
def test_turn_request_accepted(op):
    assert validate_text_request(turn_request(op=op), "req") == turn_request(op=op)


def test_history_request_accepted():
    assert validate_text_request(history_request(), "req") == history_request()


def test_history_positive_before_seq_accepted():
    value = history_request(before_seq=7, limit=1)
    assert validate_text_request(value, "req") == value


@pytest.mark.parametrize(
    "overrides",
    [
        {"request_id": ""},
        {"request_id": None},
        {"conversation_id": True},
        {"conversation_id": "A"},
        {"input_id": ""},
        {"text": ""},
        {"text": "   \n "},
        {"text": "а" * 8001},
        {"text": 5},
        {"mode": "async"},
        {"op": "subscribe"},
        {"op": None},
        {"source_ref": "text:gateway:a:input_1"},
        {"reply_to": {"route": "text:gateway", "destination": "a"}},
        {"mode": "queued", "target_turn_id": "t1"},
        {"mode": "interrupt", "target_turn_id": None},
        {"mode": "interrupt", "target_turn_id": ""},
        {"extra": 1},
    ],
)
def test_submit_request_rejected(overrides):
    with pytest.raises(ConfigError):
        validate_text_request(submit_request(**overrides), "req")


def test_interrupt_without_target_rejected():
    with pytest.raises(ConfigError, match="target_turn_id"):
        validate_text_request(
            submit_request(**{"mode": "interrupt", "target_turn_id": None}), "req"
        )


@pytest.mark.parametrize(
    "overrides",
    [
        {"turn_id": ""},
        {"turn_id": True},
        {"turn_id": None},
        {"target": "x"},
    ],
)
def test_turn_request_rejected(overrides):
    with pytest.raises(ConfigError):
        validate_text_request(turn_request(**overrides), "req")


@pytest.mark.parametrize(
    "overrides",
    [
        {"before_seq": 0},
        {"before_seq": -1},
        {"before_seq": "5"},
        {"before_seq": True},
        {"limit": 0},
        {"limit": 11},
        {"limit": True},
        {"limit": "3"},
        {"limit": None},
        {"next": 1},
    ],
)
def test_history_request_rejected(overrides):
    with pytest.raises(ConfigError):
        validate_text_request(history_request(**overrides), "req")


def test_ok_response_accepted():
    assert validate_text_response(ok_response(), "res") == ok_response()


def test_error_response_accepted():
    assert validate_text_response(error_response(), "res") == error_response()


@pytest.mark.parametrize(
    "overrides",
    [
        {"ok": "true"},
        {"ok": None},
        {"ok": True, "result": []},
        {"ok": True, "result": None},
        {"ok": False, "error": {"code": "boom", "message": "x"}},
        {"ok": False, "error": {"code": "not_found"}},
        {"ok": False, "error": {"code": "not_found", "message": ""}},
        {"ok": False, "error": None},
        {"request_id": ""},
        {"ok": False, "result": {}},
    ],
)
def test_response_rejected(overrides):
    payload = ok_response()
    for key, value in overrides.items():
        if value is None:
            payload.pop(key, None)
        else:
            payload[key] = value
    with pytest.raises(ConfigError):
        validate_text_response(payload, "res")


def test_text_error_accepted():
    assert validate_text_error(
        {"code": "bad_request", "message": "нет поля"}, "err"
    ) == {"code": "bad_request", "message": "нет поля"}


def test_text_error_unknown_code_rejected():
    with pytest.raises(ConfigError, match="code"):
        validate_text_error({"code": "conflict", "message": "x"}, "err")


@pytest.mark.parametrize("trigger_value", [user_trigger(), work_trigger()])
def test_trigger_accepted(trigger_value):
    assert validate_text_trigger(trigger_value, "trigger") == trigger_value


@pytest.mark.parametrize(
    "overrides",
    [
        {"kind": "timer"},
        {"kind": None},
        {"input_id": ""},
        {"text": None},
        {"event_id": 5},
        {"accepted_result_ref": ""},
        {"goal": None},
        {"extra": 1},
    ],
)
def test_trigger_rejected(overrides):
    with pytest.raises(ConfigError):
        validate_text_trigger(user_trigger(**overrides), "trigger")


def test_reply_accepted():
    assert validate_text_reply(reply(), "reply") == reply()


@pytest.mark.parametrize(
    "overrides",
    [
        {"reply_id": ""},
        {"text": 5},
        {"handoff": "delivered"},
        {"handoff": None},
        {"seq": 1},
    ],
)
def test_reply_rejected(overrides):
    with pytest.raises(ConfigError):
        validate_text_reply(reply(**overrides), "reply")


@pytest.mark.parametrize(
    "value",
    [
        entry(),
        entry(execution_seq=None),
        entry(state="running", reply=None),
        entry(trigger=work_trigger()),
        entry(state="failed", reply=None, error={"code": "failed", "message": "x"}),
    ],
)
def test_entry_accepted(value):
    assert validate_text_entry(value, "entry") == value


@pytest.mark.parametrize(
    "overrides",
    [
        {"conversation_id": True},
        {"turn_id": ""},
        {"accepted_seq": 0},
        {"accepted_seq": True},
        {"accepted_seq": None},
        {"execution_seq": 0},
        {"execution_seq": "1"},
        {"state": "pending"},
        {"cancel_requested": 1},
        {"cancel_requested": None},
        {"trigger": None},
        {"reply": {}},
        {"error": {"code": "failed"}},
        {"input_id": "i1"},
    ],
)
def test_entry_rejected(overrides):
    with pytest.raises(ConfigError):
        validate_text_entry(entry(**overrides), "entry")


def test_frozen_outbox_hash_vector():
    mutation = {
        key: value for key, value in submit_request().items() if key != "request_id"
    }
    canonical = json.dumps(
        {"server_id": "fixture_server", "mutation": mutation},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    raw = canonical.encode("utf-8")
    assert canonical == VECTOR_CANONICAL
    assert raw.hex() == VECTOR_UTF8_HEX
    assert hashlib.sha256(raw).hexdigest() == VECTOR_SHA256
    assert len(raw) == VECTOR_BYTE_COUNT
