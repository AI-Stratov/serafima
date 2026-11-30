"""Config and input validators for serafima.integration.sentry."""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import cast

from serafima_plugin_api import ConfigError, JsonObject, ServiceError
from serafima_plugin_sdk.connection_store import normalize_ca_file, normalize_http_url
from serafima_plugin_sdk.contracts.action_gate import (
    ActionGateOperation,
    ActionGatePolicy,
    parse_action_gate_policy,
    validate_operation,
)

_ENV_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,127}\Z")
_SLUG_RE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}\Z")
_ISSUE_ID_RE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}\Z")
_ID_RE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._:-]{0,127}\Z")
_PROJECT_KEY_RE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._/-]{0,127}\Z")

VALID_ISSUE_STATUSES = frozenset(
    {"resolved", "unresolved", "ignored", "resolvedInNextRelease"}
)
MAX_PROJECTS = 50
MAX_QUERY_CHARS = 500
MAX_BODY_CHARS = 2000

_CONFIG_KEYS = frozenset(
    {
        "base_url",
        "token_env",
        "connection_dir_env",
        "ca_file",
        "organization",
        "projects",
        "poll_query",
        "poll_interval_seconds",
        "write_enabled",
        "urgent_user_threshold",
        "urgent_event_threshold",
        "normal_user_threshold",
        "normal_event_threshold",
        "max_issues_per_poll",
        "max_event_frames",
        "max_event_breadcrumbs",
        "max_text_chars",
        "connect_timeout_seconds",
        "request_timeout_seconds",
        "max_response_bytes",
        "action_gate",
    }
)


@dataclass(frozen=True)
class SentryConfig:
    base_url: str | None = None
    token_env: str | None = None
    connection_dir_env: str | None = None
    ca_file: str | None = None
    organization: str = ""
    projects: tuple[str, ...] = ()
    poll_query: str = "is:unresolved"
    poll_interval_seconds: int = 0
    write_enabled: bool = False
    urgent_user_threshold: int = 10
    urgent_event_threshold: int = 50
    normal_user_threshold: int = 3
    normal_event_threshold: int = 10
    max_issues_per_poll: int = 25
    max_event_frames: int = 15
    max_event_breadcrumbs: int = 10
    max_text_chars: int = 2000
    connect_timeout_seconds: float = 5.0
    request_timeout_seconds: float = 15.0
    max_response_bytes: int = 524288
    action_gate: ActionGatePolicy = field(default_factory=ActionGatePolicy)


def _bad_request(message: str) -> ServiceError:
    return ServiceError("bad_request", message, {})


def normalize_slug(
    raw: object,
    *,
    label: str,
    allow_empty: bool = False,
    on_error: Callable[[str], Exception],
) -> str:
    if raw is None:
        if allow_empty:
            return ""
        raise on_error(f"{label} должен быть непустой строкой")
    if not isinstance(raw, str):
        raise on_error(f"{label} должен быть строкой")
    cleaned = raw.strip()
    if not cleaned:
        if allow_empty:
            return ""
        raise on_error(f"{label} должен быть непустой строкой")
    if _SLUG_RE.fullmatch(cleaned) is None:
        raise on_error(f"{label} содержит недопустимые символы")
    return cleaned


def normalize_projects(
    raw: object,
    *,
    label: str = "projects",
    on_error: Callable[[str], Exception],
) -> tuple[str, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list) or len(raw) > MAX_PROJECTS:
        raise on_error(f"{label} должен быть списком до {MAX_PROJECTS} проектов")
    seen: set[str] = set()
    ordered: list[str] = []
    for idx, item in enumerate(raw):
        slug = normalize_slug(
            item, label=f"{label}[{idx}]", allow_empty=False, on_error=on_error
        )
        key = slug.lower()
        if key not in seen:
            seen.add(key)
            ordered.append(slug)
    return tuple(ordered)


def _base_url(raw: object) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise ConfigError("config.base_url должен быть непустой строкой")
    normalized = normalize_http_url(
        raw.strip(),
        label="config.base_url для сервера Sentry",
        allow_empty=False,
        on_error=ConfigError,
    )
    assert normalized is not None
    return normalized


def _env_name(raw: object, field_name: str) -> str:
    if not isinstance(raw, str) or _ENV_RE.fullmatch(raw) is None:
        raise ConfigError(
            f"config.{field_name} должен быть именем переменной окружения"
        )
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


