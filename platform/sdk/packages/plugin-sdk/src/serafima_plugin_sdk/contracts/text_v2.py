from __future__ import annotations

import math

from serafima_plugin_api import ConfigError
from serafima_plugin_api.context import JsonObject

from ._primitives import exact_object as _object
from .text import _validate_text_entry, validate_text_trigger

TEXT_V2_PROTOCOL = "serafima.text.v2"
TEXT_V2_EVENT_ID_MAX_BYTES = 1024
TEXT_V2_SOURCE_REF_MAX_BYTES = 4096
TEXT_V2_EVENT_KIND_MAX_BYTES = 256
TEXT_V2_PAYLOAD_MAX_STRING_BYTES = 65536
TEXT_V2_PAYLOAD_MAX_NODES = 4096
TEXT_V2_PAYLOAD_MAX_DEPTH = 16
TEXT_V2_JSON_SAFE_INTEGER = 2**53 - 1


def _bounded_string(value: object, where: str, maximum: int) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{where} должен быть непустой строкой")
    try:
        if len(value.encode("utf-8")) > maximum:
            raise ConfigError(f"{where} длиннее {maximum} UTF-8 байт")
    except UnicodeError as exc:
        raise ConfigError(f"{where} должен быть корректной UTF-8 строкой") from exc


def _payload_json(value: object, where: str, budget: list[int], depth: int = 0) -> None:
    if depth > TEXT_V2_PAYLOAD_MAX_DEPTH:
        raise ConfigError(f"{where} глубже {TEXT_V2_PAYLOAD_MAX_DEPTH}")
    budget[0] += 1
    if budget[0] > TEXT_V2_PAYLOAD_MAX_NODES:
        raise ConfigError(
            f"{where} содержит больше {TEXT_V2_PAYLOAD_MAX_NODES} JSON значений"
        )
    if isinstance(value, str):
        budget[1] += len(value.encode("utf-8"))
    elif value is None or isinstance(value, bool):
        return
    elif isinstance(value, int):
        if abs(value) > TEXT_V2_JSON_SAFE_INTEGER:
            raise ConfigError(f"{where} вне диапазона JSON safe integer")
    elif isinstance(value, float):
        if not math.isfinite(value):
            raise ConfigError(f"{where} должен быть конечным JSON числом")
        if value.is_integer() and abs(value) > TEXT_V2_JSON_SAFE_INTEGER:
            raise ConfigError(f"{where} вне диапазона JSON safe integer")
    elif isinstance(value, list):
        for item in value:
            _payload_json(item, where, budget, depth + 1)
    elif isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise ConfigError(f"{where}: JSON ключи должны быть строками")
            budget[1] += len(key.encode("utf-8"))
            _payload_json(item, where, budget, depth + 1)
    else:
        raise ConfigError(f"{where} не JSON")
    if budget[1] > TEXT_V2_PAYLOAD_MAX_STRING_BYTES:
        raise ConfigError(
            f"{where} содержит больше {TEXT_V2_PAYLOAD_MAX_STRING_BYTES} UTF-8 байт строк и ключей"
        )


def validate_text_trigger_v2(value: object, where: str) -> JsonObject:
    if isinstance(value, dict) and value.get("kind") == "user_input":
        return validate_text_trigger(value, where)
    trigger = _object(
        value, {"kind", "event_id", "source_ref", "event_kind", "payload"}, where
    )
    if trigger["kind"] != "programmatic":
        raise ConfigError(f"{where}.kind должен быть user_input или programmatic")
    for name, maximum in (
        ("event_id", TEXT_V2_EVENT_ID_MAX_BYTES),
        ("source_ref", TEXT_V2_SOURCE_REF_MAX_BYTES),
        ("event_kind", TEXT_V2_EVENT_KIND_MAX_BYTES),
    ):
        _bounded_string(trigger[name], f"{where}.{name}", maximum)
    payload = trigger["payload"]
    if not isinstance(payload, dict):
        raise ConfigError(f"{where}.payload должен быть JSON объектом")
    try:
        _payload_json(payload, f"{where}.payload", [0, 0])
    except UnicodeError as exc:
        raise ConfigError(f"{where}.payload должен быть корректным JSON") from exc
    return trigger


def validate_text_entry_v2(value: object, where: str) -> JsonObject:
    return _validate_text_entry(value, where, validate_text_trigger_v2)
