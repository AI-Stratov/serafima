"""Config and input validators for serafima.integration.confluence."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import cast

from serafima_plugin_api import ConfigError, ServiceError
from serafima_plugin_sdk.connection_store import normalize_ca_file, normalize_http_url

_ENV_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,127}\Z")
_PAGE_ID_RE = re.compile(r"[1-9][0-9]{0,19}\Z")
_SPACE_RE = re.compile(r"[A-Za-z0-9_-]{1,32}\Z")
_ID_RE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._:-]{0,127}\Z")

_CONFIG_KEYS = frozenset(
    {
        "base_url",
        "token_env",
        "connection_dir_env",
        "ca_file",
        "default_space",
        "max_page_chars",
        "max_search_results",
        "connect_timeout_seconds",
        "request_timeout_seconds",
        "max_response_bytes",
    }
)


@dataclass(frozen=True)
class ConfluenceConfig:
    base_url: str | None = None
    token_env: str | None = None
    connection_dir_env: str | None = None
    ca_file: str | None = None
    default_space: str | None = None
    max_page_chars: int = 4000
    max_search_results: int = 10
    connect_timeout_seconds: float = 5.0
    request_timeout_seconds: float = 15.0
    max_response_bytes: int = 524288


def _bad_request(message: str) -> ServiceError:
    return ServiceError("bad_request", message, {})


def _base_url(raw: object) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise ConfigError("config.base_url должен быть непустой строкой")
    normalized = normalize_http_url(
        raw.strip(),
        label="config.base_url для удалённого сервера Confluence",
        allow_empty=False,
        on_error=ConfigError,
    )
    assert normalized is not None
    return normalized


def _env_name(raw: object, field: str) -> str:
    if not isinstance(raw, str) or _ENV_RE.fullmatch(raw) is None:
        raise ConfigError(f"config.{field} должен быть именем переменной окружения")
    return raw


def _optional_str(raw: object, name: str) -> str | None:
    if raw is None:
        return None
    if not isinstance(raw, str) or not raw.strip():
        raise ConfigError(f"config.{name} должен быть непустой строкой или null")
    return raw.strip()


def _int_range(raw: object, name: str, lo: int, hi: int) -> int:
    if isinstance(raw, bool) or not isinstance(raw, int) or not lo <= raw <= hi:
        raise ConfigError(f"config.{name} должен быть целым числом {lo}..{hi}")
    return raw


def _pos_float(raw: object, name: str) -> float:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)) or float(raw) <= 0:
        raise ConfigError(f"config.{name} должен быть положительным числом")
    return float(raw)


def parse_config(raw: object) -> ConfluenceConfig:
    if not isinstance(raw, dict):
        raise ConfigError("config должен быть объектом")
    unknown = set(map(str, raw)) - _CONFIG_KEYS
    if unknown:
        raise ConfigError(f"неизвестные поля config: {', '.join(sorted(unknown))}")

    conn_env_raw = raw.get("connection_dir_env")
    connection_dir_env: str | None = None
    if conn_env_raw is not None:
        connection_dir_env = _env_name(conn_env_raw, "connection_dir_env")
    elif "base_url" not in raw or "token_env" not in raw:
        raise ConfigError(
            "config требует connection_dir_env или пару base_url и token_env"
        )

    base_url = _base_url(raw["base_url"]) if raw.get("base_url") is not None else None
    token_env = (
        _env_name(raw["token_env"], "token_env")
        if raw.get("token_env") is not None
        else None
    )
    default_space = _optional_str(raw.get("default_space"), "default_space")
    if default_space is not None and _SPACE_RE.fullmatch(default_space) is None:
        raise ConfigError("config.default_space содержит недопустимые символы")

    defaults = ConfluenceConfig()
    return ConfluenceConfig(
        base_url=base_url,
        token_env=token_env,
        connection_dir_env=connection_dir_env,
        ca_file=normalize_ca_file(
            _optional_str(raw.get("ca_file"), "ca_file"), on_error=ConfigError
        ),
        default_space=default_space,
        max_page_chars=_int_range(
            raw.get("max_page_chars", defaults.max_page_chars),
            "max_page_chars",
            200,
            16000,
        ),
        max_search_results=_int_range(
            raw.get("max_search_results", defaults.max_search_results),
            "max_search_results",
            1,
            25,
        ),
        connect_timeout_seconds=_pos_float(
            raw.get("connect_timeout_seconds", defaults.connect_timeout_seconds),
            "connect_timeout_seconds",
        ),
        request_timeout_seconds=_pos_float(
            raw.get("request_timeout_seconds", defaults.request_timeout_seconds),
            "request_timeout_seconds",
        ),
        max_response_bytes=_int_range(
            raw.get("max_response_bytes", defaults.max_response_bytes),
            "max_response_bytes",
            4096,
            10_485_760,
        ),
    )


def load_token(env_name: str, *, allow_missing: bool = False) -> str | None:
    value = os.environ.get(env_name)
    if value is None:
        if allow_missing:
            return None
        raise ConfigError(f"переменная окружения {env_name} не задана")
    if not value or value.strip() != value or "\n" in value or "\r" in value:
        raise ConfigError(
            f"переменная {env_name} пустая или содержит недопустимые пробелы/переносы"
        )
    return value


def validate_page_get_input(payload: object) -> str:
    if not isinstance(payload, dict) or set(payload) != {"page_id"}:
        raise _bad_request("Ожидается единственное поле page_id")
    raw = payload["page_id"]
    if not isinstance(raw, str):
        raise _bad_request("page_id должен быть строкой")
    cleaned = raw.strip()
    if _PAGE_ID_RE.fullmatch(cleaned) is None:
        raise _bad_request("page_id должен быть числовым идентификатором страницы")
    return cleaned


def validate_search_input(payload: object) -> tuple[str, str | None, int]:
    if not isinstance(payload, dict):
        raise _bad_request("input должен быть объектом")
    unknown = set(payload) - {"query", "space", "limit"}
    if unknown:
        raise _bad_request(f"неизвестные поля input: {', '.join(sorted(unknown))}")
    query = payload.get("query")
    if not isinstance(query, str) or not query.strip() or len(query) > 500:
        raise _bad_request("query должен быть непустой строкой до 500 символов")
    raw_space = payload.get("space")
    space: str | None = None
    if raw_space is not None:
        if not isinstance(raw_space, str):
            raise _bad_request("space должен быть строкой")
        cleaned = raw_space.strip()
        if cleaned:
            if _SPACE_RE.fullmatch(cleaned) is None:
                raise _bad_request("space содержит недопустимые символы")
            space = cleaned
    limit = payload.get("limit", 5)
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 20:
        raise _bad_request("limit должен быть целым числом 1..20")
    return query.strip(), space, limit


def validate_status_input(payload: object) -> None:
    if not isinstance(payload, dict) or payload:
        raise _bad_request("status принимает пустой объект")


def validate_request_lookup_input(payload: object) -> str:
    if not isinstance(payload, dict) or set(payload) != {"request_id"}:
        raise _bad_request("Ожидается единственное поле request_id")
    raw = payload["request_id"]
    if not isinstance(raw, str) or _ID_RE.fullmatch(raw) is None:
        raise _bad_request("request_id должен быть непустым идентификатором")
    return cast(str, raw)