def parse_config(raw: object) -> SentryConfig:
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

    base_url: str | None = None
    if raw.get("base_url") is not None:
        base_url = _base_url(raw["base_url"])

    token_env: str | None = None
    if raw.get("token_env") is not None:
        token_env = _env_name(raw["token_env"], "token_env")

    defaults = SentryConfig()
    poll_interval_raw = raw.get("poll_interval_seconds", defaults.poll_interval_seconds)
    if isinstance(poll_interval_raw, bool) or not isinstance(poll_interval_raw, int):
        raise ConfigError("config.poll_interval_seconds должен быть целым числом")
    if poll_interval_raw != 0 and not 60 <= poll_interval_raw <= 3600:
        raise ConfigError(
            "config.poll_interval_seconds должен быть 0 или в диапазоне 60..3600"
        )

    write_enabled_raw = raw.get("write_enabled", defaults.write_enabled)
    if not isinstance(write_enabled_raw, bool):
        raise ConfigError("config.write_enabled должен быть булевым")

    organization = normalize_slug(
        raw.get("organization", defaults.organization),
        label="config.organization",
        allow_empty=True,
        on_error=ConfigError,
    )
    projects = normalize_projects(
        raw.get("projects"),
        label="config.projects",
        on_error=ConfigError,
    )

    poll_query = raw.get("poll_query", defaults.poll_query)
    if not isinstance(poll_query, str) or len(poll_query) > MAX_QUERY_CHARS:
        raise ConfigError(
            f"config.poll_query должен быть строкой до {MAX_QUERY_CHARS} символов"
        )

    return SentryConfig(
        base_url=base_url,
        token_env=token_env,
        connection_dir_env=connection_dir_env,
        ca_file=normalize_ca_file(
            _optional_str(raw.get("ca_file"), "ca_file"), on_error=ConfigError
        ),
        organization=organization,
        projects=projects,
        poll_query=poll_query.strip() or defaults.poll_query,
        poll_interval_seconds=poll_interval_raw,
        write_enabled=write_enabled_raw,
        urgent_user_threshold=_int_range(
            raw.get("urgent_user_threshold", defaults.urgent_user_threshold),
            "urgent_user_threshold",
            1,
            100000,
        ),
        urgent_event_threshold=_int_range(
            raw.get("urgent_event_threshold", defaults.urgent_event_threshold),
            "urgent_event_threshold",
            1,
            1000000,
        ),
        normal_user_threshold=_int_range(
            raw.get("normal_user_threshold", defaults.normal_user_threshold),
            "normal_user_threshold",
            1,
            100000,
        ),
        normal_event_threshold=_int_range(
            raw.get("normal_event_threshold", defaults.normal_event_threshold),
            "normal_event_threshold",
            1,
            1000000,
        ),
        max_issues_per_poll=_int_range(
            raw.get("max_issues_per_poll", defaults.max_issues_per_poll),
            "max_issues_per_poll",
            1,
            50,
        ),
        max_event_frames=_int_range(
            raw.get("max_event_frames", defaults.max_event_frames),
            "max_event_frames",
            1,
            50,
        ),
        max_event_breadcrumbs=_int_range(
            raw.get("max_event_breadcrumbs", defaults.max_event_breadcrumbs),
            "max_event_breadcrumbs",
            0,
            50,
        ),
        max_text_chars=_int_range(
            raw.get("max_text_chars", defaults.max_text_chars),
            "max_text_chars",
            100,
            16000,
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


def validate_issue_id_input(payload: object) -> str:
    if not isinstance(payload, dict) or set(payload) != {"issue_id"}:
        raise _bad_request("Ожидается единственное поле issue_id")
    raw = payload["issue_id"]
    if not isinstance(raw, str):
        raise _bad_request("issue_id должен быть строкой")
    cleaned = raw.strip()
    if _ISSUE_ID_RE.fullmatch(cleaned) is None:
        raise _bad_request("Некорректный формат issue_id")
    return cleaned


def validate_issues_list_input(
    payload: object,
) -> tuple[str | None, str | None, str | None, int]:
    if not isinstance(payload, dict):
        raise _bad_request("input должен быть объектом")
    unknown = set(payload) - {"organization", "project", "query", "limit"}
    if unknown:
        raise _bad_request(f"неизвестные поля input: {', '.join(sorted(unknown))}")
    raw_org = payload.get("organization")
    organization = (
        normalize_slug(
            raw_org, label="organization", allow_empty=False, on_error=_bad_request
        )
        if raw_org is not None
        else None
    )
    raw_proj = payload.get("project")
    project = (
        normalize_slug(
            raw_proj, label="project", allow_empty=False, on_error=_bad_request
        )
        if raw_proj is not None
        else None
    )
    raw_query = payload.get("query")
    query: str | None = None
    if raw_query is not None:
        if not isinstance(raw_query, str) or len(raw_query) > MAX_QUERY_CHARS:
            raise _bad_request(
                f"query должен быть строкой до {MAX_QUERY_CHARS} символов"
            )
        query = raw_query.strip() or None
    limit = payload.get("limit", 20)
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 50:
        raise _bad_request("limit должен быть целым числом 1..50")
    return organization, project, query, limit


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
class IssueUpdateInput:
    request_id: str
    issue_id: str
    project_key: str
    operation: ActionGateOperation
    sentry_payload: JsonObject | None
    body: str | None
    preview_token: object
    content_hash: object
    rewrite_instruction: object


def _build_default_update_body(issue_id: str, sentry_payload: JsonObject) -> str:
    parts: list[str] = []
    if "status" in sentry_payload:
        parts.append(f"status={sentry_payload['status']}")
    if "assignedTo" in sentry_payload:
        assigned = sentry_payload["assignedTo"]
        parts.append(f"assignedTo={assigned or '(unassigned)'}")
    if "isBookmarked" in sentry_payload:
        parts.append(f"isBookmarked={sentry_payload['isBookmarked']}")
    if "isPublic" in sentry_payload:
        parts.append(f"isPublic={sentry_payload['isPublic']}")
    if "hasSeen" in sentry_payload:
        parts.append(f"hasSeen={sentry_payload['hasSeen']}")
    return f"Обновить Sentry issue {issue_id}: {', '.join(parts)}"


def validate_issue_update_input(
    payload: object, *, default_project_key: str = "sentry"
) -> IssueUpdateInput:
    if not isinstance(payload, dict):
        raise _bad_request("input должен быть объектом")
    allowed = {
        "request_id",
        "issue_id",
        "status",
        "assigned_to",
        "is_bookmarked",
        "is_public",
        "has_seen",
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
        raise _bad_request("request_id обязателен для изменения issue Sentry")

    raw_issue_id = payload.get("issue_id")
    if (
        not isinstance(raw_issue_id, str)
        or _ISSUE_ID_RE.fullmatch(raw_issue_id.strip()) is None
    ):
        raise _bad_request("Некорректный формат issue_id")
    issue_id = raw_issue_id.strip()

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
        project_key = default_project_key.strip().lower() or "sentry"

    sentry_payload: JsonObject = {}
    if "status" in payload and payload["status"] is not None:
        raw_status = payload["status"]
        if not isinstance(raw_status, str) or raw_status not in VALID_ISSUE_STATUSES:
            raise _bad_request(
                "status должен быть одним из: "
                + ", ".join(sorted(VALID_ISSUE_STATUSES))
            )
        sentry_payload["status"] = raw_status

    if "assigned_to" in payload and payload["assigned_to"] is not None:
        raw_assigned = payload["assigned_to"]
        if (
            not isinstance(raw_assigned, str)
            or len(raw_assigned) > 256
            or "\n" in raw_assigned
            or "\r" in raw_assigned
        ):
            raise _bad_request("assigned_to должен быть строкой до 256 символов")
        sentry_payload["assignedTo"] = raw_assigned.strip()

    for input_field, api_field in (
        ("is_bookmarked", "isBookmarked"),
        ("is_public", "isPublic"),
        ("has_seen", "hasSeen"),
    ):
        if input_field in payload and payload[input_field] is not None:
            raw_bool = payload[input_field]
            if not isinstance(raw_bool, bool):
                raise _bad_request(f"{input_field} должен быть булевым")
            sentry_payload[api_field] = raw_bool

    raw_body = payload.get("body")
    body: str | None = None
    if raw_body is not None:
        if (
            not isinstance(raw_body, str)
            or not raw_body.strip()
            or len(raw_body.strip()) > MAX_BODY_CHARS
        ):
            raise _bad_request(
                f"body должен быть непустой строкой до {MAX_BODY_CHARS} символов"
            )
        body = raw_body.strip()

    effective_payload: JsonObject | None = sentry_payload or None
    if effective_payload is not None and body is None:
        body = _build_default_update_body(issue_id, effective_payload)

    return IssueUpdateInput(
        request_id=request_id,
        issue_id=issue_id,
        project_key=project_key,
        operation=operation,
        sentry_payload=effective_payload,
        body=body,
        preview_token=payload.get("preview_token"),
        content_hash=payload.get("content_hash"),
        rewrite_instruction=payload.get("rewrite_instruction"),
    )
