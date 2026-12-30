"""Application logic for read-only CalDAV calendar and IMAP mail integration."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import cast

from serafima_plugin_api import CallContext, JsonObject, JsonValue, ServiceError
from serafima_plugin_sdk.clients.memory import MemoryEngineClient, MemoryLedgerClient
from serafima_plugin_sdk.contracts.memory import MEMORY_RECALL_TAG_PREFIX

from serafima_mail_calendar.caldav_client import (
    CalDavReader,
    CalendarEvent,
    format_utc_iso_z,
)
from serafima_mail_calendar.connection import ManagedMailCalendarConnectionStore
from serafima_mail_calendar.contracts import (
    MailCalendarConfig,
    parse_secret_slot,
    validate_events_list_input,
    validate_mail_read_input,
    validate_mail_search_input,
    validate_poll_input,
    validate_request_lookup_input,
    validate_status_input,
)
from serafima_mail_calendar.imap_client import ImapReader
from serafima_mail_calendar.store import MailCalendarStore

PluginCaller = Callable[[JsonObject, CallContext | None], Awaitable[JsonObject]]

_DEDUPE_UNSAFE_RE = re.compile(r"[^a-zA-Z0-9._:-]+")
_EMAIL_IN_TEXT_RE = re.compile(r"\b([a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,})\b")
_DOMAIN_IN_RULE_RE = re.compile(r"(?<!\S)@([a-zA-Z0-9.-]+\.[a-zA-Z]{2,})\b")
_RULE_LINE_RE = re.compile(
    r"(?i)^\s*(?:[-*]\s*)?"
    r"(important_sender|sender|important_keyword|keyword|subject_keyword|high_priority|urgent_keyword)"
    r"\s*[:=]\s*(.+?)\s*$"
)
_DEFAULT_HIGH_PRIORITY_MARKERS = (
    "urgent",
    "incident",
    "outage",
    "sev1",
    "p0",
    "срочно",
    "инцидент",
    "авария",
)
AUTH_FAILURE_CODES = frozenset(
    {
        "caldav_auth_failed",
        "caldav_access_denied",
        "imap_auth_failed",
    }
)


@dataclass(frozen=True, slots=True)
class RuntimeMailCalendarSettings:
    caldav_enabled: bool
    caldav_url: str | None
    caldav_username: str | None
    caldav_password: str | None = field(repr=False)
    imap_enabled: bool = False
    imap_host: str | None = None
    imap_port: int = 993
    imap_use_ssl: bool = True
    imap_username: str | None = None
    imap_password: str | None = field(repr=False, default=None)
    imap_folder: str = "INBOX"
    important_senders: tuple[str, ...] = ()
    meeting_lead_minutes: int = 30
    poll_interval_seconds: int = 0
    ca_file: str | None = None
    token_revision: str = "m1"
    settings_revision: str = "s1"

    @property
    def auth_revision(self) -> tuple[str, str]:
        return (self.token_revision, self.settings_revision)

    @property
    def caldav_configured(self) -> bool:
        return bool(
            self.caldav_enabled
            and self.caldav_url
            and self.caldav_username
            and self.caldav_password
        )

    @property
    def imap_configured(self) -> bool:
        return bool(
            self.imap_enabled
            and self.imap_host
            and self.imap_username
            and self.imap_password
        )


def _contains_recall_tag(*values: object) -> bool:
    for value in values:
        if isinstance(value, str) and MEMORY_RECALL_TAG_PREFIX in value.lower():
            return True
    return False


def _sanitize_text(text: str, max_chars: int) -> str:
    cleaned = text.replace("\u2014", "-").replace("\u2013", "-").strip()
    if len(cleaned) <= max_chars:
        return cleaned
    if max_chars <= 3:
        return cleaned[:max_chars]
    return f"{cleaned[: max_chars - 3].rstrip()}..."


def _calendar_dedupe_key(uid: str, start_iso: str) -> str:
    cleaned_uid = _DEDUPE_UNSAFE_RE.sub("-", uid.strip()).strip("-")
    if not cleaned_uid or not cleaned_uid[0].isalnum():
        cleaned_uid = f"evt-{cleaned_uid}" if cleaned_uid else "evt"
    max_uid_len = max(16, 255 - len("calendar:") - 1 - len(start_iso))
    if len(cleaned_uid) > max_uid_len:
        digest = hashlib.sha256(uid.encode("utf-8")).hexdigest()[:12]
        cleaned_uid = f"{cleaned_uid[: max_uid_len - 13]}-{digest}"
    return f"calendar:{cleaned_uid}:{start_iso}"


def _sender_matches(sender_email: str, patterns: tuple[str, ...]) -> str | None:
    addr = sender_email.strip().lower()
    if not addr or "@" not in addr:
        return None
    for rule in patterns:
        cleaned = rule.strip().lower()
        if not cleaned:
            continue
        if cleaned.startswith("@"):
            if addr.endswith(cleaned):
                return cleaned
        elif "@" in cleaned:
            if addr == cleaned:
                return cleaned
        else:
            if addr.endswith(f"@{cleaned}"):
                return cleaned
    return None


@dataclass(frozen=True, slots=True)
class ContextMailRules:
    senders: tuple[str, ...] = ()
    keywords: tuple[str, ...] = ()
    high_priority_keywords: tuple[str, ...] = ()


def _parse_context_mail_rules(resolved: JsonObject) -> ContextMailRules:
    blocks = resolved.get("blocks")
    if not isinstance(blocks, list):
        return ContextMailRules()
    senders: list[str] = []
    keywords: list[str] = []
    high_priority: list[str] = []
    seen_senders: set[str] = set()
    seen_keywords: set[str] = set()
    seen_hp: set[str] = set()

    def _add_sender(val: str) -> None:
        cleaned = val.strip().lower()
        if cleaned and cleaned not in seen_senders:
            seen_senders.add(cleaned)
            senders.append(cleaned)

    def _add_keyword(val: str) -> None:
        cleaned = val.strip().lower()
        if cleaned and cleaned not in seen_keywords:
            seen_keywords.add(cleaned)
            keywords.append(cleaned)

    def _add_hp(val: str) -> None:
        cleaned = val.strip().lower()
        if cleaned and cleaned not in seen_hp:
            seen_hp.add(cleaned)
            high_priority.append(cleaned)

    for block in blocks:
        if not isinstance(block, dict):
            continue
        text = block.get("text")
        if not isinstance(text, str) or not text.strip():
            continue
        for line in text.splitlines():
            rule_match = _RULE_LINE_RE.match(line)
            if rule_match is not None:
                kind = rule_match.group(1).lower()
                raw_vals = [
                    part.strip()
                    for part in rule_match.group(2).split(",")
                    if part.strip()
                ]
                for item in raw_vals:
                    if kind in ("important_sender", "sender"):
                        _add_sender(item)
                    elif kind in ("high_priority", "urgent_keyword"):
                        _add_hp(item)
                    else:
                        _add_keyword(item)
                continue
            for email_match in _EMAIL_IN_TEXT_RE.finditer(line):
                _add_sender(email_match.group(1))
            for dom_match in _DOMAIN_IN_RULE_RE.finditer(line):
                _add_sender(f"@{dom_match.group(1)}")

    return ContextMailRules(
        senders=tuple(senders),
        keywords=tuple(keywords),
        high_priority_keywords=tuple(high_priority),
    )


def _format_attendees_brief(event: CalendarEvent, limit: int = 4) -> str:
    labels: list[str] = []
    for person in event.attendees[:limit]:
        if person.name:
            labels.append(person.name)
        elif person.email:
            labels.append(person.email)
    if not labels:
        return ""
    suffix = (
        f" (+{len(event.attendees) - limit})" if len(event.attendees) > limit else ""
    )
    return ", ".join(labels) + suffix


class MailCalendarService:
    def __init__(
        self,
        config: MailCalendarConfig,
        caldav_client: CalDavReader,
        imap_client: ImapReader,
        store: MailCalendarStore,
        *,
        connection_store: ManagedMailCalendarConnectionStore | None = None,
        static_secret: str | None = None,
        on_config_changed: Callable[[], None] | None = None,
        suggestions_publish: PluginCaller | None = None,
        suggestions_task: PluginCaller | None = None,
        suggestions_reconcile: PluginCaller | None = None,
        company_context: PluginCaller | None = None,
        memory_ledger: MemoryLedgerClient | None = None,
        memory_engine: MemoryEngineClient | None = None,
        now_fn: Callable[[], datetime] | None = None,
    ) -> None:
        self._config = config
        self._caldav = caldav_client
        self._imap = imap_client
        self._store = store
        self._connection_store = connection_store
        self._static_secret = static_secret
        self._on_config_changed = on_config_changed
        self._suggestions_publish = suggestions_publish
        self._suggestions_task = suggestions_task
        self._suggestions_reconcile = suggestions_reconcile
        self._company_context = company_context
        self._memory_ledger = memory_ledger
        self._memory_engine = memory_engine
        self._now_fn = now_fn
        self._static_token_rev = 1
        self._caldav_auth_paused_rev: tuple[str, str] | None = None
        self._caldav_auth_paused_code: str | None = None
        self._imap_auth_paused_rev: tuple[str, str] | None = None
        self._imap_auth_paused_code: str | None = None

    def set_static_secret(self, secret: str | None) -> None:
        if secret == self._static_secret:
            return
        had_previous = (
            self._static_secret is not None
            or self._caldav_auth_paused_rev is not None
            or self._imap_auth_paused_rev is not None
        )
        self._static_secret = secret
        if had_previous:
            self._static_token_rev += 1
            self._caldav_auth_paused_rev = None
            self._caldav_auth_paused_code = None
            self._imap_auth_paused_rev = None
            self._imap_auth_paused_code = None
        if self._on_config_changed is not None:
            self._on_config_changed()

    def reconcile_auth_revision(self, revision: tuple[str, str]) -> None:
        if (
            self._caldav_auth_paused_rev is not None
            and self._caldav_auth_paused_rev != revision
        ):
            self._caldav_auth_paused_rev = None
            self._caldav_auth_paused_code = None
        if (
            self._imap_auth_paused_rev is not None
            and self._imap_auth_paused_rev != revision
        ):
            self._imap_auth_paused_rev = None
            self._imap_auth_paused_code = None

    def is_channel_auth_paused(self, channel: str, revision: tuple[str, str]) -> bool:
        self.reconcile_auth_revision(revision)
        paused_rev = (
            self._caldav_auth_paused_rev
            if channel == "caldav"
            else self._imap_auth_paused_rev
        )
        return paused_rev is not None and paused_rev == revision

    def _record_channel_auth_pause(
        self, channel: str, revision: tuple[str, str], error_code: str
    ) -> None:
        if channel == "caldav":
            self._caldav_auth_paused_rev = revision
            self._caldav_auth_paused_code = error_code
        else:
            self._imap_auth_paused_rev = revision
            self._imap_auth_paused_code = error_code

    def _clear_channel_auth_pause(self, channel: str) -> bool:
        if channel == "caldav":
            was_paused = self._caldav_auth_paused_rev is not None
            self._caldav_auth_paused_rev = None
            self._caldav_auth_paused_code = None
            return was_paused
        was_paused = self._imap_auth_paused_rev is not None
        self._imap_auth_paused_rev = None
        self._imap_auth_paused_code = None
        return was_paused

    def _now(self) -> datetime:
        return (
            self._now_fn().astimezone(UTC)
            if self._now_fn is not None
            else datetime.now(UTC)
        )

    def _sync_runtime(self) -> RuntimeMailCalendarSettings:
        if self._connection_store is not None:
            snap = self._connection_store.snapshot()
            runtime = RuntimeMailCalendarSettings(
                caldav_enabled=snap.caldav_enabled,
                caldav_url=snap.caldav_url,
                caldav_username=snap.caldav_username,
                caldav_password=snap.caldav_password,
                imap_enabled=snap.imap_enabled,
                imap_host=snap.imap_host,
                imap_port=snap.imap_port,
                imap_use_ssl=snap.imap_use_ssl,
                imap_username=snap.imap_username,
                imap_password=snap.imap_password,
                imap_folder=snap.imap_folder,
                important_senders=snap.important_senders,
                meeting_lead_minutes=snap.meeting_lead_minutes,
                poll_interval_seconds=snap.poll_interval_seconds,
                ca_file=snap.ca_file,
                token_revision=snap.token_revision,
                settings_revision=snap.settings_revision,
            )
        else:
            caldav_pw, imap_pw = parse_secret_slot(self._static_secret)
            runtime = RuntimeMailCalendarSettings(
                caldav_enabled=self._config.caldav_enabled,
                caldav_url=self._config.caldav_url,
                caldav_username=self._config.caldav_username,
                caldav_password=caldav_pw,
                imap_enabled=self._config.imap_enabled,
                imap_host=self._config.imap_host,
                imap_port=self._config.imap_port,
                imap_use_ssl=self._config.imap_use_ssl,
                imap_username=self._config.imap_username,
                imap_password=imap_pw,
                imap_folder=self._config.imap_folder,
                important_senders=self._config.important_senders,
                meeting_lead_minutes=self._config.meeting_lead_minutes,
                poll_interval_seconds=self._config.poll_interval_seconds,
                ca_file=self._config.ca_file,
                token_revision=f"m{self._static_token_rev}",
                settings_revision="s1",
            )

        self.reconcile_auth_revision(runtime.auth_revision)
        self._caldav.configure_runtime(
            caldav_url=runtime.caldav_url,
            username=runtime.caldav_username,
            password=runtime.caldav_password,
            ca_file=runtime.ca_file,
        )
        self._imap.configure_runtime(
            host=runtime.imap_host,
            port=runtime.imap_port,
            use_ssl=runtime.imap_use_ssl,
            username=runtime.imap_username,
            password=runtime.imap_password,
            default_folder=runtime.imap_folder,
            ca_file=runtime.ca_file,
        )
        return runtime

    async def _query_meeting_memory(
        self, event: CalendarEvent, context: CallContext | None
    ) -> list[str]:
        if self._memory_engine is None:
            return []
        query_parts = [event.summary]
        entity_hints: list[str] = []
        seen_hints: set[str] = set()
        people = list(event.attendees)
        if event.organizer is not None:
            people.append(event.organizer)
        for person in people:
            if person.name:
                query_parts.append(person.name)
            if person.email:
                query_parts.append(person.email)
                hint = f"person:{person.email.lower()}"
                if " " not in hint and hint not in seen_hints and len(entity_hints) < 8:
                    seen_hints.add(hint)
                    entity_hints.append(hint)
        query_text = _sanitize_text(" ".join(query_parts), 400)
        if not query_text:
            return []
        try:
            pack = await self._memory_engine.query(
                {
                    "query_text": query_text,
                    "token_budget": 400,
                    "entity_hints": cast("list[JsonValue]", entity_hints),
                    "min_trust_tier": "team_peer",
                    "include_conflicts": False,
                },
                context,
            )
        except Exception:
            return []
        items = pack.get("items")
        if not isinstance(items, list):
            return []
        snippets: list[str] = []
        for item in items[:2]:
            if not isinstance(item, dict):
                continue
            text = item.get("text")
            if isinstance(text, str) and text.strip():
                snippets.append(_sanitize_text(text, 180))
        return snippets

    async def _resolve_mail_context_rules(
        self, folder: str, context: CallContext | None
    ) -> ContextMailRules:
        if self._company_context is None:
            return ContextMailRules()
        try:
            resolved = await self._company_context(
                {
                    "scope": {
                        "task_kind": "mail_triage",
                        "source_refs": ["imap", folder],
                    },
                    "query": "important mail senders keywords",
                    "max_chars": 4000,
                },
                context,
            )
        except Exception:
            return ContextMailRules()
        return _parse_context_mail_rules(resolved)

    def _mail_memory(
        self,
        *,
        runtime: RuntimeMailCalendarSettings,
        message: JsonObject,
        matched_reason: str,
    ) -> JsonObject | None:
        if self._memory_ledger is None:
            return None
        uid = str(message.get("uid") or "").strip()
        folder = str(message.get("folder") or runtime.imap_folder).strip()
        subject = str(message.get("subject") or "").strip()
        from_hdr = str(message.get("from") or "").strip()
        from_email = str(message.get("from_email") or "").strip().lower()
        date_str = str(message.get("date") or "").strip()
        message_id = str(message.get("message_id") or "").strip()
        body = str(message.get("body") or "").strip()

        if _contains_recall_tag(subject, from_hdr, body):
            return None

        host = runtime.imap_host or "imap"
        snippet = _sanitize_text(body, 1400)
        summary_lines = [
            f"Письмо от {from_hdr or from_email or 'неизвестного отправителя'}",
            f"Тема: {_sanitize_text(subject or '(без темы)', 240)}",
        ]
        if date_str:
            summary_lines.append(f"Дата: {date_str}")
        if snippet:
            summary_lines.append(snippet)
        body_raw = _sanitize_text("\n".join(summary_lines), 2400)
        if not body_raw:
            return None

        mailbox_ref = str(message["mailbox_ref"])
        idem_seed = f"imap:{mailbox_ref}:{uid}:{message_id or subject}"
        idem = hashlib.sha256(idem_seed.encode("utf-8")).hexdigest()
        entity_refs: list[JsonObject] = []
        if from_email:
            entity_refs.append(
                {
                    "type": "person",
                    "id": from_email,
                    "raw": _sanitize_text(from_hdr or from_email, 256),
                }
            )
        payload: JsonObject = {
            "unit_type": "observation",
            "trust_tier": "team_peer",
            "content_role": "human_peer",
            "source_system": "imap",
            "source_uri": f"imap://{host}/{folder}/{uid}?mailbox_ref={mailbox_ref}",
            "external_id": f"imap:{mailbox_ref}:{uid}",
            "idempotency_key": idem,
            "entity_refs": cast("list[JsonValue]", entity_refs),
            "provenance": {
                "source": "imap",
                "kind": "important_mail",
                "folder": folder,
                "uid": uid,
                "sender": from_email or from_hdr,
                "matched_by": matched_reason,
            },
            "body_raw": body_raw,
        }
        if from_email:
            payload["author_id"] = from_email
        return payload

    async def _deliver_pending_mail(
        self, mailbox_ref: str, context: CallContext | None
    ) -> tuple[int, int]:
        recorded = published = 0
        for delivery in self._store.pending_deliveries(mailbox_ref):
            try:
                if delivery.kind == "memory" and self._memory_ledger is not None:
                    await self._memory_ledger.append(delivery.payload, context)
                    recorded += 1
                elif delivery.kind == "card" and self._suggestions_publish is not None:
                    await self._suggestions_publish(delivery.payload, context)
                    published += 1
            except Exception as exc:
                raise ServiceError(
                    "mail_delivery_failed",
                    "Не удалось доставить сохранённое письмо",
                    {},
                ) from exc
            self._store.acknowledge(delivery)
        return recorded, published

    async def list_events(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        hours_ahead, limit, include_memory = validate_events_list_input(payload)
        runtime = self._sync_runtime()
        if not runtime.caldav_enabled:
            raise ServiceError(
                "caldav_disabled", "CalDAV календарь отключён в настройках", {}
            )
        now = self._now()
        window_end = now + timedelta(hours=hours_ahead)
        events = await self._caldav.list_events(now, window_end)
        sliced = events[:limit]
        out_events: list[JsonObject] = []
        for idx, event in enumerate(sliced):
            entry = event.to_json()
            if include_memory and self._memory_engine is not None and idx < 5:
                snippets = await self._query_meeting_memory(event, context)
                entry["memory_context"] = cast("list[JsonValue]", snippets)
                if snippets:
                    entry["memory_summary"] = _sanitize_text(" | ".join(snippets), 300)
            out_events.append(entry)
        return {
            "events": cast("list[JsonValue]", out_events),
            "window_start": format_utc_iso_z(now),
            "window_end": format_utc_iso_z(window_end),
            "count": len(out_events),
        }

    async def mail_search(self, payload: JsonObject) -> JsonObject:
        parsed = validate_mail_search_input(payload)
        runtime = self._sync_runtime()
        if not runtime.imap_enabled:
            raise ServiceError("imap_disabled", "IMAP почта отключена в настройках", {})
        folder = parsed.folder or runtime.imap_folder
        page = await self._imap.search(
            query=parsed.query,
            sender=parsed.sender,
            unseen_only=parsed.unseen_only,
            folder=folder,
            limit=parsed.limit,
        )
        return {
            "folder": folder,
            "messages": [item.to_json() for item in page.items],
            "count": len(page.items),
            "truncated": page.truncated,
        }

    async def mail_read(self, payload: JsonObject) -> JsonObject:
        parsed = validate_mail_read_input(payload)
        runtime = self._sync_runtime()
        if not runtime.imap_enabled:
            raise ServiceError("imap_disabled", "IMAP почта отключена в настройках", {})
        folder = parsed.folder or runtime.imap_folder
        if parsed.mailbox_ref is None:
            raise ServiceError(
                "imap_unbound_uid",
                "Старая ссылка на письмо без привязки к ящику. Найди письмо заново через mail_search.",
                {},
            )
        return await self._imap.read_message(
            parsed.uid,
            expected_mailbox_ref=parsed.mailbox_ref,
            folder=folder,
            max_chars=parsed.max_chars,
        )

    async def check_connection(self, payload: JsonObject) -> JsonObject:
        validate_status_input(payload)
        runtime = self._sync_runtime()
        any_pause_cleared = False

        caldav_result: JsonObject
        if not runtime.caldav_enabled:
            caldav_result = {"enabled": False, "status": "disabled"}
        else:
            try:
                caldav_result = await self._caldav.check_connection()
                if self._clear_channel_auth_pause("caldav"):
                    any_pause_cleared = True
            except ServiceError as exc:
                if exc.code in AUTH_FAILURE_CODES:
                    self._record_channel_auth_pause(
                        "caldav", runtime.auth_revision, exc.code
                    )
                caldav_result = {
                    "enabled": True,
                    "ok": False,
                    "status": "error",
                    "error_code": exc.code,
                    "error": exc.message,
                }

        imap_result: JsonObject
        if not runtime.imap_enabled:
            imap_result = {"enabled": False, "status": "disabled"}
        else:
            try:
                imap_result = await self._imap.check_connection(runtime.imap_folder)
                if self._clear_channel_auth_pause("imap"):
                    any_pause_cleared = True
            except ServiceError as exc:
                if exc.code in AUTH_FAILURE_CODES:
                    self._record_channel_auth_pause(
                        "imap", runtime.auth_revision, exc.code
                    )
                imap_result = {
                    "enabled": True,
                    "ok": False,
                    "status": "error",
                    "error_code": exc.code,
                    "error": exc.message,
                }

        if any_pause_cleared and self._on_config_changed is not None:
            self._on_config_changed()

        enabled_checks = [
            entry
            for entry in (caldav_result, imap_result)
            if entry.get("enabled") is True
        ]
        overall_ok = bool(enabled_checks) and all(
            entry.get("ok") is True for entry in enabled_checks
        )
        return {
            "ok": overall_ok,
            "caldav": caldav_result,
            "imap": imap_result,
        }

    def connection_status(self, payload: JsonObject) -> JsonObject:
        validate_status_input(payload)
        if self._connection_store is not None:
            return self._connection_store.public_status()
        runtime = self._sync_runtime()
        return {
            "managed": False,
            "configured": runtime.caldav_configured or runtime.imap_configured,
            "caldav_configured": runtime.caldav_configured,
            "imap_configured": runtime.imap_configured,
            "token_configured": self._static_secret is not None,
            "caldav_password_configured": runtime.caldav_password is not None,
            "imap_password_configured": runtime.imap_password is not None,
            "caldav_enabled": runtime.caldav_enabled,
            "caldav_url": runtime.caldav_url,
            "caldav_username": runtime.caldav_username,
            "imap_enabled": runtime.imap_enabled,
            "imap_host": runtime.imap_host,
            "imap_port": runtime.imap_port,
            "imap_use_ssl": runtime.imap_use_ssl,
            "imap_username": runtime.imap_username,
            "imap_folder": runtime.imap_folder,
            "important_senders": list(runtime.important_senders),
            "meeting_lead_minutes": runtime.meeting_lead_minutes,
            "poll_interval_seconds": runtime.poll_interval_seconds,
            "ca_file": runtime.ca_file,
            "token_revision": runtime.token_revision,
            "settings_revision": runtime.settings_revision,
        }

    def update_settings(self, payload: JsonObject) -> JsonObject:
        if self._connection_store is None:
            raise ServiceError(
                "unsupported",
                "Динамическая настройка почты и календаря не включена",
                {},
            )
        receipt = self._connection_store.update_settings(payload)
        if receipt.get("changed") is True:
            self._sync_runtime()
            if self._on_config_changed is not None:
                self._on_config_changed()
        return receipt

    def lookup_settings_request(self, payload: JsonObject) -> JsonObject:
        request_id = validate_request_lookup_input(payload)
        if self._connection_store is None:
            return {"status": "not_recorded"}
        return self._connection_store.settings_request(request_id)

    def lookup_request(self, payload: JsonObject) -> JsonObject:
        request_id = validate_request_lookup_input(payload)
        poll_cached = self._store.lookup_receipt(f"poll:{request_id}")
        if poll_cached["found"]:
            return poll_cached
        return self._store.lookup_receipt(request_id)

    def status(self, payload: JsonObject) -> JsonObject:
        validate_status_input(payload)
        runtime = self._sync_runtime()
        meta = self._store.get_status_meta()
        caldav_auth_paused = self.is_channel_auth_paused(
            "caldav", runtime.auth_revision
        )
        imap_auth_paused = self.is_channel_auth_paused("imap", runtime.auth_revision)
        return {
            "caldav_enabled": runtime.caldav_enabled,
            "caldav_configured": runtime.caldav_configured,
            "caldav_url": runtime.caldav_url,
            "imap_enabled": runtime.imap_enabled,
            "imap_configured": runtime.imap_configured,
            "imap_host": runtime.imap_host,
            "imap_folder": runtime.imap_folder,
            "meeting_lead_minutes": runtime.meeting_lead_minutes,
            "poll_interval_seconds": runtime.poll_interval_seconds,
            "auth_paused": caldav_auth_paused or imap_auth_paused,
            "caldav_auth_paused": caldav_auth_paused,
            "imap_auth_paused": imap_auth_paused,
            **meta,
        }

    async def _notify_task(self, action: str, context: CallContext | None) -> None:
        if self._suggestions_task is None:
            return
        payload: JsonObject = (
            {
                "action": "start",
                "task_id": "mail-calendar-poll",
                "source_kind": "calendar",
                "label": "Проверяю календарь и почту",
            }
            if action == "start"
            else {"action": "finish", "task_id": "mail-calendar-poll"}
        )
        try:
            await self._suggestions_task(payload, context)
        except Exception:
            pass

    async def _poll_calendar(
        self,
        runtime: RuntimeMailCalendarSettings,
        now: datetime,
        context: CallContext | None,
    ) -> tuple[int, int, int | None]:
        lead_end = now + timedelta(minutes=runtime.meeting_lead_minutes)
        events = await self._caldav.list_events(now, lead_end)
        upcoming = [ev for ev in events if now <= ev.start <= lead_end]
        truncated = len(upcoming) > self._config.max_events_per_poll
        upcoming = upcoming[: self._config.max_events_per_poll]
        published = 0
        active_dedupe_keys: list[str] = []

        for event in upcoming:
            start_iso = format_utc_iso_z(event.start)
            meeting_key = f"{event.uid}:{start_iso}"
            dedupe_key = _calendar_dedupe_key(event.uid, start_iso)
            active_dedupe_keys.append(dedupe_key)

            minutes_left = max(0, int((event.start - now).total_seconds() // 60))
            urgency = "urgent" if minutes_left <= 15 else "normal"
            revision_source = json.dumps(
                [event.to_json(), urgency], sort_keys=True, ensure_ascii=False
            )
            rev_digest = hashlib.sha256(revision_source.encode()).hexdigest()[:24]
            if self._store.is_meeting_alerted(meeting_key, rev_digest):
                continue
            memory_snippets = await self._query_meeting_memory(event, context)

            attendees_text = _format_attendees_brief(event)
            summary_parts = [
                f"Начало в {event.start.strftime('%H:%M')} UTC - {event.end.strftime('%H:%M')} UTC."
            ]
            if attendees_text:
                summary_parts.append(f"Участники: {attendees_text}.")
            if event.location:
                summary_parts.append(f"Место: {event.location}.")
            if memory_snippets:
                summary_parts.append(f"Контекст: {' | '.join(memory_snippets)}")
            summary_text = _sanitize_text(" ".join(summary_parts), 500)

            title_prefix = (
                "Встреча сейчас"
                if minutes_left == 0
                else f"Встреча через {minutes_left} мин"
            )
            title = _sanitize_text(f"{title_prefix}: {event.summary}", 80)
            why_now = _sanitize_text(
                f"Начало в {event.start.strftime('%H:%M')} UTC (через {minutes_left} мин)",
                200,
            )
            expires_dt = (
                event.end
                if event.end > event.start
                else event.start + timedelta(minutes=30)
            )
            evidence_links: list[JsonObject] = (
                [{"label": "Календарь", "url": runtime.caldav_url}]
                if runtime.caldav_url
                else []
            )
            card_payload: JsonObject = {
                "dedupe_key": dedupe_key,
                "revision_key": f"rev-{rev_digest}",
                "source_kind": "calendar",
                "meeting": {
                    "starts_at": start_iso,
                    "attendees": [
                        label[:128]
                        for person in event.attendees[:32]
                        if (label := (person.name or person.email or "").strip())
                    ],
                },
                "urgency": urgency,
                "title": title,
                "summary": summary_text,
                "why_now": why_now,
                "expires_at": expires_dt.astimezone(UTC).isoformat(),
                "evidence_links": cast("list[JsonValue]", evidence_links),
                "actions": [
                    {
                        "kind": "prefill_prompt",
                        "label": "Подготовиться к встрече",
                        "prompt": _sanitize_text(
                            f"Подготовь краткий бриф к встрече {event.start:%d.%m.%Y в %H:%M} UTC «{event.summary}».",
                            512,
                        ),
                    }
                ],
                "update_quiet_summary": False,
            }
            if self._suggestions_publish is not None:
                try:
                    await self._suggestions_publish(card_payload, context)
                    published += 1
                    self._store.mark_meeting_alerted(
                        meeting_key, dedupe_key, rev_digest
                    )
                except Exception:
                    pass
            else:
                self._store.mark_meeting_alerted(meeting_key, dedupe_key, rev_digest)

        reconciled: int | None = None
        if self._suggestions_reconcile is not None and not truncated:
            try:
                rec_out = await self._suggestions_reconcile(
                    {
                        "source_kind": "calendar",
                        "active_dedupe_keys": cast(
                            "list[JsonValue]", active_dedupe_keys
                        ),
                        "state": "acted",
                    },
                    context,
                )
                reconciled = int(cast(int, rec_out.get("closed") or 0))
                closed_keys = rec_out.get("closed_keys")
                if isinstance(closed_keys, list):
                    self._store.forget_closed_meetings(
                        [key for key in closed_keys if isinstance(key, str)]
                    )
            except Exception:
                reconciled = 0

        return len(upcoming), published, reconciled

    async def _poll_imap(
        self,
        runtime: RuntimeMailCalendarSettings,
        context: CallContext | None,
    ) -> tuple[int, int, int]:
        folder = runtime.imap_folder
        context_rules = await self._resolve_mail_context_rules(folder, context)
        combined_senders = tuple(
            dict.fromkeys([*runtime.important_senders, *context_rules.senders])
        )
        high_priority_terms = tuple(
            dict.fromkeys(
                [*_DEFAULT_HIGH_PRIORITY_MARKERS, *context_rules.high_priority_keywords]
            )
        )

        page = await self._imap.search(
            unseen_only=True,
            folder=folder,
            limit=self._config.max_mail_per_poll,
            scan_cursor=self._store.scan_cursor() or ("", 0),
        )
        unseen = page.items
        mailbox_ref = page.mailbox_ref
        recorded, published_quiet = await self._deliver_pending_mail(
            mailbox_ref, context
        )

        for header in unseen:
            if self._store.is_mail_seen(header.mailbox_ref, header.uid):
                self._store.advance_scan(header.mailbox_ref, header.uid)
                continue

            matched_reason: str | None = None
            sender_hit = _sender_matches(header.sender_email, combined_senders)
            if sender_hit is not None:
                matched_reason = f"sender:{sender_hit}"
            else:
                subj_lower = header.subject.lower()
                for kw in context_rules.keywords:
                    if kw in subj_lower:
                        matched_reason = f"keyword:{kw}"
                        break

            if matched_reason is None:
                self._store.advance_scan(header.mailbox_ref, header.uid)
                continue

            message = await self._imap.read_message(
                header.uid,
                expected_mailbox_ref=header.mailbox_ref,
                folder=folder,
                max_chars=min(2000, self._config.max_mail_body_chars),
            )
            memory = self._mail_memory(
                runtime=runtime,
                message=message,
                matched_reason=matched_reason,
            )
            card_payload: JsonObject | None = None

            subj_lower = header.subject.lower()
            is_high_priority = any(
                term in subj_lower for term in context_rules.high_priority_keywords
            ) or (
                matched_reason.startswith("sender:")
                and any(term in subj_lower for term in high_priority_terms)
            )
            urgency = "normal" if is_high_priority else "silent_status"
            if self._suggestions_publish is not None:
                dedupe_key = f"mail:{header.mailbox_ref}:{header.uid}"
                rev_digest = hashlib.sha256(
                    f"{folder}:{header.uid}:{header.subject}:{urgency}".encode("utf-8")
                ).hexdigest()[:24]
                sender_label = header.sender or header.sender_email or "почта"
                card_payload = {
                    "dedupe_key": dedupe_key,
                    "revision_key": f"rev-{rev_digest}",
                    "source_kind": "mail",
                    "urgency": urgency,
                    "title": _sanitize_text(
                        f"Письмо: {header.subject or '(без темы)'}", 80
                    ),
                    "summary": _sanitize_text(
                        f"От {sender_label}. {_sanitize_text(str(message.get('body') or ''), 320)}",
                        500,
                    ),
                    "why_now": _sanitize_text(
                        f"Важное непрочитанное письмо ({matched_reason})", 200
                    ),
                    "evidence_links": [],
                    "actions": [
                        {
                            "kind": "prefill_prompt",
                            "label": "Разобрать письмо",
                            "prompt": _sanitize_text(
                                f"Прочитай письмо UID {header.uid} из папки {folder} (mailbox_ref {header.mailbox_ref}) и кратко резюмируй.",
                                512,
                            ),
                        }
                    ],
                    "update_quiet_summary": urgency == "silent_status",
                }
            self._store.stage_mail(
                header.mailbox_ref, header.uid, memory=memory, card=card_payload
            )
            self._store.advance_scan(header.mailbox_ref, header.uid)

        new_recorded, new_published = await self._deliver_pending_mail(
            mailbox_ref, context
        )
        recorded += new_recorded
        published_quiet += new_published
        return len(unseen), recorded, published_quiet

    async def poll_once(
        self,
        payload: JsonObject,
        context: CallContext | None,
        *,
        respect_auth_pause: bool = False,
    ) -> JsonObject:
        request_id = validate_poll_input(payload)
        poll_key = f"poll:{request_id}" if request_id is not None else None
        if poll_key is not None:
            cached = self._store.lookup_receipt(poll_key)
            if cached["found"]:
                return cast(JsonObject, cached["receipt"])

        runtime = self._sync_runtime()
        now = self._now()
        auth_rev = runtime.auth_revision

        caldav_paused = respect_auth_pause and self.is_channel_auth_paused(
            "caldav", auth_rev
        )
        imap_paused = respect_auth_pause and self.is_channel_auth_paused(
            "imap", auth_rev
        )
        run_caldav = runtime.caldav_configured and not caldav_paused
        run_imap = runtime.imap_configured and not imap_paused

        cal_events = 0
        cal_published = 0
        cal_reconciled: int | None = None
        mail_checked = 0
        mail_recorded = 0
        mail_published = 0
        caldav_error: str | None = (
            self._caldav_auth_paused_code if caldav_paused else None
        )
        imap_error: str | None = self._imap_auth_paused_code if imap_paused else None
        caldav_succeeded = False
        any_pause_cleared = False

        await self._notify_task("start", context)
        try:
            if run_caldav:
                try:
                    cal_events, cal_published, cal_reconciled = (
                        await self._poll_calendar(runtime, now, context)
                    )
                    caldav_succeeded = True
                    if self._clear_channel_auth_pause("caldav"):
                        any_pause_cleared = True
                except ServiceError as exc:
                    caldav_error = exc.code
                    if exc.code in AUTH_FAILURE_CODES:
                        self._record_channel_auth_pause("caldav", auth_rev, exc.code)
                    if not run_imap:
                        self._store.record_poll(
                            calendar_events=0,
                            calendar_published=0,
                            mail_checked=0,
                            mail_recorded=0,
                            error=exc.code,
                            caldav_error=exc.code,
                            imap_error=imap_error,
                        )
                        raise

            if run_imap:
                try:
                    mail_checked, mail_recorded, mail_published = await self._poll_imap(
                        runtime, context
                    )
                    if self._clear_channel_auth_pause("imap"):
                        any_pause_cleared = True
                except ServiceError as exc:
                    imap_error = exc.code
                    if exc.code in AUTH_FAILURE_CODES:
                        self._record_channel_auth_pause("imap", auth_rev, exc.code)
                    if not caldav_succeeded:
                        self._store.record_poll(
                            calendar_events=cal_events,
                            calendar_published=cal_published,
                            mail_checked=0,
                            mail_recorded=0,
                            error=exc.code,
                            caldav_error=caldav_error,
                            imap_error=exc.code,
                        )
                        raise

            if any_pause_cleared and self._on_config_changed is not None:
                self._on_config_changed()

            overall_error = caldav_error or imap_error
            result: JsonObject = {
                "calendar_events": cal_events,
                "calendar_published": cal_published,
                "mail_checked": mail_checked,
                "mail_recorded": mail_recorded,
                "mail_published": mail_published,
                "imap_skipped": not runtime.imap_enabled or imap_paused,
                "caldav_skipped": not runtime.caldav_enabled or caldav_paused,
                **(
                    {"calendar_reconciled": cal_reconciled}
                    if cal_reconciled is not None
                    else {}
                ),
                **({"caldav_error": caldav_error} if caldav_error else {}),
                **({"imap_error": imap_error} if imap_error else {}),
            }
            self._store.record_poll(
                calendar_events=cal_events,
                calendar_published=cal_published,
                mail_checked=mail_checked,
                mail_recorded=mail_recorded,
                error=overall_error,
                caldav_error=caldav_error,
                imap_error=imap_error,
            )
            if poll_key is not None:
                self._store.save_receipt(poll_key, result)
            return result
        finally:
            await self._notify_task("finish", context)
