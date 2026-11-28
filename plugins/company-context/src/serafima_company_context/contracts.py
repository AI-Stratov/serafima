"""Closed contracts and input validators for serafima.company-context."""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import cast

from serafima_plugin_api import ConfigError, JsonObject, ServiceError

DEFAULT_MAX_CHARS = 8000
MAX_ALLOWED_CHARS = 64000
MAX_DOC_BYTES = 65536
MAX_RULE_TEXT_CHARS = 1000
MAX_SOURCE_REFS = 32
MAX_QUERY_CHARS = 512
MAX_SOURCE_CHARS = 128

_KEY_PATTERN = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}\Z")
_RULE_ID_PATTERN = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._:-]{0,127}\Z")
_REQUEST_ID_PATTERN = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._:-]{0,127}\Z")


class ContextBlockKind(StrEnum):
    OWNER_RULE = "owner_rule"
    PROJECT_DOC = "project_doc"
    COMPANY_DOC = "company_doc"
    PROCEDURE = "procedure"
    MEMORY = "memory"


class RuleScopeKind(StrEnum):
    GLOBAL = "global"
    PROJECT = "project"
    TASK = "task"


@dataclass(frozen=True)
class CompanyContextConfig:
    knowledge_dir: Path | None
    default_max_chars: int


@dataclass(frozen=True)
class ResolveScope:
    task_kind: str
    project_key: str | None
    source_refs: tuple[str, ...]


@dataclass(frozen=True)
class ResolveRequest:
    scope: ResolveScope
    query: str | None
    max_chars: int


@dataclass(frozen=True)
class RuleUpsertRequest:
    request_id: str | None
    rule_id: str | None
    scope_kind: RuleScopeKind
    project_key: str | None
    task_kind: str | None
    text: str
    source: str
    enabled: bool


@dataclass(frozen=True)
class RuleToggleRequest:
    request_id: str | None
    rule_id: str
    enabled: bool


@dataclass(frozen=True)
class RulesListRequest:
    include_disabled: bool
    project_key: str | None


def _bad_request(message: str) -> ServiceError:
    return ServiceError("bad_request", message, {})


def _nonempty_str(value: object, where: str, maximum: int) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise _bad_request(
            f"{where} должен быть непустой строкой до {maximum} символов"
        )
    return value.strip()


