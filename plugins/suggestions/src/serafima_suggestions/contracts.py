"""Closed contracts, enums, and validators for serafima.suggestions."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import cast

from serafima_plugin_api import ConfigError, JsonObject, ServiceError

MAX_TITLE_CHARS = 80
MAX_SUMMARY_CHARS = 500
MAX_WHY_NOW_CHARS = 200
MAX_ACTIONS_PER_CARD = 2
MAX_EVIDENCE_LINKS = 8
DEFAULT_FEED_LIMIT = 3
MAX_FEED_LIMIT = 10
MAX_ACTIVE_TASKS_RETURNED = 3
DEFAULT_SNOOZE_MINUTES = 60
MAX_SNOOZE_MINUTES = 1440
MAX_FEEDBACK_NOTE_CHARS = 500
DEFAULT_FEEDBACK_LIST_LIMIT = 20
MAX_FEEDBACK_LIST_LIMIT = 100
DEFAULT_ACTIVE_TASK_TTL_SECONDS = 300
MIN_ACTIVE_TASK_TTL_SECONDS = 10
MAX_ACTIVE_TASK_TTL_SECONDS = 3600
MAX_RECONCILE_KEYS = 500

_ID_PATTERN = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._:-]{0,127}\Z")
_KEY_PATTERN = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._:-]{0,255}\Z")


class PresenceState(StrEnum):
    IDLE = "idle"
    WORKING = "working"
    ATTENTION = "attention"
    DEGRADED = "degraded"


class Urgency(StrEnum):
    SILENT_STATUS = "silent_status"
    NORMAL = "normal"
    URGENT = "urgent"


class CardState(StrEnum):
    OPEN = "open"
    ACTED = "acted"
    DISMISSED = "dismissed"
    EXPIRED = "expired"
    SUPERSEDED = "superseded"


class FeedbackVerdict(StrEnum):
    USEFUL = "useful"
    NOISE = "noise"
    WRONG = "wrong"


class ActionKind(StrEnum):
    OPEN_URL = "open_url"
    RUN_SOURCE_ACTION = "run_source_action"
    PREFILL_PROMPT = "prefill_prompt"


class MutateAction(StrEnum):
    DISMISS = "dismiss"
    MARK_ACTED = "mark_acted"
    SNOOZE = "snooze"


class TaskEventAction(StrEnum):
    START = "start"
    FINISH = "finish"
    SET_DEGRADED = "set_degraded"
    CLEAR_DEGRADED = "clear_degraded"


@dataclass(frozen=True)
class SuggestionsConfig:
    default_feed_limit: int
    active_task_ttl_seconds: int = DEFAULT_ACTIVE_TASK_TTL_SECONDS


@dataclass(frozen=True)
class PublishRequest:
    dedupe_key: str
    revision_key: str
    source_kind: str
    urgency: Urgency
    title: str
    summary: str
    why_now: str
    evidence_links: tuple[JsonObject, ...]
    actions: tuple[JsonObject, ...]
    project_key: str | None
    expires_at: str | None
    meeting: JsonObject | None = None
    update_quiet_summary: bool = True


@dataclass(frozen=True)
class TaskEventRequest:
    action: TaskEventAction
    task_id: str | None
    source_kind: str | None
    label: str | None
    reason: str | None


@dataclass(frozen=True)
class FeedRequest:
    limit: int


@dataclass(frozen=True)
class MutateRequest:
    request_id: str | None
    suggestion_id: str
    action: MutateAction
    snooze_minutes: int


@dataclass(frozen=True)
class FeedbackRequest:
    request_id: str | None
    suggestion_id: str
    verdict: FeedbackVerdict
    note: str | None


@dataclass(frozen=True)
class QuietRequest:
    request_id: str | None
    minutes: int


@dataclass(frozen=True)
class ResolveDedupeRequest:
    dedupe_key: str
    state: CardState


@dataclass(frozen=True)
class ReconcileSourceRequest:
    source_kind: str
    active_dedupe_keys: frozenset[str]
    state: CardState
    dedupe_prefix: str | None = None
    project_key: str | None = None


def _bad_request(message: str) -> ServiceError:
    return ServiceError("bad_request", message, {})


def _nonempty_str(value: object, where: str, maximum: int) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise _bad_request(
            f"{where} должен быть непустой строкой до {maximum} символов"
        )
    return value.strip()


def _optional_id(value: object, where: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or _ID_PATTERN.fullmatch(value) is None:
        raise _bad_request(f"{where} содержит недопустимые символы")
    return value


def _required_id(value: object, where: str) -> str:
    parsed = _optional_id(value, where)
    if parsed is None:
        raise _bad_request(f"{where} обязателен")
    return parsed


def _parse_iso_datetime(value: object, where: str) -> str:
    if not isinstance(value, str) or not value:
        raise _bad_request(f"{where} должен быть ISO-датой")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise _bad_request(f"{where} должен быть корректной ISO-датой") from exc
    if parsed.tzinfo is None:
        raise _bad_request(f"{where} должен содержать часовой пояс")
    return parsed.astimezone(UTC).isoformat()


def _validate_evidence_links(raw: object) -> tuple[JsonObject, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list) or len(raw) > MAX_EVIDENCE_LINKS:
        raise _bad_request(
            f"evidence_links должен быть списком до {MAX_EVIDENCE_LINKS} элементов"
        )
    items: list[JsonObject] = []
    for index, entry in enumerate(raw):
        if not isinstance(entry, dict) or set(entry) != {"label", "url"}:
            raise _bad_request(f"evidence_links[{index}] должен содержать label и url")
        label = _nonempty_str(entry["label"], f"evidence_links[{index}].label", 128)
        url = _nonempty_str(entry["url"], f"evidence_links[{index}].url", 2048)
        items.append({"label": label, "url": url})
    return tuple(items)


def _validate_actions(raw: object) -> tuple[JsonObject, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list) or len(raw) > MAX_ACTIONS_PER_CARD:
        raise _bad_request(
            f"actions должен быть списком до {MAX_ACTIONS_PER_CARD} элементов"
        )
    items: list[JsonObject] = []
    for index, entry in enumerate(raw):
        if not isinstance(entry, dict):
            raise _bad_request(f"actions[{index}] должен быть объектом")
        try:
            kind = ActionKind(cast(str, entry.get("kind")))
        except ValueError as exc:
            raise _bad_request(f"actions[{index}].kind не поддерживается") from exc
        label = _nonempty_str(entry.get("label"), f"actions[{index}].label", 64)
        if kind is ActionKind.OPEN_URL:
            if set(entry) != {"kind", "label", "url"}:
                raise _bad_request(
                    f"actions[{index}] для open_url требует kind, label, url"
                )
            items.append(
                {
                    "kind": kind.value,
                    "label": label,
                    "url": _nonempty_str(entry["url"], f"actions[{index}].url", 2048),
                }
            )
        elif kind is ActionKind.PREFILL_PROMPT:
            if set(entry) != {"kind", "label", "prompt"}:
                raise _bad_request(
                    f"actions[{index}] для prefill_prompt требует kind, label, prompt"
                )
            items.append(
                {
                    "kind": kind.value,
                    "label": label,
                    "prompt": _nonempty_str(
                        entry["prompt"], f"actions[{index}].prompt", 512
                    ),
                }
            )
        else:
            if set(entry) != {"kind", "label", "contract", "payload"}:
                raise _bad_request(
                    f"actions[{index}] для run_source_action требует kind, label, contract, payload"
                )
            if not isinstance(entry["payload"], dict):
                raise _bad_request(f"actions[{index}].payload должен быть объектом")
            items.append(
                {
                    "kind": kind.value,
                    "label": label,
                    "contract": _nonempty_str(
                        entry["contract"], f"actions[{index}].contract", 128
                    ),
                    "payload": dict(entry["payload"]),
                }
            )
    return tuple(items)


def parse_config(raw: object) -> SuggestionsConfig:
    if not isinstance(raw, dict):
        raise ConfigError("config должен быть объектом")
    unknown = set(raw) - {"default_feed_limit", "active_task_ttl_seconds"}
    if unknown:
        raise ConfigError(f"неизвестные поля config: {', '.join(sorted(unknown))}")
    limit = raw.get("default_feed_limit", DEFAULT_FEED_LIMIT)
    if (
        isinstance(limit, bool)
        or not isinstance(limit, int)
        or not 1 <= limit <= MAX_FEED_LIMIT
    ):
        raise ConfigError(f"config.default_feed_limit должен быть 1..{MAX_FEED_LIMIT}")
    task_ttl = raw.get("active_task_ttl_seconds", DEFAULT_ACTIVE_TASK_TTL_SECONDS)
    if (
        isinstance(task_ttl, bool)
        or not isinstance(task_ttl, int)
        or not MIN_ACTIVE_TASK_TTL_SECONDS <= task_ttl <= MAX_ACTIVE_TASK_TTL_SECONDS
    ):
        raise ConfigError(
            f"config.active_task_ttl_seconds должен быть {MIN_ACTIVE_TASK_TTL_SECONDS}..{MAX_ACTIVE_TASK_TTL_SECONDS}"
        )
    return SuggestionsConfig(default_feed_limit=limit, active_task_ttl_seconds=task_ttl)


def _validate_meeting(raw: object) -> JsonObject | None:
    if raw is None:
        return None
    if not isinstance(raw, dict) or set(raw) != {"starts_at", "attendees"}:
        raise _bad_request("meeting должен содержать starts_at и attendees")
    names = raw["attendees"]
    if not isinstance(names, list) or not all(isinstance(name, str) for name in names):
        raise _bad_request("meeting.attendees должен быть списком имён")
    return {
        "starts_at": _parse_iso_datetime(raw["starts_at"], "meeting.starts_at"),
        "attendees": names,
    }


def validate_publish_input(payload: object) -> PublishRequest:
    if not isinstance(payload, dict):
        raise _bad_request("input должен быть объектом")
    allowed = {
        "dedupe_key",
        "revision_key",
        "source_kind",
        "urgency",
        "title",
        "summary",
        "why_now",
        "evidence_links",
        "actions",
        "project_key",
        "expires_at",
        "meeting",
        "update_quiet_summary",
    }
    unknown = set(payload) - allowed
    if unknown:
        raise _bad_request(f"неизвестные поля input: {', '.join(sorted(unknown))}")
    dedupe_key = payload.get("dedupe_key")
    if not isinstance(dedupe_key, str) or _KEY_PATTERN.fullmatch(dedupe_key) is None:
        raise _bad_request("dedupe_key содержит недопустимые символы")
    revision_key = payload.get("revision_key")
    if (
        not isinstance(revision_key, str)
        or _KEY_PATTERN.fullmatch(revision_key) is None
    ):
        raise _bad_request("revision_key содержит недопустимые символы")
    source_kind = _nonempty_str(payload.get("source_kind"), "source_kind", 64)
    try:
        urgency = Urgency(cast(str, payload.get("urgency")))
    except ValueError as exc:
        raise _bad_request(
            "urgency должен быть silent_status, normal или urgent"
        ) from exc
    title = _nonempty_str(payload.get("title"), "title", MAX_TITLE_CHARS)
    summary = _nonempty_str(payload.get("summary"), "summary", MAX_SUMMARY_CHARS)
    why_now = _nonempty_str(payload.get("why_now"), "why_now", MAX_WHY_NOW_CHARS)
    project_raw = payload.get("project_key")
    project_key = (
        None if project_raw is None else _nonempty_str(project_raw, "project_key", 128)
    )
    expires_raw = payload.get("expires_at")
    expires_at = (
        None if expires_raw is None else _parse_iso_datetime(expires_raw, "expires_at")
    )
    quiet_raw = payload.get("update_quiet_summary")
    if quiet_raw is None:
        update_quiet_summary = source_kind != "jira"
    elif isinstance(quiet_raw, bool):
        update_quiet_summary = quiet_raw
    else:
        raise _bad_request("update_quiet_summary должен быть bool")
    return PublishRequest(
        dedupe_key=dedupe_key,
        revision_key=revision_key,
        source_kind=source_kind,
        urgency=urgency,
        title=title,
        summary=summary,
        why_now=why_now,
        evidence_links=_validate_evidence_links(payload.get("evidence_links")),
        actions=_validate_actions(payload.get("actions")),
        project_key=project_key,
        expires_at=expires_at,
        meeting=_validate_meeting(payload.get("meeting")),
        update_quiet_summary=update_quiet_summary,
    )


def validate_task_input(payload: object) -> TaskEventRequest:
    if not isinstance(payload, dict):
        raise _bad_request("input должен быть объектом")
    unknown = set(payload) - {"action", "task_id", "source_kind", "label", "reason"}
    if unknown:
        raise _bad_request(f"неизвестные поля input: {', '.join(sorted(unknown))}")
    try:
        action = TaskEventAction(cast(str, payload.get("action")))
    except ValueError as exc:
        raise _bad_request(
            "action должен быть start, finish, set_degraded или clear_degraded"
        ) from exc
    task_id = _optional_id(payload.get("task_id"), "task_id")
    source_kind = (
        None
        if payload.get("source_kind") is None
        else _nonempty_str(payload.get("source_kind"), "source_kind", 64)
    )
    label = (
        None
        if payload.get("label") is None
        else _nonempty_str(payload.get("label"), "label", 160)
    )
    reason = (
        None
        if payload.get("reason") is None
        else _nonempty_str(payload.get("reason"), "reason", 200)
    )
    if action is TaskEventAction.START and (
        task_id is None or source_kind is None or label is None
    ):
        raise _bad_request("Для action=start требуются task_id, source_kind и label")
    if action is TaskEventAction.FINISH and task_id is None:
        raise _bad_request("Для action=finish требуется task_id")
    if action is TaskEventAction.SET_DEGRADED and reason is None:
        raise _bad_request("Для action=set_degraded требуется reason")
    return TaskEventRequest(
        action=action,
        task_id=task_id,
        source_kind=source_kind,
        label=label,
        reason=reason,
    )


def validate_feed_input(
    payload: object, *, default_limit: int = DEFAULT_FEED_LIMIT
) -> FeedRequest:
    if not isinstance(payload, dict):
        raise _bad_request("input должен быть объектом")
    unknown = set(payload) - {"limit"}
    if unknown:
        raise _bad_request(f"неизвестные поля input: {', '.join(sorted(unknown))}")
    limit = payload.get("limit", default_limit)
    if (
        isinstance(limit, bool)
        or not isinstance(limit, int)
        or not 1 <= limit <= MAX_FEED_LIMIT
    ):
        raise _bad_request(f"limit должен быть целым числом 1..{MAX_FEED_LIMIT}")
    return FeedRequest(limit=limit)


def validate_mutate_input(payload: object) -> MutateRequest:
    if not isinstance(payload, dict):
        raise _bad_request("input должен быть объектом")
    unknown = set(payload) - {"request_id", "suggestion_id", "action", "snooze_minutes"}
    if unknown:
        raise _bad_request(f"неизвестные поля input: {', '.join(sorted(unknown))}")
    request_id = _optional_id(payload.get("request_id"), "request_id")
    suggestion_id = _required_id(payload.get("suggestion_id"), "suggestion_id")
    try:
        action = MutateAction(cast(str, payload.get("action")))
    except ValueError as exc:
        raise _bad_request("action должен быть dismiss, mark_acted или snooze") from exc
    snooze_minutes = payload.get("snooze_minutes", DEFAULT_SNOOZE_MINUTES)
    if (
        isinstance(snooze_minutes, bool)
        or not isinstance(snooze_minutes, int)
        or not 1 <= snooze_minutes <= MAX_SNOOZE_MINUTES
    ):
        raise _bad_request(f"snooze_minutes должен быть 1..{MAX_SNOOZE_MINUTES}")
    return MutateRequest(
        request_id=request_id,
        suggestion_id=suggestion_id,
        action=action,
        snooze_minutes=snooze_minutes,
    )


def validate_feedback_input(payload: object) -> FeedbackRequest:
    if not isinstance(payload, dict):
        raise _bad_request("input должен быть объектом")
    unknown = set(payload) - {"request_id", "suggestion_id", "verdict", "note"}
    if unknown:
        raise _bad_request(f"неизвестные поля input: {', '.join(sorted(unknown))}")
    request_id = _optional_id(payload.get("request_id"), "request_id")
    suggestion_id = _required_id(payload.get("suggestion_id"), "suggestion_id")
    try:
        verdict = FeedbackVerdict(cast(str, payload.get("verdict")))
    except ValueError as exc:
        raise _bad_request("verdict должен быть useful, noise или wrong") from exc
    note_raw = payload.get("note")
    note: str | None = None
    if note_raw is not None:
        if not isinstance(note_raw, str) or len(note_raw) > MAX_FEEDBACK_NOTE_CHARS:
            raise _bad_request(
                f"note должен быть строкой до {MAX_FEEDBACK_NOTE_CHARS} символов"
            )
        note = note_raw.strip() or None
    return FeedbackRequest(
        request_id=request_id,
        suggestion_id=suggestion_id,
        verdict=verdict,
        note=note,
    )


def validate_quiet_input(payload: object) -> QuietRequest:
    if not isinstance(payload, dict):
        raise _bad_request("input должен быть объектом")
    unknown = set(payload) - {"request_id", "minutes"}
    if unknown:
        raise _bad_request(f"неизвестные поля input: {', '.join(sorted(unknown))}")
    request_id = _optional_id(payload.get("request_id"), "request_id")
    minutes = payload.get("minutes")
    if (
        isinstance(minutes, bool)
        or not isinstance(minutes, int)
        or not 0 <= minutes <= MAX_SNOOZE_MINUTES
    ):
        raise _bad_request(f"minutes должен быть целым числом 0..{MAX_SNOOZE_MINUTES}")
    return QuietRequest(request_id=request_id, minutes=minutes)


def validate_feedback_list_input(payload: object) -> int:
    if not isinstance(payload, dict):
        raise _bad_request("input должен быть объектом")
    unknown = set(payload) - {"limit"}
    if unknown:
        raise _bad_request(f"неизвестные поля input: {', '.join(sorted(unknown))}")
    limit = payload.get("limit", DEFAULT_FEEDBACK_LIST_LIMIT)
    if (
        isinstance(limit, bool)
        or not isinstance(limit, int)
        or not 1 <= limit <= MAX_FEEDBACK_LIST_LIMIT
    ):
        raise _bad_request(
            f"limit должен быть целым числом 1..{MAX_FEEDBACK_LIST_LIMIT}"
        )
    return limit


def validate_request_lookup_input(payload: object) -> str:
    if not isinstance(payload, dict) or set(payload) != {"request_id"}:
        raise _bad_request("Ожидается единственное поле request_id")
    return _required_id(payload.get("request_id"), "request_id")


def validate_resolve_dedupe_input(payload: object) -> ResolveDedupeRequest:
    if not isinstance(payload, dict):
        raise _bad_request("input должен быть объектом")
    unknown = set(payload) - {"dedupe_key", "state"}
    if unknown:
        raise _bad_request(f"неизвестные поля input: {', '.join(sorted(unknown))}")
    dedupe_key = payload.get("dedupe_key")
    if not isinstance(dedupe_key, str) or _KEY_PATTERN.fullmatch(dedupe_key) is None:
        raise _bad_request("dedupe_key содержит недопустимые символы")
    raw_state = payload.get("state", CardState.ACTED.value)
    if raw_state not in (CardState.ACTED.value, CardState.DISMISSED.value):
        raise _bad_request("state должен быть acted или dismissed")
    return ResolveDedupeRequest(dedupe_key=dedupe_key, state=CardState(raw_state))


def validate_reconcile_source_input(payload: object) -> ReconcileSourceRequest:
    if not isinstance(payload, dict):
        raise _bad_request("input должен быть объектом")
    unknown = set(payload) - {
        "source_kind",
        "active_dedupe_keys",
        "state",
        "dedupe_prefix",
        "project_key",
    }
    if unknown:
        raise _bad_request(f"неизвестные поля input: {', '.join(sorted(unknown))}")
    source_kind = _nonempty_str(payload.get("source_kind"), "source_kind", 64)
    raw_keys = payload.get("active_dedupe_keys")
    if not isinstance(raw_keys, list) or len(raw_keys) > MAX_RECONCILE_KEYS:
        raise _bad_request(
            f"active_dedupe_keys должен быть списком до {MAX_RECONCILE_KEYS} ключей"
        )
    keys: set[str] = set()
    for index, item in enumerate(raw_keys):
        if not isinstance(item, str) or _KEY_PATTERN.fullmatch(item) is None:
            raise _bad_request(
                f"active_dedupe_keys[{index}] содержит недопустимые символы"
            )
        keys.add(item)
    raw_state = payload.get("state", CardState.ACTED.value)
    if raw_state not in (CardState.ACTED.value, CardState.DISMISSED.value):
        raise _bad_request("state должен быть acted или dismissed")
    raw_prefix = payload.get("dedupe_prefix")
    dedupe_prefix: str | None = None
    if raw_prefix is not None:
        if (
            not isinstance(raw_prefix, str)
            or _KEY_PATTERN.fullmatch(raw_prefix) is None
        ):
            raise _bad_request("dedupe_prefix содержит недопустимые символы")
        dedupe_prefix = raw_prefix
    return ReconcileSourceRequest(
        source_kind=source_kind,
        active_dedupe_keys=frozenset(keys),
        state=CardState(raw_state),
        dedupe_prefix=dedupe_prefix,
        project_key=(
            _nonempty_str(payload["project_key"], "project_key", 128)
            if "project_key" in payload
            else None
        ),
    )
