from __future__ import annotations

import re
from typing import cast

from serafima_plugin_api import ConfigError
from serafima_plugin_api.context import JsonObject

from . import _exact_keys, _integer
from .assistant import (
    _nullable_object,
    _nullable_string,
    _positive_int,
    validate_collect_output,
    validate_handoff,
    validate_turn_state,
)
from .delivery import (
    validate_delivery_receipt,
    validate_intent_sha256,
    validate_target,
)
from .tools import _nonempty

CONVERSATION_ID_PATTERN = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}\Z")
SC_MODES = ("queued", "interrupt")
ADMISSION_RESULTS = ("queued", "interrupt_requested", "target_finished")


def _id(value: object, where: str) -> str:
    if not isinstance(value, str) or CONVERSATION_ID_PATTERN.fullmatch(value) is None:
        raise ConfigError(f"{where} должен быть Id [a-z0-9][a-z0-9_-]{{0,63}}")
    return value


def _nonnegative_int(value: object, where: str) -> int:
    number = _integer(value, where)
    if number < 0:
        raise ConfigError(f"{where} не должен быть меньше 0")
    return number


def _nullable_positive_int(value: object, where: str) -> None:
    if value is not None:
        _positive_int(value, where)


def _nullable_nonnegative_int(value: object, where: str) -> None:
    if value is not None:
        _nonnegative_int(value, where)


def _nullable_hex64(value: object, where: str) -> None:
    if value is not None:
        validate_intent_sha256(value, where)


def _sc_mode(value: object, where: str) -> str:
    if value not in SC_MODES:
        raise ConfigError(f"{where} должен быть одним из: {', '.join(SC_MODES)}")
    return cast(str, value)


def validate_conversation_ref(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"provider_instance_id", "conversation_id"}, where)
    _nonempty(value["provider_instance_id"], f"{where}.provider_instance_id")
    _id(value["conversation_id"], f"{where}.conversation_id")
    return cast(JsonObject, value)


def validate_ensure_input(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"conversation_id"}, where)
    _id(value["conversation_id"], f"{where}.conversation_id")
    return cast(JsonObject, value)


def validate_ensure_output(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"conversation_ref"}, where)
    validate_conversation_ref(value["conversation_ref"], f"{where}.conversation_ref")
    return cast(JsonObject, value)


