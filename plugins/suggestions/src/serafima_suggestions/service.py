"""Suggestion feed, presence computation, and feedback service."""

from __future__ import annotations

import hashlib
import re
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import cast

from serafima_plugin_api import CallContext, JsonObject
from serafima_plugin_sdk.citations import verify_groundedness
from serafima_plugin_sdk.sqlite_store import command_fingerprint

from serafima_suggestions.contracts import (
    MAX_ACTIVE_TASKS_RETURNED,
    FeedbackVerdict,
    PresenceState,
    SuggestionsConfig,
    TaskEventAction,
    validate_feed_input,
    validate_feedback_input,
    validate_feedback_list_input,
    validate_mutate_input,
    validate_publish_input,
    validate_quiet_input,
    validate_reconcile_source_input,
    validate_request_lookup_input,
    validate_resolve_dedupe_input,
    validate_task_input,
)
from serafima_suggestions.store import SuggestionsStore

RuleUpsertCaller = Callable[[JsonObject, CallContext | None], Awaitable[JsonObject]]
MemoryAppendCaller = Callable[[JsonObject, CallContext | None], Awaitable[JsonObject]]
_RULE_PROJECT_KEY_RE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}\Z")
_SYSTEM_RECORD_SOURCES = frozenset({"gitlab", "jira", "confluence"})


def _rule_project_key(raw: str | None) -> str | None:
    if not raw:
        return None
    candidate = raw.rsplit("/", 1)[-1].strip() if "/" in raw else raw.strip()
    if _RULE_PROJECT_KEY_RE.fullmatch(candidate):
        return candidate
    return None


