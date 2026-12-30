from __future__ import annotations

from typing import cast

from serafima_plugin_api import ConfigError
from serafima_plugin_api.context import JsonObject

from . import _exact_keys, _integer
from .delivery import validate_delivery_receipt, validate_target
from .tools import _nonempty

TURN_STATES = ("queued", "running", "answered", "failed", "cancelled", "interrupted")
HANDOFFS = ("none", "pending", "offering", "accepted", "rejected", "unknown")

_ = (validate_delivery_receipt, validate_target)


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