def validate_sc_submit_input(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    mode = value.get("mode")
    if mode not in SC_MODES:
        raise ConfigError(f"{where}.mode должен быть одним из: {', '.join(SC_MODES)}")
    keys = {"conversation_id", "input_id", "text", "source_ref", "reply_to", "mode"}
    if mode == "interrupt":
        keys = keys | {"target_turn_id"}
    _exact_keys(value, keys, where)
    _id(value["conversation_id"], f"{where}.conversation_id")
    _nonempty(value["input_id"], f"{where}.input_id")
    _nonempty(value["text"], f"{where}.text")
    _nonempty(value["source_ref"], f"{where}.source_ref")
    validate_target(value["reply_to"], f"{where}.reply_to")
    if mode == "interrupt":
        _nonempty(value["target_turn_id"], f"{where}.target_turn_id")
    return cast(JsonObject, value)


def validate_admission_receipt(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(
        value,
        {
            "conversation_id",
            "input_id",
            "turn_id",
            "accepted_seq",
            "requested_mode",
            "effective_mode",
            "target_turn_id",
            "result",
        },
        where,
    )
    _id(value["conversation_id"], f"{where}.conversation_id")
    _nonempty(value["input_id"], f"{where}.input_id")
    _nonempty(value["turn_id"], f"{where}.turn_id")
    _positive_int(value["accepted_seq"], f"{where}.accepted_seq")
    _sc_mode(value["requested_mode"], f"{where}.requested_mode")
    _sc_mode(value["effective_mode"], f"{where}.effective_mode")
    _nullable_string(value["target_turn_id"], f"{where}.target_turn_id")
    if value["result"] not in ADMISSION_RESULTS:
        raise ConfigError(
            f"{where}.result должен быть одним из: {', '.join(ADMISSION_RESULTS)}"
        )
    return cast(JsonObject, value)


def validate_sc_turn_id_input(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"conversation_id", "turn_id"}, where)
    _id(value["conversation_id"], f"{where}.conversation_id")
    _nonempty(value["turn_id"], f"{where}.turn_id")
    return cast(JsonObject, value)


SC_TURN_VIEW_KEYS = {
    "turn_id",
    "state",
    "input_id",
    "cancel_requested",
    "reply_id",
    "text",
    "handoff",
    "receipt",
    "error",
    "delivery_error",
    "conversation_id",
    "accepted_seq",
    "execution_seq",
    "requested_mode",
    "effective_mode",
    "target_turn_id",
    "context_revision",
    "context_basis_sha256",
    "prepared_sha256",
}


def _turn_view_fields(value: JsonObject, where: str) -> None:
    validate_turn_state(value["state"], f"{where}.state")
    if not isinstance(value["cancel_requested"], bool):
        raise ConfigError(f"{where}.cancel_requested должен быть булевым")
    _nullable_string(value["reply_id"], f"{where}.reply_id")
    _nullable_string(value["text"], f"{where}.text")
    validate_handoff(value["handoff"], f"{where}.handoff")
    if value["receipt"] is not None:
        validate_delivery_receipt(value["receipt"], f"{where}.receipt")
    _nullable_object(value["error"], f"{where}.error")
    _nullable_object(value["delivery_error"], f"{where}.delivery_error")
    _id(value["conversation_id"], f"{where}.conversation_id")
    _positive_int(value["accepted_seq"], f"{where}.accepted_seq")
    _nullable_positive_int(value["execution_seq"], f"{where}.execution_seq")
    _sc_mode(value["requested_mode"], f"{where}.requested_mode")
    _sc_mode(value["effective_mode"], f"{where}.effective_mode")
    _nullable_string(value["target_turn_id"], f"{where}.target_turn_id")
    _nullable_nonnegative_int(value["context_revision"], f"{where}.context_revision")
    _nullable_hex64(value["context_basis_sha256"], f"{where}.context_basis_sha256")
    _nullable_hex64(value["prepared_sha256"], f"{where}.prepared_sha256")


def validate_sc_turn_view(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, SC_TURN_VIEW_KEYS, where)
    _nonempty(value["turn_id"], f"{where}.turn_id")
    _nonempty(value["input_id"], f"{where}.input_id")
    _turn_view_fields(value, where)
    return cast(JsonObject, value)


def validate_sc_input_view(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(
        value,
        {
            "seq",
            "input_id",
            "text",
            "source_ref",
            "reply_to",
            "turn_id",
            "conversation_id",
        },
        where,
    )
    _positive_int(value["seq"], f"{where}.seq")
    _nonempty(value["input_id"], f"{where}.input_id")
    _nonempty(value["text"], f"{where}.text")
    _nonempty(value["source_ref"], f"{where}.source_ref")
    validate_target(value["reply_to"], f"{where}.reply_to")
    _nonempty(value["turn_id"], f"{where}.turn_id")
    _id(value["conversation_id"], f"{where}.conversation_id")
    return cast(JsonObject, value)


def validate_sc_cancel_output(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(
        value, {"conversation_id", "turn_id", "state", "cancel_requested"}, where
    )
    _id(value["conversation_id"], f"{where}.conversation_id")
    _nonempty(value["turn_id"], f"{where}.turn_id")
    validate_turn_state(value["state"], f"{where}.state")
    if not isinstance(value["cancel_requested"], bool):
        raise ConfigError(f"{where}.cancel_requested должен быть булевым")
    return cast(JsonObject, value)


def validate_sc_history_input(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"conversation_id", "before_input_seq", "limit"}, where)
    _id(value["conversation_id"], f"{where}.conversation_id")
    if value["before_input_seq"] is not None:
        _positive_int(value["before_input_seq"], f"{where}.before_input_seq")
    limit = _integer(value["limit"], f"{where}.limit")
    if not 1 <= limit <= 100:
        raise ConfigError(f"{where}.limit должен быть от 1 до 100")
    return cast(JsonObject, value)


def validate_sc_history_output(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(
        value,
        {"conversation_id", "inputs", "turns", "next_before_input_seq"},
        where,
    )
    _id(value["conversation_id"], f"{where}.conversation_id")
    for name in ("inputs", "turns"):
        if not isinstance(value[name], list):
            raise ConfigError(f"{where}.{name} должен быть массивом")
    for index, item in enumerate(value["inputs"]):
        validate_sc_input_view(item, f"{where}.inputs[{index}]")
    for index, item in enumerate(value["turns"]):
        validate_sc_turn_view(item, f"{where}.turns[{index}]")
    if value["next_before_input_seq"] is not None:
        _positive_int(value["next_before_input_seq"], f"{where}.next_before_input_seq")
    return cast(JsonObject, value)


def validate_sc_process_output(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"conversation_id", "turn_id", "state"}, where)
    _id(value["conversation_id"], f"{where}.conversation_id")
    _nonempty(value["turn_id"], f"{where}.turn_id")
    validate_turn_state(value["state"], f"{where}.state")
    return cast(JsonObject, value)


def validate_sc_collect_input(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"conversation_ref", "turn_id", "query", "max_chars"}, where)
    validate_conversation_ref(value["conversation_ref"], f"{where}.conversation_ref")
    _nonempty(value["turn_id"], f"{where}.turn_id")
    _nonempty(value["query"], f"{where}.query")
    _positive_int(value["max_chars"], f"{where}.max_chars")
    return cast(JsonObject, value)


validate_sc_collect_output = validate_collect_output
