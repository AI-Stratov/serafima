from __future__ import annotations

from typing import cast

from serafima_plugin_api import ConfigError
from serafima_plugin_api.context import JsonObject

from . import _exact_keys, _integer
from .delivery import validate_delivery_receipt, validate_target
from .tools import _nonempty

TURN_STATES = ("queued", "running", "answered", "failed", "cancelled", "interrupted")
HANDOFFS = ("none", "pending", "offering", "accepted", "rejected", "unknown")


def _positive_int(value: object, where: str) -> int:
    number = _integer(value, where)
    if number <= 0:
        raise ConfigError(f"{where} должен быть больше 0")
    return number


def validate_turn_state(value: object, where: str) -> str:
    if value not in TURN_STATES:
        raise ConfigError(f"{where} должен быть одним из: {', '.join(TURN_STATES)}")
    return cast(str, value)


def validate_handoff(value: object, where: str) -> str:
    if value not in HANDOFFS:
        raise ConfigError(f"{where} должен быть одним из: {', '.join(HANDOFFS)}")
    return cast(str, value)


def _nullable_string(value: object, where: str) -> None:
    if value is not None and not isinstance(value, str):
        raise ConfigError(f"{where} должен быть строкой или null")


def _nullable_object(value: object, where: str) -> None:
    if value is not None and not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом или null")


def validate_submit_input(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"input_id", "text", "source_ref", "reply_to"}, where)
    _nonempty(value["input_id"], f"{where}.input_id")
    _nonempty(value["text"], f"{where}.text")
    _nonempty(value["source_ref"], f"{where}.source_ref")
    validate_target(value["reply_to"], f"{where}.reply_to")
    return cast(JsonObject, value)


def validate_submit_output(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"input_id", "turn_id", "state"}, where)
    _nonempty(value["input_id"], f"{where}.input_id")
    _nonempty(value["turn_id"], f"{where}.turn_id")
    validate_turn_state(value["state"], f"{where}.state")
    return cast(JsonObject, value)


def validate_turn_id_input(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"turn_id"}, where)
    _nonempty(value["turn_id"], f"{where}.turn_id")
    return cast(JsonObject, value)


def validate_turn_view(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(
        value,
        {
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
        },
        where,
    )
    _nonempty(value["turn_id"], f"{where}.turn_id")
    validate_turn_state(value["state"], f"{where}.state")
    _nonempty(value["input_id"], f"{where}.input_id")
    if not isinstance(value["cancel_requested"], bool):
        raise ConfigError(f"{where}.cancel_requested должен быть булевым")
    _nullable_string(value["reply_id"], f"{where}.reply_id")
    _nullable_string(value["text"], f"{where}.text")
    validate_handoff(value["handoff"], f"{where}.handoff")
    if value["receipt"] is not None:
        validate_delivery_receipt(value["receipt"], f"{where}.receipt")
    _nullable_object(value["error"], f"{where}.error")
    _nullable_object(value["delivery_error"], f"{where}.delivery_error")
    return cast(JsonObject, value)


def validate_input_view(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(
        value, {"seq", "input_id", "text", "source_ref", "reply_to", "turn_id"}, where
    )
    _positive_int(value["seq"], f"{where}.seq")
    _nonempty(value["input_id"], f"{where}.input_id")
    _nonempty(value["text"], f"{where}.text")
    _nonempty(value["source_ref"], f"{where}.source_ref")
    validate_target(value["reply_to"], f"{where}.reply_to")
    _nonempty(value["turn_id"], f"{where}.turn_id")
    return cast(JsonObject, value)


def validate_cancel_output(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"turn_id", "state", "cancel_requested"}, where)
    _nonempty(value["turn_id"], f"{where}.turn_id")
    validate_turn_state(value["state"], f"{where}.state")
    if not isinstance(value["cancel_requested"], bool):
        raise ConfigError(f"{where}.cancel_requested должен быть булевым")
    return cast(JsonObject, value)


def validate_history_input(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"before_input_seq", "limit"}, where)
    if value["before_input_seq"] is not None:
        _positive_int(value["before_input_seq"], f"{where}.before_input_seq")
    limit = _integer(value["limit"], f"{where}.limit")
    if not 1 <= limit <= 100:
        raise ConfigError(f"{where}.limit должен быть от 1 до 100")
    return cast(JsonObject, value)


def validate_history_output(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"inputs", "turns", "next_before_input_seq"}, where)
    for name in ("inputs", "turns"):
        if not isinstance(value[name], list):
            raise ConfigError(f"{where}.{name} должен быть массивом")
    for index, item in enumerate(value["inputs"]):
        validate_input_view(item, f"{where}.inputs[{index}]")
    for index, item in enumerate(value["turns"]):
        validate_turn_view(item, f"{where}.turns[{index}]")
    if value["next_before_input_seq"] is not None:
        _positive_int(value["next_before_input_seq"], f"{where}.next_before_input_seq")
    return cast(JsonObject, value)


def validate_process_output(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"turn_id", "state"}, where)
    _nonempty(value["turn_id"], f"{where}.turn_id")
    validate_turn_state(value["state"], f"{where}.state")
    return cast(JsonObject, value)


def validate_collect_input(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"query", "max_chars"}, where)
    _nonempty(value["query"], f"{where}.query")
    _positive_int(value["max_chars"], f"{where}.max_chars")
    return cast(JsonObject, value)


def validate_collect_output(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"blocks"}, where)
    blocks = value["blocks"]
    if not isinstance(blocks, list):
        raise ConfigError(f"{where}.blocks должен быть массивом")
    for index, item in enumerate(blocks):
        if not isinstance(item, dict):
            raise ConfigError(f"{where}.blocks[{index}] должен быть объектом")
        _exact_keys(item, {"source_ref", "text"}, f"{where}.blocks[{index}]")
        _nonempty(item["source_ref"], f"{where}.blocks[{index}].source_ref")
        _nonempty(item["text"], f"{where}.blocks[{index}].text")
    return cast(JsonObject, value)