class SuggestionsService:
    def __init__(
        self,
        config: SuggestionsConfig,
        store: SuggestionsStore,
        *,
        rule_upsert: RuleUpsertCaller | None = None,
        memory_append: MemoryAppendCaller | None = None,
    ) -> None:
        self._config = config
        self._store = store
        self._rule_upsert = rule_upsert
        self._memory_append = memory_append
        self._active_tasks: dict[str, JsonObject] = {}
        self._task_deadlines: dict[str, float] = {}

    def _prune_expired_tasks(self) -> None:
        now = time.monotonic()
        expired = [
            task_id
            for task_id, deadline in self._task_deadlines.items()
            if deadline <= now
        ]
        for task_id in expired:
            self._task_deadlines.pop(task_id, None)
            self._active_tasks.pop(task_id, None)

    def verify_card_groundedness(self, card: JsonObject) -> dict[str, object]:
        links = cast("list[JsonObject]", card.get("evidence_links") or [])
        allowed: list[str] = [
            str(card.get("dedupe_key") or ""),
            str(card.get("project_key") or ""),
            str(card.get("title") or ""),
        ]
        for link in links:
            if isinstance(link, dict) and link.get("url"):
                allowed.append(str(link["url"]))
        text = f"{card.get('summary', '')}\n{card.get('why_now', '')}".strip()
        report = verify_groundedness(text, allowed)
        return {
            "passed": report.passed,
            "grounded_ratio": report.grounded_ratio,
            "verified": list(report.verified),
            "ungrounded": list(report.ungrounded),
        }

    def publish(self, payload: JsonObject) -> JsonObject:
        request = validate_publish_input(payload)
        card, deduplicated = self._store.publish(request)
        return {"card": card, "deduplicated": deduplicated}

    async def record_publish_memory(
        self, card: JsonObject, context: CallContext | None
    ) -> None:
        if self._memory_append is None:
            return
        source_kind = str(card.get("source_kind") or "suggestion")
        dedupe_key = str(card.get("dedupe_key") or "unknown")
        revision_key = str(card.get("revision_key") or "rev")
        links = cast("list[JsonObject]", card.get("evidence_links") or [])
        source_uri = (
            str(links[0]["url"])
            if links and isinstance(links[0], dict) and links[0].get("url")
            else f"suggestions://{source_kind}/{dedupe_key}"
        )
        project_key = card.get("project_key")
        entity_refs: list[JsonObject] = []
        if isinstance(project_key, str) and project_key.strip():
            entity_refs.append(
                {
                    "type": "project",
                    "id": project_key.strip(),
                    "raw": project_key.strip(),
                }
            )
        idem = hashlib.sha256(
            f"suggestion|{dedupe_key}|{revision_key}".encode("utf-8")
        ).hexdigest()
        trust_tier = (
            "system_of_record" if source_kind in _SYSTEM_RECORD_SOURCES else "team_peer"
        )
        body = f"{card.get('title', '')}\n{card.get('summary', '')}\n{card.get('why_now', '')}".strip()
        if not body:
            return
        try:
            await self._memory_append(
                {
                    "unit_type": "observation",
                    "trust_tier": trust_tier,
                    "content_role": "artifact",
                    "source_system": source_kind,
                    "source_uri": source_uri,
                    "external_id": dedupe_key,
                    "idempotency_key": idem,
                    "supersedes_key": f"suggestion:{dedupe_key}",
                    "entity_refs": entity_refs,
                    "body_raw": body,
                },
                context,
            )
        except Exception:
            pass

    def update_task(self, payload: JsonObject) -> JsonObject:
        self._prune_expired_tasks()
        request = validate_task_input(payload)
        if request.action is TaskEventAction.START:
            task_id = cast(str, request.task_id)
            self._active_tasks[task_id] = {
                "task_id": task_id,
                "source_kind": cast(str, request.source_kind),
                "label": cast(str, request.label),
                "started_at": datetime.now(UTC).isoformat(),
            }
            self._task_deadlines[task_id] = (
                time.monotonic() + self._config.active_task_ttl_seconds
            )
        elif request.action is TaskEventAction.FINISH:
            task_id = cast(str, request.task_id)
            self._active_tasks.pop(task_id, None)
            self._task_deadlines.pop(task_id, None)
        elif request.action is TaskEventAction.SET_DEGRADED:
            self._store.set_degraded_reason(request.reason)
        else:
            self._store.set_degraded_reason(None)
        return self.feed({})

    def feed(self, payload: JsonObject) -> JsonObject:
        self._prune_expired_tasks()
        request = validate_feed_input(
            payload, default_limit=self._config.default_feed_limit
        )
        self._store.expire_stale()
        cards, total_open = self._store.open_cards(request.limit)
        active_tasks = sorted(
            self._active_tasks.values(),
            key=lambda item: cast(str, item["started_at"]),
            reverse=True,
        )[:MAX_ACTIVE_TASKS_RETURNED]
        quiet_until = self._store.get_quiet_until()
        now_iso = datetime.now(UTC).isoformat()
        is_quiet = quiet_until is not None and quiet_until > now_iso
        if not is_quiet and quiet_until is not None:
            quiet_until = None
        degraded_reason = self._store.get_degraded_reason()

        if degraded_reason is not None:
            presence = PresenceState.DEGRADED
        elif active_tasks:
            presence = PresenceState.WORKING
        elif total_open > 0 and not is_quiet:
            presence = PresenceState.ATTENTION
        else:
            presence = PresenceState.IDLE

        return {
            "presence_state": presence.value,
            "active_tasks": active_tasks,
            "cards": cards,
            "total_open": total_open,
            "quiet_until": quiet_until,
            "quiet_summary": (
                None if total_open > 0 else self._store.get_quiet_summary()
            ),
            "degraded_reason": degraded_reason,
        }

    def resolve_by_dedupe(self, payload: JsonObject) -> JsonObject:
        return self._store.resolve_by_dedupe(validate_resolve_dedupe_input(payload))

    def reconcile_source(self, payload: JsonObject) -> JsonObject:
        return self._store.reconcile_source(validate_reconcile_source_input(payload))

    def mutate(self, payload: JsonObject) -> JsonObject:
        return self._store.mutate(validate_mutate_input(payload))

    async def record_feedback(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        request = validate_feedback_input(payload)
        fp = command_fingerprint(
            "feedback", request.suggestion_id, request.verdict.value, request.note
        )
        if request.request_id is not None:
            cached = self._store.reserve_feedback_receipt(request.request_id, fp)
            if cached is not None:
                return cached
        try:
            card = self._store.get_card(request.suggestion_id)

            rule_candidate_id: str | None = None
            rule_candidate: JsonObject | None = None
            if request.note is not None and request.verdict in (
                FeedbackVerdict.NOISE,
                FeedbackVerdict.WRONG,
            ):
                project_key = _rule_project_key(
                    cast(str | None, card.get("project_key"))
                )
                rule_candidate = {
                    "scope_kind": "project" if project_key else "global",
                    "project_key": project_key,
                    "text": request.note,
                    "source": f"feedback:{request.suggestion_id}",
                    "enabled": False,
                }
                if self._rule_upsert is not None:
                    upsert_payload = {
                        **rule_candidate,
                        **(
                            {"request_id": f"fb-{request.request_id}"}
                            if request.request_id is not None
                            else {}
                        ),
                    }
                    if upsert_payload["project_key"] is None:
                        del upsert_payload["project_key"]
                    upserted = await self._rule_upsert(upsert_payload, context)
                    rule_candidate_id = cast(
                        str, cast(JsonObject, upserted["rule"])["rule_id"]
                    )

            saved = self._store.save_feedback(
                request_id=request.request_id,
                fingerprint=fp,
                suggestion_id=request.suggestion_id,
                dedupe_key=cast(str, card["dedupe_key"]),
                source_kind=cast(str, card["source_kind"]),
                verdict=request.verdict.value,
                note=request.note,
                rule_candidate_id=rule_candidate_id,
                rule_candidate=rule_candidate,
            )
            if request.note is not None and self._memory_append is not None:
                feedback_row = cast(JsonObject, saved["feedback"])
                fb_id = str(feedback_row["feedback_id"])
                try:
                    await self._memory_append(
                        {
                            "unit_type": "observation",
                            "trust_tier": "user_explicit",
                            "content_role": "human_user",
                            "source_system": "suggestions_feedback",
                            "source_uri": f"suggestions://feedback/{fb_id}",
                            "external_id": fb_id,
                            "body_raw": (
                                f"Feedback ({request.verdict.value}) on "
                                f"{card['dedupe_key']}: {request.note}"
                            ),
                        },
                        context,
                    )
                except Exception:
                    pass
            return saved
        except BaseException:
            if request.request_id is not None:
                self._store.clear_feedback_receipt(request.request_id, fp)
            raise

    def list_feedback(self, payload: JsonObject) -> JsonObject:
        limit = validate_feedback_list_input(payload)
        return {"items": self._store.list_feedback(limit)}

    def set_quiet(self, payload: JsonObject) -> JsonObject:
        request = validate_quiet_input(payload)
        return self._store.set_quiet(request.request_id, request.minutes)

    def lookup_request(self, payload: JsonObject) -> JsonObject:
        return self._store.lookup_request(validate_request_lookup_input(payload))
