from __future__ import annotations

import re
from typing import cast

from serafima_plugin_api import ConfigError
from serafima_plugin_api.context import JsonObject

from . import _exact_keys
from .tools import _nonempty

INTENT_SHA256_PATTERN = re.compile(r"[0-9a-f]{64}\Z")
RECEIPT_HANDOFFS = ("accepted", "rejected", "unknown")
RECEIPT_CHANNELS = ("not_observed", "accepted", "rejected", "unknown")
LOOKUP_RESULTS = ("found", "not_found", "unknown")


def validate_target(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"route", "destination"}, where)
    _nonempty(value["route"], f"{where}.route")
    _nonempty(value["destination"], f"{where}.destination")
    return cast(JsonObject, value)


def validate_intent_sha256(value: object, where: str) -> str:
    if not isinstance(value, str) or INTENT_SHA256_PATTERN.fullmatch(value) is None:
        raise ConfigError(f"{where} должен быть 64 символами [0-9a-f]")
    return value


def validate_delivery_receipt(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(
        value,
        {"message_id", "handoff", "channel", "intent_sha256", "receipt_ref"},
        where,
    )
    _nonempty(value["message_id"], f"{where}.message_id")
    if value["handoff"] not in RECEIPT_HANDOFFS:
        raise ConfigError(
            f"{where}.handoff должен быть одним из: {', '.join(RECEIPT_HANDOFFS)}"
        )
    if value["channel"] not in RECEIPT_CHANNELS:
        raise ConfigError(
            f"{where}.channel должен быть одним из: {', '.join(RECEIPT_CHANNELS)}"
        )
    validate_intent_sha256(value["intent_sha256"], f"{where}.intent_sha256")
    if value["receipt_ref"] is not None and not isinstance(value["receipt_ref"], str):
        raise ConfigError(f"{where}.receipt_ref должен быть строкой или null")
    return cast(JsonObject, value)


def validate_offer_input(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"message_id", "target", "text"}, where)
    _nonempty(value["message_id"], f"{where}.message_id")
    validate_target(value["target"], f"{where}.target")
    _nonempty(value["text"], f"{where}.text")
    return cast(JsonObject, value)


def validate_lookup_input(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"message_id"}, where)
    _nonempty(value["message_id"], f"{where}.message_id")
    return cast(JsonObject, value)


def validate_lookup_output(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"message_id", "receipt", "lookup"}, where)
    _nonempty(value["message_id"], f"{where}.message_id")
    if value["lookup"] not in LOOKUP_RESULTS:
        raise ConfigError(
            f"{where}.lookup должен быть одним из: {', '.join(LOOKUP_RESULTS)}"
        )
    receipt = value["receipt"]
    if receipt is None:
        if value["lookup"] == "found":
            raise ConfigError(f"{where}: lookup found требует receipt")
        return cast(JsonObject, value)
    validated = validate_delivery_receipt(receipt, f"{where}.receipt")
    if validated["message_id"] != value["message_id"]:
        raise ConfigError(f"{where}.receipt.message_id должен совпадать с message_id")
    return cast(JsonObject, value)
