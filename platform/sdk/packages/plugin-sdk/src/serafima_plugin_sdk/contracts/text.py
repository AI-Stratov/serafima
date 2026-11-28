from __future__ import annotations

from collections.abc import Callable
from typing import cast

from serafima_plugin_api import ConfigError
from serafima_plugin_api.context import JsonObject

from . import _exact_keys, _integer
from .assistant import (
    _positive_int,
    validate_handoff,
    validate_turn_state,
)
from .assistant_sc import _id, _nullable_positive_int
from .tools import _nonempty

TEXT_OPS = ("submit", "cancel", "get", "history")
TEXT_MODES = ("queued", "interrupt")
TEXT_TRIGGER_KINDS = ("user_input", "work_result")
TEXT_ERROR_CODES = (
    "bad_request",
    "input_id_conflict",
    "unavailable",
    "not_ready",
    "stopping",
    "timeout",
    "entry_too_large",
    "failed",
    "not_found",
)
TEXT_MAX_CHARS = 8000
TEXT_HISTORY_MAX_LIMIT = 10

_SUBMIT_KEYS = {"request_id", "op", "conversation_id", "input_id", "text", "mode"}
_TURN_KEYS = {"request_id", "op", "conversation_id", "turn_id"}
_HISTORY_KEYS = {"request_id", "op", "conversation_id", "before_seq", "limit"}


def _text(value: object, where: str) -> str:
    text = _nonempty(value, where)
    if not text.strip():
        raise ConfigError(f"{where} должен быть непустым после strip")
    if len(text) > TEXT_MAX_CHARS:
        raise ConfigError(f"{where} должен быть не длиннее {TEXT_MAX_CHARS} символов")
    return text


def _mode(value: object, where: str) -> str:
    if value not in TEXT_MODES:
        raise ConfigError(f"{where} должен быть одним из: {', '.join(TEXT_MODES)}")
    return cast(str, value)


def validate_text_request(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    op = value.get("op")
    if op == "submit":
        mode = value.get("mode")
        if mode not in TEXT_MODES:
            raise ConfigError(
                f"{where}.mode должен быть одним из: {', '.join(TEXT_MODES)}"
            )
        keys = _SUBMIT_KEYS | ({"target_turn_id"} if mode == "interrupt" else set())
    elif op in ("cancel", "get"):
        keys = _TURN_KEYS
    elif op == "history":
        keys = _HISTORY_KEYS
    else:
        raise ConfigError(f"{where}.op должен быть одним из: {', '.join(TEXT_OPS)}")
    _exact_keys(value, keys, where)
    _nonempty(value["request_id"], f"{where}.request_id")
    _id(value["conversation_id"], f"{where}.conversation_id")
    if op == "submit":
        _nonempty(value["input_id"], f"{where}.input_id")
        _text(value["text"], f"{where}.text")
        if mode == "interrupt":
            _nonempty(value["target_turn_id"], f"{where}.target_turn_id")
    elif op == "history":
        if value["before_seq"] is not None:
            _positive_int(value["before_seq"], f"{where}.before_seq")
        limit = _integer(value["limit"], f"{where}.limit")
        if not 1 <= limit <= TEXT_HISTORY_MAX_LIMIT:
            raise ConfigError(
                f"{where}.limit должен быть от 1 до {TEXT_HISTORY_MAX_LIMIT}"
            )
    else:
        _nonempty(value["turn_id"], f"{where}.turn_id")
    return cast(JsonObject, value)


def validate_text_error(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"code", "message"}, where)
    if value["code"] not in TEXT_ERROR_CODES:
        raise ConfigError(
            f"{where}.code должен быть одним из: {', '.join(TEXT_ERROR_CODES)}"
        )
    _nonempty(value["message"], f"{where}.message")
    return cast(JsonObject, value)


def validate_text_response(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    ok = value.get("ok")
    if not isinstance(ok, bool):
        raise ConfigError(f"{where}.ok должен быть булевым")
    _exact_keys(value, {"request_id", "ok", "result" if ok else "error"}, where)
    _nonempty(value["request_id"], f"{where}.request_id")
    if ok:
        if not isinstance(value["result"], dict):
            raise ConfigError(f"{where}.result должен быть объектом")
    else:
        validate_text_error(value["error"], f"{where}.error")
    return cast(JsonObject, value)


def validate_text_trigger(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    kind = value.get("kind")
    if kind == "user_input":
        _exact_keys(value, {"kind", "input_id", "text"}, where)
        _nonempty(value["input_id"], f"{where}.input_id")
        _nonempty(value["text"], f"{where}.text")
    elif kind == "work_result":
        _exact_keys(value, {"kind", "event_id", "accepted_result_ref", "goal"}, where)
        _nonempty(value["event_id"], f"{where}.event_id")
        _nonempty(value["accepted_result_ref"], f"{where}.accepted_result_ref")
        _nonempty(value["goal"], f"{where}.goal")
    else:
        raise ConfigError(
            f"{where}.kind должен быть одним из: {', '.join(TEXT_TRIGGER_KINDS)}"
        )
    return cast(JsonObject, value)


def validate_text_reply(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"reply_id", "text", "handoff"}, where)
    _nonempty(value["reply_id"], f"{where}.reply_id")
    _nonempty(value["text"], f"{where}.text")
    validate_handoff(value["handoff"], f"{where}.handoff")
    return cast(JsonObject, value)


def _validate_text_entry(
    value: object, where: str, trigger_validator: Callable[[object, str], JsonObject]
) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(
        value,
        {
            "conversation_id",
            "turn_id",
            "accepted_seq",
            "execution_seq",
            "state",
            "cancel_requested",
            "trigger",
            "reply",
            "error",
        },
        where,
    )
    _id(value["conversation_id"], f"{where}.conversation_id")
    _nonempty(value["turn_id"], f"{where}.turn_id")
    _positive_int(value["accepted_seq"], f"{where}.accepted_seq")
    _nullable_positive_int(value["execution_seq"], f"{where}.execution_seq")
    validate_turn_state(value["state"], f"{where}.state")
    if not isinstance(value["cancel_requested"], bool):
        raise ConfigError(f"{where}.cancel_requested должен быть булевым")
    trigger_validator(value["trigger"], f"{where}.trigger")
    if value["reply"] is not None:
        validate_text_reply(value["reply"], f"{where}.reply")
    if value["error"] is not None:
        validate_text_error(value["error"], f"{where}.error")
    return cast(JsonObject, value)


def validate_text_entry(value: object, where: str) -> JsonObject:
    return _validate_text_entry(value, where, validate_text_trigger)
