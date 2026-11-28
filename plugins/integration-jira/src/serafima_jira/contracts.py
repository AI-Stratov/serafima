"""Config, issue-key extraction, and input validators for serafima.integration.jira."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import cast

from serafima_plugin_api import ConfigError, ServiceError
from serafima_plugin_sdk.connection_store import normalize_ca_file, normalize_http_url
from serafima_plugin_sdk.contracts.action_gate import (
    ActionGateOperation,
    ActionGatePolicy,
    parse_action_gate_policy,
    validate_operation,
)

_ENV_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,127}\Z")
_ISSUE_KEY_RE = re.compile(r"\b([A-Z][A-Z0-9]{1,15}-\d+)(?!-\d)\b")
_EXACT_ISSUE_RE = re.compile(r"[A-Z][A-Z0-9]{1,15}-\d+\Z")
_ID_RE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._:-]{0,127}\Z")
_PROJECT_KEY_RE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._/-]{0,127}\Z")
_IGNORED_ISSUE_PREFIXES = frozenset(
    {
        "AES",
        "ANSI",
        "ASCII",
        "CP",
        "CVE",
        "ECDSA",
        "HMAC",
        "HTTP",
        "HTTPS",
        "IEEE",
        "ISO",
        "JWT",
        "KOI8",
        "OIDC",
        "PEP",
        "RFC",
        "RSA",
        "SAML",
        "SHA",
        "SSL",
        "TLS",
        "UTF",
        "WIN",
    }
)

_CONFIG_KEYS = frozenset(
    {
        "base_url",
        "token_env",
        "connection_dir_env",
        "ca_file",
        "poll_jql",
        "poll_interval_seconds",
        "urgent_priorities",
        "urgent_labels",
        "done_statuses",
        "stale_days",
        "max_issues_per_poll",
        "max_comments_per_issue",
        "max_description_chars",
        "max_comment_chars",
        "connect_timeout_seconds",
        "request_timeout_seconds",
        "max_response_bytes",
        "action_gate",
    }
)


@dataclass(frozen=True)
class JiraConfig:
    base_url: str | None = None
    token_env: str | None = None
    connection_dir_env: str | None = None
    ca_file: str | None = None
    poll_jql: str = ""
    poll_interval_seconds: int = 0
    urgent_priorities: tuple[str, ...] = (
        "Blocker",
        "Highest",
        "Critical",
        "Блокер",
        "Критический",
        "Наивысший",
    )
    urgent_labels: tuple[str, ...] = ("blocker", "prod-incident", "блокер", "инцидент")
    done_statuses: tuple[str, ...] = (
        "Done",
        "Closed",
        "Resolved",
        "Cancelled",
        "Готово",
        "Закрыто",
        "Выполнено",
        "Отменено",
    )
    stale_days: int = 3
    max_issues_per_poll: int = 20
    max_comments_per_issue: int = 5
    max_description_chars: int = 2000
    max_comment_chars: int = 500
    connect_timeout_seconds: float = 5.0
    request_timeout_seconds: float = 15.0
    max_response_bytes: int = 524288
    action_gate: ActionGatePolicy = field(default_factory=ActionGatePolicy)


def _bad_request(message: str) -> ServiceError:
    return ServiceError("bad_request", message, {})


def _base_url(raw: object) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise ConfigError("config.base_url должен быть непустой строкой")
    normalized = normalize_http_url(
        raw.strip(),
        label="config.base_url для удалённого сервера Jira",
        allow_empty=False,
        on_error=ConfigError,
    )
    assert normalized is not None
    return normalized


def _env_name(raw: object) -> str:
    if not isinstance(raw, str) or _ENV_RE.fullmatch(raw) is None:
        raise ConfigError("config.token_env должен быть именем переменной окружения")
    return raw


def _optional_str(raw: object, name: str) -> str | None:
    if raw is None:
        return None
    if not isinstance(raw, str) or not raw.strip():
        raise ConfigError(f"config.{name} должен быть непустой строкой или null")
    return raw.strip()


def _str_tuple(raw: object, default: tuple[str, ...], name: str) -> tuple[str, ...]:
    if raw is None:
        return default
    if not isinstance(raw, list) or any(
        not isinstance(item, str) or not item.strip() for item in raw
    ):
        raise ConfigError(f"config.{name} должен быть списком непустых строк")
    return tuple(item.strip() for item in raw)


def _int_range(raw: object, name: str, lo: int, hi: int) -> int:
    if isinstance(raw, bool) or not isinstance(raw, int) or not lo <= raw <= hi:
        raise ConfigError(f"config.{name} должен быть целым числом {lo}..{hi}")
    return raw


def _pos_float(raw: object, name: str) -> float:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)) or float(raw) <= 0:
        raise ConfigError(f"config.{name} должен быть положительным числом")
    return float(raw)


def parse_config(raw: object) -> JiraConfig:
    if not isinstance(raw, dict):
        raise ConfigError("config должен быть объектом")
    unknown = set(map(str, raw)) - _CONFIG_KEYS
    if unknown:
        raise ConfigError(f"неизвестные поля config: {', '.join(sorted(unknown))}")

    conn_env_raw = raw.get("connection_dir_env")
    connection_dir_env: str | None = None
    if conn_env_raw is not None:
        connection_dir_env = _env_name(conn_env_raw)
    elif "base_url" not in raw or "token_env" not in raw:
        raise ConfigError(
            "config требует connection_dir_env или пару base_url и token_env"
        )

    base_url: str | None = None
    if raw.get("base_url") is not None:
        base_url = _base_url(raw["base_url"])

    token_env: str | None = None
    if raw.get("token_env") is not None:
        token_env = _env_name(raw["token_env"])

    defaults = JiraConfig()
    poll_interval_raw = raw.get("poll_interval_seconds", defaults.poll_interval_seconds)
    if isinstance(poll_interval_raw, bool) or not isinstance(poll_interval_raw, int):
        raise ConfigError("config.poll_interval_seconds должен быть целым числом")
    if poll_interval_raw != 0 and not 60 <= poll_interval_raw <= 3600:
        raise ConfigError(
            "config.poll_interval_seconds должен быть 0 или в диапазоне 60..3600"
        )

    poll_jql = raw.get("poll_jql", defaults.poll_jql)
    if not isinstance(poll_jql, str) or len(poll_jql) > 2000:
        raise ConfigError("config.poll_jql должен быть строкой до 2000 символов")

    return JiraConfig(
        base_url=base_url,
        token_env=token_env,
        connection_dir_env=connection_dir_env,
        ca_file=normalize_ca_file(
            _optional_str(raw.get("ca_file"), "ca_file"), on_error=ConfigError
        ),
        poll_jql=poll_jql.strip(),
        poll_interval_seconds=poll_interval_raw,
        urgent_priorities=_str_tuple(
            raw.get("urgent_priorities"),
            defaults.urgent_priorities,
            "urgent_priorities",
        ),
        urgent_labels=_str_tuple(
            raw.get("urgent_labels"), defaults.urgent_labels, "urgent_labels"
        ),
        done_statuses=_str_tuple(
            raw.get("done_statuses"), defaults.done_statuses, "done_statuses"
        ),
        stale_days=_int_range(
            raw.get("stale_days", defaults.stale_days), "stale_days", 1, 90
        ),
        max_issues_per_poll=_int_range(
            raw.get("max_issues_per_poll", defaults.max_issues_per_poll),
            "max_issues_per_poll",
            1,
            50,
        ),
        max_comments_per_issue=_int_range(
            raw.get("max_comments_per_issue", defaults.max_comments_per_issue),
            "max_comments_per_issue",
            0,
            20,
        ),
        max_description_chars=_int_range(
            raw.get("max_description_chars", defaults.max_description_chars),
            "max_description_chars",
            100,
            16000,
        ),
        max_comment_chars=_int_range(
            raw.get("max_comment_chars", defaults.max_comment_chars),
            "max_comment_chars",
            50,
            4000,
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
        action_gate=parse_action_gate_policy(
            raw.get("action_gate"), "config.action_gate"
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


def extract_issue_keys(text: str, *, limit: int = 2) -> tuple[str, ...]:
    if not text or limit <= 0:
        return ()
    seen: set[str] = set()
    ordered: list[str] = []
    for match in _ISSUE_KEY_RE.finditer(text):
        key = match.group(1)
        prefix = key.split("-", 1)[0]
        if prefix in _IGNORED_ISSUE_PREFIXES:
            continue
        if key not in seen:
            seen.add(key)
            ordered.append(key)
            if len(ordered) >= limit:
                break
    return tuple(ordered)


def validate_issue_get_input(payload: object) -> str:
    if not isinstance(payload, dict) or set(payload) != {"issue_key"}:
        raise _bad_request("Ожидается единственное поле issue_key")
    raw = payload["issue_key"]
    if not isinstance(raw, str):
        raise _bad_request("issue_key должен быть строкой")
    cleaned = raw.strip().upper()
    if _EXACT_ISSUE_RE.fullmatch(cleaned) is None:
        raise _bad_request("issue_key должен иметь вид PROJECT-123")
    return cleaned


def validate_search_input(payload: object) -> tuple[str, int]:
    if not isinstance(payload, dict):
        raise _bad_request("input должен быть объектом")
    unknown = set(payload) - {"jql", "limit"}
    if unknown:
        raise _bad_request(f"неизвестные поля input: {', '.join(sorted(unknown))}")
    jql = payload.get("jql")
    if not isinstance(jql, str) or not jql.strip() or len(jql) > 2000:
        raise _bad_request("jql должен быть непустой строкой до 2000 символов")
    limit = payload.get("limit", 10)
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 20:
        raise _bad_request("limit должен быть целым числом 1..20")
    return jql.strip(), limit


def validate_issue_context_input(payload: object) -> tuple[str, int]:
    if not isinstance(payload, dict):
        raise _bad_request("input должен быть объектом")
    unknown = set(payload) - {"text", "max_chars"}
    if unknown:
        raise _bad_request(f"неизвестные поля input: {', '.join(sorted(unknown))}")
    text = payload.get("text")
    if not isinstance(text, str) or len(text) > 16000:
        raise _bad_request("text должен быть строкой до 16000 символов")
    max_chars = payload.get("max_chars", 4000)
    if (
        isinstance(max_chars, bool)
        or not isinstance(max_chars, int)
        or not 200 <= max_chars <= 16000
    ):
        raise _bad_request("max_chars должен быть целым числом 200..16000")
    return text, max_chars


def validate_poll_input(payload: object) -> str | None:
    if not isinstance(payload, dict):
        raise _bad_request("input должен быть объектом")
    unknown = set(payload) - {"request_id"}
    if unknown:
        raise _bad_request(f"неизвестные поля input: {', '.join(sorted(unknown))}")
    raw = payload.get("request_id")
    if raw is None:
        return None
    if not isinstance(raw, str) or _ID_RE.fullmatch(raw) is None:
        raise _bad_request("request_id должен быть непустым идентификатором")
    return cast(str, raw)


def validate_status_input(payload: object) -> None:
    if not isinstance(payload, dict) or payload:
        raise _bad_request("status принимает пустой объект")


def validate_request_lookup_input(payload: object) -> str:
    if not isinstance(payload, dict) or set(payload) != {"request_id"}:
        raise _bad_request("Ожидается единственное поле request_id")
    raw = payload["request_id"]
    if not isinstance(raw, str) or _ID_RE.fullmatch(raw) is None:
        raise _bad_request("request_id должен быть непустым идентификатором")
    return raw


@dataclass(frozen=True)
class CommentActionInput:
    request_id: str
    issue_key: str
    project_key: str
    operation: ActionGateOperation
    body: str | None
    preview_token: object
    content_hash: object
    rewrite_instruction: object


def validate_comment_action_input(payload: object) -> CommentActionInput:
    if not isinstance(payload, dict):
        raise _bad_request("input должен быть объектом")
    allowed = {
        "request_id",
        "issue_key",
        "body",
        "operation",
        "preview_token",
        "content_hash",
        "rewrite_instruction",
        "project_key",
        "confirmed",
    }
    unknown = set(payload) - allowed
    if unknown:
        raise _bad_request(f"неизвестные поля input: {', '.join(sorted(unknown))}")
    request_id = payload.get("request_id")
    if not isinstance(request_id, str) or _ID_RE.fullmatch(request_id) is None:
        raise _bad_request("request_id обязателен для записи комментария")
    raw_key = payload.get("issue_key")
    if not isinstance(raw_key, str):
        raise _bad_request("issue_key должен быть строкой")
    issue_key = raw_key.strip().upper()
    if _EXACT_ISSUE_RE.fullmatch(issue_key) is None:
        raise _bad_request("issue_key должен иметь вид PROJECT-123")
    try:
        operation = validate_operation(payload.get("operation"))
    except ConfigError as exc:
        raise _bad_request(str(exc)) from exc
    raw_project = payload.get("project_key")
    if raw_project is not None:
        if (
            not isinstance(raw_project, str)
            or _PROJECT_KEY_RE.fullmatch(raw_project.strip()) is None
        ):
            raise _bad_request("Некорректный project_key")
        project_key = raw_project.strip().lower()
    else:
        project_key = issue_key.split("-", 1)[0].lower()

    raw_body = payload.get("body")
    body: str | None = None
    if raw_body is not None:
        if (
            not isinstance(raw_body, str)
            or not raw_body.strip()
            or len(raw_body.strip()) > 2000
        ):
            raise _bad_request("body должен быть непустой строкой до 2000 символов")
        body = raw_body.strip()

    return CommentActionInput(
        request_id=request_id,
        issue_key=issue_key,
        project_key=project_key,
        operation=operation,
        body=body,
        preview_token=payload.get("preview_token"),
        content_hash=payload.get("content_hash"),
        rewrite_instruction=payload.get("rewrite_instruction"),
    )
