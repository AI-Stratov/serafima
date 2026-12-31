"""Canonical Action Gate contracts, policy parser, hashing, and wire validators."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal, cast

from serafima_plugin_api import ConfigError, ServiceError
from serafima_plugin_api.context import JsonObject, JsonValue, canonical_json

from . import _allowed_keys, _exact_keys, _integer

ACTION_GATE_MODES: tuple[str, ...] = (
    "confirm",
    "auto",
    "autonomous_gated",
    "direct",
)
ACTION_GATE_OPERATIONS: tuple[str, ...] = ("preview", "rewrite", "confirm", "cancel")
ACTION_GATE_STATUSES: tuple[str, ...] = (
    "preview",
    "escalated",
    "executed",
    "cancelled",
)
ACTION_GATE_CRITIC_VERDICTS: tuple[str, ...] = ("approved", "escalate")

ActionGateMode = Literal["confirm", "auto", "autonomous_gated", "direct"]
ActionGateOperation = Literal["preview", "rewrite", "confirm", "cancel"]
ActionGateStatus = Literal["preview", "escalated", "executed", "cancelled"]
CriticVerdict = Literal["approved", "escalate"]

DEFAULT_PREVIEW_TTL_SECONDS = 600
MIN_PREVIEW_TTL_SECONDS = 30
MAX_PREVIEW_TTL_SECONDS = 3600
DEFAULT_MAX_CRITIC_ROUNDS = 2
MIN_CRITIC_ROUNDS = 1
MAX_CRITIC_ROUNDS = 2
MAX_REWRITE_INSTRUCTION_CHARS = 500
MAX_PREVIEW_TEXT_CHARS = 4000
MAX_TARGET_CHARS = 2048
MAX_ISSUES_COUNT = 16
MAX_ISSUE_CHARS = 500

_SHA256_RE = re.compile(r"[0-9a-f]{64}\Z")
_TOKEN_RE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._:-]{7,127}\Z")
_REQUEST_ID_RE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._:-]{0,127}\Z")
_PROJECT_KEY_RE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._/-]{0,127}\Z")
_ACTION_KIND_RE = re.compile(r"[a-z][a-z0-9_.-]{0,63}\Z")


class ActionNotAppliedError(ServiceError):
    """The transport or provider definitively rejected the action before applying it."""


def action_content_hash(
    *,
    source_kind: str,
    action_kind: str,
    target: str,
    payload: Mapping[str, JsonValue],
) -> str:
    """Compute canonical SHA-256 hex digest of an external write action payload."""
    canonical = canonical_json(
        {
            "source_kind": source_kind,
            "action_kind": action_kind,
            "target": target,
            "payload": dict(payload),
        }
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _nonempty_str(value: object, where: str, maximum: int = 256) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise ConfigError(f"{where} должен быть непустой строкой длиной 1..{maximum}")
    return value


def _optional_str(value: object, where: str, maximum: int = 256) -> str | None:
    if value is None:
        return None
    return _nonempty_str(value, where, maximum)


def _check_mode(value: object, where: str) -> ActionGateMode:
    if not isinstance(value, str) or value not in ACTION_GATE_MODES:
        raise ConfigError(
            f"{where} должен быть одним из: {', '.join(ACTION_GATE_MODES)}"
        )
    return cast(ActionGateMode, value)


def _normalize_project_key(raw: str) -> str:
    cleaned = raw.strip().lower()
    if "/" in cleaned:
        cleaned = cleaned.rsplit("/", 1)[-1]
    return cleaned


@dataclass(frozen=True)
class ProjectActionPolicy:
    default_mode: ActionGateMode | None = None
    actions: tuple[tuple[str, ActionGateMode], ...] = ()

    def resolve(self, action_kind: str | None) -> ActionGateMode | None:
        if action_kind is not None:
            for key, mode in self.actions:
                if key == action_kind:
                    return mode
        return self.default_mode


@dataclass(frozen=True)
class ActionGatePolicy:
    default_mode: ActionGateMode = "confirm"
    max_critic_rounds: int = DEFAULT_MAX_CRITIC_ROUNDS
    preview_ttl_seconds: int = DEFAULT_PREVIEW_TTL_SECONDS
    actions: tuple[tuple[str, ActionGateMode], ...] = ()
    projects: tuple[tuple[str, ProjectActionPolicy], ...] = ()

    def resolve_mode(
        self,
        *,
        project_key: str | None = None,
        action_kind: str | None = None,
    ) -> ActionGateMode:
        if project_key:
            raw_lower = project_key.strip().lower()
            short_lower = _normalize_project_key(project_key)
            for candidate in (raw_lower, short_lower):
                for key, policy in self.projects:
                    if key == candidate:
                        resolved = policy.resolve(action_kind)
                        if resolved is not None:
                            return resolved
        if action_kind is not None:
            for key, mode in self.actions:
                if key == action_kind:
                    return mode
        return self.default_mode


def parse_action_gate_policy(
    raw: object, where: str = "action_gate"
) -> ActionGatePolicy:
    if raw is None:
        return ActionGatePolicy()
    if not isinstance(raw, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _allowed_keys(
        cast(dict[object, object], raw),
        {
            "default_mode",
            "max_critic_rounds",
            "preview_ttl_seconds",
            "actions",
            "projects",
        },
        where,
    )
    default_mode = _check_mode(
        raw.get("default_mode", "confirm"), f"{where}.default_mode"
    )
    rounds = _integer(
        raw.get("max_critic_rounds", DEFAULT_MAX_CRITIC_ROUNDS),
        f"{where}.max_critic_rounds",
    )
    if not MIN_CRITIC_ROUNDS <= rounds <= MAX_CRITIC_ROUNDS:
        raise ConfigError(
            f"{where}.max_critic_rounds должен быть {MIN_CRITIC_ROUNDS}..{MAX_CRITIC_ROUNDS}"
        )
    ttl = _integer(
        raw.get("preview_ttl_seconds", DEFAULT_PREVIEW_TTL_SECONDS),
        f"{where}.preview_ttl_seconds",
    )
    if not MIN_PREVIEW_TTL_SECONDS <= ttl <= MAX_PREVIEW_TTL_SECONDS:
        raise ConfigError(
            f"{where}.preview_ttl_seconds должен быть {MIN_PREVIEW_TTL_SECONDS}..{MAX_PREVIEW_TTL_SECONDS}"
        )

    actions: list[tuple[str, ActionGateMode]] = []
    raw_actions = raw.get("actions")
    if raw_actions is not None:
        if not isinstance(raw_actions, dict):
            raise ConfigError(f"{where}.actions должен быть объектом")
        for action_key, mode_val in sorted(raw_actions.items()):
            if (
                not isinstance(action_key, str)
                or _ACTION_KIND_RE.fullmatch(action_key) is None
            ):
                raise ConfigError(
                    f"{where}.actions: некорректный ключ действия {action_key!r}"
                )
            actions.append(
                (action_key, _check_mode(mode_val, f"{where}.actions.{action_key}"))
            )

    projects: list[tuple[str, ProjectActionPolicy]] = []
    raw_projects = raw.get("projects")
    if raw_projects is not None:
        if not isinstance(raw_projects, dict):
            raise ConfigError(f"{where}.projects должен быть объектом")
        for proj_key, proj_val in sorted(raw_projects.items()):
            if (
                not isinstance(proj_key, str)
                or _PROJECT_KEY_RE.fullmatch(proj_key.strip()) is None
            ):
                raise ConfigError(
                    f"{where}.projects: некорректный project_key {proj_key!r}"
                )
            norm_key = proj_key.strip().lower()
            if isinstance(proj_val, str):
                mode = _check_mode(proj_val, f"{where}.projects.{proj_key}")
                projects.append((norm_key, ProjectActionPolicy(default_mode=mode)))
            elif isinstance(proj_val, dict):
                _allowed_keys(
                    cast(dict[object, object], proj_val),
                    {"default_mode", "actions"},
                    f"{where}.projects.{proj_key}",
                )
                proj_default: ActionGateMode | None = None
                if "default_mode" in proj_val and proj_val["default_mode"] is not None:
                    proj_default = _check_mode(
                        proj_val["default_mode"],
                        f"{where}.projects.{proj_key}.default_mode",
                    )
                proj_actions: list[tuple[str, ActionGateMode]] = []
                if "actions" in proj_val and proj_val["actions"] is not None:
                    if not isinstance(proj_val["actions"], dict):
                        raise ConfigError(
                            f"{where}.projects.{proj_key}.actions должен быть объектом"
                        )
                    for a_key, a_mode in sorted(proj_val["actions"].items()):
                        if (
                            not isinstance(a_key, str)
                            or _ACTION_KIND_RE.fullmatch(a_key) is None
                        ):
                            raise ConfigError(
                                f"{where}.projects.{proj_key}.actions: некорректный ключ {a_key!r}"
                            )
                        proj_actions.append(
                            (
                                a_key,
                                _check_mode(
                                    a_mode,
                                    f"{where}.projects.{proj_key}.actions.{a_key}",
                                ),
                            )
                        )
                projects.append(
                    (
                        norm_key,
                        ProjectActionPolicy(
                            default_mode=proj_default,
                            actions=tuple(proj_actions),
                        ),
                    )
                )
            else:
                raise ConfigError(
                    f"{where}.projects.{proj_key} должен быть режимом или объектом"
                )

    return ActionGatePolicy(
        default_mode=default_mode,
        max_critic_rounds=rounds,
        preview_ttl_seconds=ttl,
        actions=tuple(actions),
        projects=tuple(projects),
    )


def validate_operation(value: object, where: str = "operation") -> ActionGateOperation:
    if value is None:
        return "confirm"
    if not isinstance(value, str) or value not in ACTION_GATE_OPERATIONS:
        raise ConfigError(
            f"{where} должен быть одним из: {', '.join(ACTION_GATE_OPERATIONS)}"
        )
    return cast(ActionGateOperation, value)


def validate_request_id(value: object, where: str = "request_id") -> str:
    if not isinstance(value, str) or _REQUEST_ID_RE.fullmatch(value) is None:
        raise ConfigError(f"{where} должен быть непустым идентификатором длиной 1..128")
    return value


def validate_preview_token(value: object, where: str = "preview_token") -> str:
    if not isinstance(value, str) or _TOKEN_RE.fullmatch(value) is None:
        raise ConfigError(f"{where} имеет некорректный формат токена")
    return value


def validate_content_hash(value: object, where: str = "content_hash") -> str:
    if not isinstance(value, str) or _SHA256_RE.fullmatch(value) is None:
        raise ConfigError(f"{where} должен быть SHA-256 hex строкой длиной 64")
    return value


def validate_rewrite_instruction(
    value: object, where: str = "rewrite_instruction"
) -> str:
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value.strip()) > MAX_REWRITE_INSTRUCTION_CHARS
    ):
        raise ConfigError(
            f"{where} должен быть непустой строкой длиной 1..{MAX_REWRITE_INSTRUCTION_CHARS}"
        )
    cleaned = " ".join(value.split())
    return cleaned


@dataclass(frozen=True)
class ActionDraft:
    preview_token: str | None
    content_hash: str
    revision: int
    source_kind: str
    action_kind: str
    project_key: str
    target: str
    target_label: str
    action_label: str
    preview_text: str
    payload: JsonObject
    created_at: str
    expires_at: str | None
    ttl_seconds: int

    def to_json(self) -> JsonObject:
        return {
            "preview_token": self.preview_token,
            "content_hash": self.content_hash,
            "revision": self.revision,
            "source_kind": self.source_kind,
            "action_kind": self.action_kind,
            "project_key": self.project_key,
            "target": self.target,
            "target_label": self.target_label,
            "action_label": self.action_label,
            "preview_text": self.preview_text,
            "payload": dict(self.payload),
            "created_at": self.created_at,
            "expires_at": self.expires_at,
            "ttl_seconds": self.ttl_seconds,
        }


@dataclass(frozen=True)
class CriticSummary:
    rounds: int
    max_rounds: int
    verdict: CriticVerdict
    issues: tuple[str, ...]
    applied_rule_ids: tuple[str, ...]

    def to_json(self) -> JsonObject:
        return {
            "rounds": self.rounds,
            "max_rounds": self.max_rounds,
            "verdict": self.verdict,
            "issues": list(self.issues),
            "applied_rule_ids": list(self.applied_rule_ids),
        }


@dataclass(frozen=True)
class ActionGateResponse:
    status: ActionGateStatus
    policy_mode: ActionGateMode
    executed: bool
    draft: ActionDraft | None = None
    critic: CriticSummary | None = None
    escalation_reason: str | None = None
    receipt: JsonObject | None = None

    def to_json(self) -> JsonObject:
        return {
            "status": self.status,
            "policy_mode": self.policy_mode,
            "executed": self.executed,
            "draft": self.draft.to_json() if self.draft is not None else None,
            "critic": self.critic.to_json() if self.critic is not None else None,
            "escalation_reason": self.escalation_reason,
            "receipt": dict(self.receipt) if self.receipt is not None else None,
        }


def validate_action_draft(value: object, where: str = "draft") -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(
        cast(dict[object, object], value),
        {
            "preview_token",
            "content_hash",
            "revision",
            "source_kind",
            "action_kind",
            "project_key",
            "target",
            "target_label",
            "action_label",
            "preview_text",
            "payload",
            "created_at",
            "expires_at",
            "ttl_seconds",
        },
        where,
    )
    if value["preview_token"] is not None:
        validate_preview_token(value["preview_token"], f"{where}.preview_token")
    validate_content_hash(value["content_hash"], f"{where}.content_hash")
    rev = _integer(value["revision"], f"{where}.revision")
    if rev < 1:
        raise ConfigError(f"{where}.revision должен быть >= 1")
    _nonempty_str(value["source_kind"], f"{where}.source_kind", 64)
    _nonempty_str(value["action_kind"], f"{where}.action_kind", 64)
    _nonempty_str(value["project_key"], f"{where}.project_key", 128)
    _nonempty_str(value["target"], f"{where}.target", MAX_TARGET_CHARS)
    _nonempty_str(value["target_label"], f"{where}.target_label", 256)
    _nonempty_str(value["action_label"], f"{where}.action_label", 128)
    _nonempty_str(
        value["preview_text"], f"{where}.preview_text", MAX_PREVIEW_TEXT_CHARS
    )
    if not isinstance(value["payload"], dict):
        raise ConfigError(f"{where}.payload должен быть объектом")
    _nonempty_str(value["created_at"], f"{where}.created_at", 64)
    _optional_str(value["expires_at"], f"{where}.expires_at", 64)
    ttl = _integer(value["ttl_seconds"], f"{where}.ttl_seconds")
    if ttl < 0 or ttl > MAX_PREVIEW_TTL_SECONDS:
        raise ConfigError(
            f"{where}.ttl_seconds должен быть 0..{MAX_PREVIEW_TTL_SECONDS}"
        )
    return cast(JsonObject, value)


def validate_critic_summary(value: object, where: str = "critic") -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(
        cast(dict[object, object], value),
        {"rounds", "max_rounds", "verdict", "issues", "applied_rule_ids"},
        where,
    )
    rounds = _integer(value["rounds"], f"{where}.rounds")
    max_rounds = _integer(value["max_rounds"], f"{where}.max_rounds")
    if rounds < 0 or max_rounds < 1 or max_rounds > MAX_CRITIC_ROUNDS:
        raise ConfigError(f"{where}: некорректное число раундов критика")
    verdict = value["verdict"]
    if not isinstance(verdict, str) or verdict not in ACTION_GATE_CRITIC_VERDICTS:
        raise ConfigError(
            f"{where}.verdict должен быть одним из: {', '.join(ACTION_GATE_CRITIC_VERDICTS)}"
        )
    issues = value["issues"]
    if (
        not isinstance(issues, list)
        or len(issues) > MAX_ISSUES_COUNT
        or any(
            not isinstance(item, str) or not item.strip() or len(item) > MAX_ISSUE_CHARS
            for item in issues
        )
    ):
        raise ConfigError(f"{where}.issues должен быть списком непустых строк")
    rule_ids = value["applied_rule_ids"]
    if not isinstance(rule_ids, list) or any(
        not isinstance(item, str) or not item.strip() for item in rule_ids
    ):
        raise ConfigError(f"{where}.applied_rule_ids должен быть списком строк")
    return cast(JsonObject, value)


def validate_action_gate_response(value: object, where: str = "response") -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(
        cast(dict[object, object], value),
        {
            "status",
            "policy_mode",
            "executed",
            "draft",
            "critic",
            "escalation_reason",
            "receipt",
        },
        where,
    )
    status = value["status"]
    if not isinstance(status, str) or status not in ACTION_GATE_STATUSES:
        raise ConfigError(
            f"{where}.status должен быть одним из: {', '.join(ACTION_GATE_STATUSES)}"
        )
    _check_mode(value["policy_mode"], f"{where}.policy_mode")
    if not isinstance(value["executed"], bool):
        raise ConfigError(f"{where}.executed должен быть булевым")
    if value["draft"] is not None:
        validate_action_draft(value["draft"], f"{where}.draft")
    if value["critic"] is not None:
        validate_critic_summary(value["critic"], f"{where}.critic")
    _optional_str(value["escalation_reason"], f"{where}.escalation_reason", 1000)
    if value["receipt"] is not None and not isinstance(value["receipt"], dict):
        raise ConfigError(f"{where}.receipt должен быть объектом или null")

    if status == "executed":
        if not value["executed"] or value["receipt"] is None:
            raise ConfigError(
                f"{where}: при status=executed требуются executed=true и receipt"
            )
    else:
        if value["executed"] or value["receipt"] is not None:
            raise ConfigError(
                f"{where}: при status={status} executed должен быть false и receipt=null"
            )
    if status in {"preview", "escalated"} and value["draft"] is None:
        raise ConfigError(f"{where}: при status={status} требуется draft")
    if status == "escalated" and value["escalation_reason"] is None:
        raise ConfigError(f"{where}: при status=escalated требуется escalation_reason")
    return cast(JsonObject, value)
