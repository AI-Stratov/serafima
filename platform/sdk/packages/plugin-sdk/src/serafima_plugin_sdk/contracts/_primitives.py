"""Shared primitive validators for SDK service contracts."""

from __future__ import annotations

from typing import cast

from serafima_plugin_api import ConfigError
from serafima_plugin_api.context import JsonObject

from . import _exact_keys
from .tools import _nonempty

GOAL_MAX_CHARS = 8000
TEXT_MAX_CHARS = 64000
ISSUER_MAX_CHARS = 64
EXCERPT_WHOLE_MAX_CHARS = 6000
EXCERPT_HEAD_CHARS = 4000
EXCERPT_TAIL_CHARS = 2000


def exact_object(value: object, keys: set[str], where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    if any(not isinstance(key, str) for key in value):
        raise ConfigError(f"{where}: ключи должны быть строками")
    _exact_keys(value, keys, where)
    return cast(JsonObject, value)


def strict_object(value: object, keys: set[str], where: str) -> JsonObject:
    if not isinstance(value, dict) or set(value) != keys:
        raise ConfigError(f"{where}: поля должны быть {', '.join(sorted(keys))}")
    return cast(JsonObject, value)


def empty_object_input(value: object, where: str) -> JsonObject:
    return strict_object(value, set(), where)


def bounded_nonblank_text(value: object, where: str, maximum: int = 200) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise ConfigError(f"{where}: требуется строка длиной 1..{maximum}")
    return value


def bounded_array(value: object, where: str, maximum: int = 10000) -> list[JsonObject]:
    if not isinstance(value, list) or len(value) > maximum:
        raise ConfigError(f"{where}: требуется массив не длиннее {maximum}")
    return cast(list[JsonObject], value)


def instance_id_text(value: object, where: str) -> str:
    name = _nonempty(value, where)
    if len(name) > ISSUER_MAX_CHARS:
        raise ConfigError(f"{where} должен быть не длиннее {ISSUER_MAX_CHARS} символов")
    return name


def goal_text(value: object, where: str) -> str:
    text = _nonempty(value, where)
    if not text.strip():
        raise ConfigError(f"{where} должен быть непустым после strip")
    if len(text) > GOAL_MAX_CHARS:
        raise ConfigError(f"{where} должен быть не длиннее {GOAL_MAX_CHARS} символов")
    return text


def result_text(value: object, where: str) -> str:
    if not isinstance(value, str) or not 1 <= len(value) <= TEXT_MAX_CHARS:
        raise ConfigError(f"{where} должен быть от 1 до {TEXT_MAX_CHARS} символов")
    return value