def _optional_key(value: object, where: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or _KEY_PATTERN.fullmatch(value) is None:
        raise _bad_request(f"{where} содержит недопустимый идентификатор")
    return value


def _optional_request_id(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or _REQUEST_ID_PATTERN.fullmatch(value) is None:
        raise _bad_request("request_id должен быть непустой строкой [a-zA-Z0-9._:-]")
    return value


def parse_config(raw: object) -> CompanyContextConfig:
    if not isinstance(raw, dict):
        raise ConfigError("config должен быть объектом")
    unknown = set(raw) - {"knowledge_dir", "default_max_chars"}
    if unknown:
        raise ConfigError(f"неизвестные поля config: {', '.join(sorted(unknown))}")
    knowledge_raw = raw.get("knowledge_dir")
    knowledge_dir: Path | None = None
    if knowledge_raw is not None:
        if (
            not isinstance(knowledge_raw, str)
            or not knowledge_raw
            or "\0" in knowledge_raw
        ):
            raise ConfigError(
                "config.knowledge_dir должен быть непустым путём или null"
            )
        path = Path(knowledge_raw)
        if not path.is_absolute():
            raise ConfigError("config.knowledge_dir должен быть абсолютным путём")
        knowledge_dir = path
    default_max = raw.get("default_max_chars", DEFAULT_MAX_CHARS)
    if (
        isinstance(default_max, bool)
        or not isinstance(default_max, int)
        or not 1 <= default_max <= MAX_ALLOWED_CHARS
    ):
        raise ConfigError(
            f"config.default_max_chars должен быть целым числом 1..{MAX_ALLOWED_CHARS}"
        )
    return CompanyContextConfig(
        knowledge_dir=knowledge_dir, default_max_chars=default_max
    )


def validate_resolve_input(
    payload: object, *, default_max_chars: int = DEFAULT_MAX_CHARS
) -> ResolveRequest:
    if not isinstance(payload, dict):
        raise _bad_request("input должен быть объектом")
    unknown = set(payload) - {"scope", "query", "max_chars"}
    if unknown:
        raise _bad_request(f"неизвестные поля input: {', '.join(sorted(unknown))}")
    scope_raw = payload.get("scope")
    if not isinstance(scope_raw, dict):
        raise _bad_request("scope должен быть объектом")
    scope_unknown = set(scope_raw) - {"task_kind", "project_key", "source_refs"}
    if scope_unknown:
        raise _bad_request(
            f"неизвестные поля scope: {', '.join(sorted(scope_unknown))}"
        )
    task_kind = _nonempty_str(scope_raw.get("task_kind"), "scope.task_kind", 128)
    project_key = _optional_key(scope_raw.get("project_key"), "scope.project_key")
    refs_raw = scope_raw.get("source_refs", [])
    if (
        not isinstance(refs_raw, list)
        or len(refs_raw) > MAX_SOURCE_REFS
        or any(
            not isinstance(item, str) or not item.strip() or len(item) > 512
            for item in refs_raw
        )
    ):
        raise _bad_request("scope.source_refs должен быть списком непустых строк")
    query_raw = payload.get("query")
    query: str | None = None
    if query_raw is not None:
        if not isinstance(query_raw, str) or len(query_raw) > MAX_QUERY_CHARS:
            raise _bad_request(
                f"query должен быть строкой до {MAX_QUERY_CHARS} символов"
            )
        query = query_raw.strip() or None
    max_chars_raw = payload.get("max_chars", default_max_chars)
    if (
        isinstance(max_chars_raw, bool)
        or not isinstance(max_chars_raw, int)
        or not 1 <= max_chars_raw <= MAX_ALLOWED_CHARS
    ):
        raise _bad_request(f"max_chars должен быть целым числом 1..{MAX_ALLOWED_CHARS}")
    return ResolveRequest(
        scope=ResolveScope(
            task_kind=task_kind,
            project_key=project_key,
            source_refs=tuple(item.strip() for item in refs_raw),
        ),
        query=query,
        max_chars=max_chars_raw,
    )


def validate_rule_upsert_input(payload: object) -> RuleUpsertRequest:
    if not isinstance(payload, dict):
        raise _bad_request("input должен быть объектом")
    allowed = {
        "request_id",
        "rule_id",
        "scope_kind",
        "project_key",
        "task_kind",
        "text",
        "source",
        "enabled",
    }
    unknown = set(payload) - allowed
    if unknown:
        raise _bad_request(f"неизвестные поля input: {', '.join(sorted(unknown))}")
    request_id = _optional_request_id(payload.get("request_id"))
    rule_id_raw = payload.get("rule_id")
    if rule_id_raw is not None:
        if (
            not isinstance(rule_id_raw, str)
            or _RULE_ID_PATTERN.fullmatch(rule_id_raw) is None
        ):
            raise _bad_request("rule_id содержит недопустимые символы")
    scope_raw = payload.get("scope_kind")
    try:
        scope_kind = RuleScopeKind(cast(str, scope_raw))
    except ValueError as exc:
        raise _bad_request("scope_kind должен быть global, project или task") from exc
    project_key = _optional_key(payload.get("project_key"), "project_key")
    task_kind_raw = payload.get("task_kind")
    task_kind = (
        None
        if task_kind_raw is None
        else _nonempty_str(task_kind_raw, "task_kind", 128)
    )
    if scope_kind is RuleScopeKind.PROJECT and project_key is None:
        raise _bad_request("Для scope_kind=project требуется project_key")
    if scope_kind is RuleScopeKind.TASK and task_kind is None:
        raise _bad_request("Для scope_kind=task требуется task_kind")
    text = _nonempty_str(payload.get("text"), "text", MAX_RULE_TEXT_CHARS)
    source_raw = payload.get("source", "owner")
    source = _nonempty_str(source_raw, "source", MAX_SOURCE_CHARS)
    enabled = payload.get("enabled", True)
    if not isinstance(enabled, bool):
        raise _bad_request("enabled должен быть булевым")
    return RuleUpsertRequest(
        request_id=request_id,
        rule_id=rule_id_raw,
        scope_kind=scope_kind,
        project_key=project_key,
        task_kind=task_kind,
        text=text,
        source=source,
        enabled=enabled,
    )


def validate_rule_toggle_input(payload: object) -> RuleToggleRequest:
    if not isinstance(payload, dict):
        raise _bad_request("input должен быть объектом")
    unknown = set(payload) - {"request_id", "rule_id", "enabled"}
    if unknown:
        raise _bad_request(f"неизвестные поля input: {', '.join(sorted(unknown))}")
    request_id = _optional_request_id(payload.get("request_id"))
    rule_id = payload.get("rule_id")
    if not isinstance(rule_id, str) or _RULE_ID_PATTERN.fullmatch(rule_id) is None:
        raise _bad_request("rule_id должен быть корректным идентификатором")
    enabled = payload.get("enabled")
    if not isinstance(enabled, bool):
        raise _bad_request("enabled должен быть булевым")
    return RuleToggleRequest(
        request_id=request_id,
        rule_id=rule_id,
        enabled=enabled,
    )


def validate_rules_list_input(payload: object) -> RulesListRequest:
    if not isinstance(payload, dict):
        raise _bad_request("input должен быть объектом")
    unknown = set(payload) - {"include_disabled", "project_key"}
    if unknown:
        raise _bad_request(f"неизвестные поля input: {', '.join(sorted(unknown))}")
    include_disabled = payload.get("include_disabled", True)
    if not isinstance(include_disabled, bool):
        raise _bad_request("include_disabled должен быть булевым")
    project_key = _optional_key(payload.get("project_key"), "project_key")
    return RulesListRequest(
        include_disabled=include_disabled,
        project_key=project_key,
    )


def validate_request_lookup_input(payload: object) -> str:
    if not isinstance(payload, dict) or set(payload) != {"request_id"}:
        raise _bad_request("Ожидается единственное поле request_id")
    value = _optional_request_id(payload.get("request_id"))
    if value is None:
        raise _bad_request("request_id обязателен")
    return value


def serialize_rule_row(row: JsonObject) -> JsonObject:
    return dict(row)
