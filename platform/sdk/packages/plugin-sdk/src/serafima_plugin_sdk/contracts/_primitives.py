"""Shared primitive validators for SDK service contracts."""

from __future__ import annotations

import json
import os
import re
from collections.abc import Mapping
from typing import cast

from serafima_plugin_api import ConfigError, ServiceError
from serafima_plugin_api.context import JsonObject

from . import _exact_keys
from .tools import _nonempty

GOAL_MAX_CHARS = 8000
TEXT_MAX_CHARS = 64000
ISSUER_MAX_CHARS = 64
EXCERPT_WHOLE_MAX_CHARS = 6000
EXCERPT_HEAD_CHARS = 4000
EXCERPT_TAIL_CHARS = 2000
REQUEST_ID_RE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._:-]{0,127}\Z")


def exact_object(value: object, keys: set[str], where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    if any(not isinstance(key, str) for key in value):
        raise ConfigError(f"{where}: ключи должны быть строками")
    _exact_keys(value, keys, where)
    return cast(JsonObject, value)


def strict_object(value: object, keys: set[str], where: str) -> JsonObject:
    return exact_object(value, keys, where)


def empty_object_input(value: object, where: str) -> JsonObject:
    return strict_object(value, set(), where)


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


def validate_request_id(value: object, where: str = "request_id") -> str:
    if not isinstance(value, str) or REQUEST_ID_RE.fullmatch(value) is None:
        raise ServiceError("bad_request", f"{where} обязателен", {})
    return value


def validate_empty_input(payload: object) -> None:
    if not isinstance(payload, dict) or payload:
        raise ServiceError("bad_request", "Ожидается пустой объект input", {})


def validate_request_lookup_input(payload: object) -> str:
    if not isinstance(payload, dict) or set(payload) != {"request_id"}:
        raise ServiceError("bad_request", "Ожидается единственное поле request_id", {})
    return validate_request_id(payload.get("request_id"))


def validate_optional_request_id(payload: object) -> str | None:
    if not isinstance(payload, dict):
        raise ServiceError("bad_request", "input должен быть объектом", {})
    unknown = set(payload) - {"request_id"}
    if unknown:
        raise ServiceError(
            "bad_request", f"неизвестные поля input: {', '.join(sorted(unknown))}", {}
        )
    raw = payload.get("request_id")
    if raw is None:
        return None
    return validate_request_id(raw)


def load_env_secret(
    env_name: str | None,
    environ: Mapping[str, str] | None = None,
    *,
    allow_missing: bool = False,
) -> str | None:
    if env_name is None:
        return None
    value = (os.environ if environ is None else environ).get(env_name)
    if value is None:
        if allow_missing:
            return None
        raise ConfigError(f"переменная окружения {env_name} не задана")
    if not value or value.strip() != value or "\n" in value or "\r" in value:
        raise ConfigError(
            f"переменная {env_name} пустая или содержит недопустимые пробелы/переносы"
        )
    return value


def _reject_json_constant(value: str) -> object:
    raise ValueError(f"недопустимая JSON-константа: {value}")


def _strict_object_pairs_hook(pairs: list[tuple[str, object]]) -> dict[str, object]:
    out: dict[str, object] = {}
    for key, val in pairs:
        if key in out:
            raise ValueError(f"повторяющийся JSON-ключ: {key}")
        out[key] = val
    return out


def strict_json(text: str) -> object:
    return json.loads(
        text,
        parse_constant=_reject_json_constant,
        object_pairs_hook=_strict_object_pairs_hook,
    )


def truncate_ellipsis(
    text: str,
    limit: int,
    *,
    collapse_whitespace: bool = True,
) -> str:
    cleaned = " ".join(text.split()) if collapse_whitespace else text.strip()
    if len(cleaned) <= limit:
        return cleaned
    if limit <= 0:
        return ""
    if limit <= 3:
        return cleaned[:limit]
    return f"{cleaned[: limit - 3].rstrip()}..."
