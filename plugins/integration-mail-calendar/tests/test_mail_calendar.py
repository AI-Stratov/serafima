"""Unit and contract tests for serafima-integration-mail-calendar."""

from __future__ import annotations

import asyncio
import dataclasses
import imaplib
import json
import re
import sqlite3
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Literal, cast

import httpx
import pytest
from serafima_plugin_api import (
    CallContext,
    ConfigError,
    JsonObject,
    PackageIdentity,
    ServiceError,
)
from serafima_plugin_sdk.clients.memory import MemoryEngineClient, MemoryLedgerClient
from serafima_plugin_sdk.connection_store import TokenOnlyConnectionStore
from serafima_plugin_sdk.contracts.memory import (
    validate_memory_append_input,
    validate_memory_query_input,
)
from serafima_plugin_sdk.credential_v2 import (
    MUTATE,
    RECEIPT,
    CredentialDescriptor,
    CredentialV2,
    TokenStoreCredentialAdapter,
)

from serafima_mail_calendar.caldav_client import (
    CalDavClient,
    parse_icalendar_events,
)
from serafima_mail_calendar.connection import (
    CONNECTION_DB_FILENAME,
    CREDENTIAL_ID,
    CREDENTIAL_INSTANCE_ID,
    TOKEN_PREFIX,
    ManagedMailCalendarConnectionStore,
)
from serafima_mail_calendar.contracts import (
    parse_config,
    parse_secret_slot,
)
from serafima_mail_calendar.imap_client import (
    ImapReadOnlyClient,
    _assert_readonly_fetch_spec,
)
from serafima_mail_calendar import plugin as plugin_mod
from serafima_mail_calendar.plugin import (
    create,
    create_assistant,
    create_assistant_with_context,
    create_assistant_with_context_and_memory,
    create_assistant_with_memory,
)
from serafima_mail_calendar.service import MailCalendarService
from serafima_mail_calendar.store import MailCalendarStore

OWNER = PackageIdentity(
    "serafima-integration-mail-calendar",
    "0.1.0",
    "serafima_mail_calendar",
    "editable",
    "e" * 64,
    None,
)

_SUGGESTION_KEY_RE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._:-]{0,255}\Z")


def _make_env(tmp_path: Path, calls: dict[str, Any] | None = None) -> SimpleNamespace:
    handlers = calls or {}

    async def _call(
        alias: str, payload: dict[str, Any], context: CallContext | None
    ) -> dict[str, Any]:
        fn = handlers[alias]
        return await fn(payload, context)

    return SimpleNamespace(
        state_dir=tmp_path / "state",
        artifact=OWNER,
        call=_call,
    )


def _caldav_multistatus(*ics_blocks: str) -> str:
    responses = "".join(
        (
            "<d:response>"
            f"<d:href>/SOGo/dav/user@example.org/Calendar/personal/ev{idx}.ics</d:href>"
            "<d:propstat><d:prop>"
            f'<d:getetag>"etag-{idx}"</d:getetag>'
            f"<c:calendar-data>{ics}</c:calendar-data>"
            "</d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat>"
            "</d:response>"
        )
        for idx, ics in enumerate(ics_blocks, 1)
    )
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<d:multistatus xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">'
        f"{responses}"
        "</d:multistatus>"
    )


class SpyImapConnection:
    """Fake imaplib.IMAP4 spy that strictly enforces and records read-only usage."""

    def __init__(self, messages: dict[str, dict[str, Any]]) -> None:
        self.messages = messages
        self.logged_in: tuple[str, str] | None = None
        self.select_calls: list[tuple[str, bool]] = []
        self.uid_calls: list[tuple[str, tuple[Any, ...]]] = []
        self.forbidden_calls: list[str] = []
        self.logged_out = False

    def login(self, username: str, password: str) -> tuple[str, list[bytes]]:
        self.logged_in = (username, password)
        return "OK", [b"LOGIN completed"]

    def select(
        self, mailbox: str = "INBOX", readonly: bool = False
    ) -> tuple[str, list[bytes]]:
        self.select_calls.append((mailbox, readonly))
        if not readonly:
            self.forbidden_calls.append(f"select({mailbox}, readonly=False)")
            raise AssertionError("select(readonly=False) MUST NEVER be called")
        return "OK", [str(len(self.messages)).encode("ascii")]

    def response(self, code: str) -> tuple[str, list[bytes]]:
        assert code == "UIDVALIDITY"
        return code, [b"1"]

    def store(self, *args: Any, **kwargs: Any) -> Any:
        self.forbidden_calls.append("store")
        raise AssertionError("IMAP STORE MUST NEVER be called")

    def expunge(self, *args: Any, **kwargs: Any) -> Any:
        self.forbidden_calls.append("expunge")
        raise AssertionError("IMAP EXPUNGE MUST NEVER be called")

    def append(self, *args: Any, **kwargs: Any) -> Any:
        self.forbidden_calls.append("append")
        raise AssertionError("IMAP APPEND MUST NEVER be called")

    def delete(self, *args: Any, **kwargs: Any) -> Any:
        self.forbidden_calls.append("delete")
        raise AssertionError("IMAP DELETE MUST NEVER be called")

    def uid(self, command: str, *args: Any) -> tuple[str, list[Any]]:
        cmd = command.upper()
        self.uid_calls.append((cmd, args))
        if cmd not in ("SEARCH", "FETCH"):
            self.forbidden_calls.append(f"uid:{cmd}")
            raise AssertionError(f"Forbidden IMAP UID command: {cmd}")
        if cmd == "SEARCH":
            criterion = " ".join(str(part) for part in args if part is not None).upper()
            matched: list[str] = []
            for uid, entry in self.messages.items():
                flags = cast(set[str], entry["flags"])
                if "UNSEEN" in criterion and "\\Seen" in flags:
                    continue
                matched.append(uid)
            return "OK", [" ".join(matched).encode("ascii")]

        uid_set = str(args[0])
        spec = str(args[1])
        spec_upper = spec.upper()
        if "RFC822" in spec_upper or re.search(r"BODY(?!\.PEEK)\[", spec_upper):
            self.forbidden_calls.append(f"fetch:{spec}")
            raise AssertionError(f"Non-PEEK FETCH is forbidden: {spec}")
        rows: list[Any] = []
        for uid in uid_set.split(","):
            msg_entry = self.messages.get(uid)
            if msg_entry is None:
                continue
            flags_str = " ".join(sorted(cast(set[str], msg_entry["flags"])))
            meta = f"1 (UID {uid} FLAGS ({flags_str}) {spec} {{10}})".encode("ascii")
            raw_bytes: bytes = (
                msg_entry["headers"]
                if "HEADER.FIELDS" in spec_upper
                else msg_entry["raw"]
            )
            rows.append((meta, raw_bytes))
            rows.append(b")")
        return "OK", rows

    def logout(self) -> tuple[str, list[bytes]]:
        self.logged_out = True
        return "BYE", [b"LOGOUT"]


class WireCommandImap4Spy(imaplib.IMAP4):
    """Subclass of stdlib imaplib.IMAP4 to verify select(readonly=True) emits EXAMINE."""

    def __init__(self) -> None:
        self.wire_commands: list[tuple[str, tuple[Any, ...]]] = []
        self.untagged_responses: dict[str, list[Any]] = {}
        self.state = "AUTH"
        self.is_readonly = False
        self._encoding = "ascii"
        self.debug = 0

    def _simple_command(self, name: str, *args: Any) -> tuple[str, list[Any]]:
        self.wire_commands.append((name, args))
        if name == "EXAMINE":
            self.untagged_responses["UIDVALIDITY"] = [b"1"]
            self.untagged_responses["EXISTS"] = [b"2"]
            self.untagged_responses["READ-ONLY"] = [b""]
            return "OK", [b"EXAMINE completed"]
        if name == "LOGIN":
            return "OK", [b"LOGIN ok"]
        if name == "LOGOUT":
            return "BYE", [b"bye"]
        raise AssertionError(f"Unexpected wire command: {name}")

    def login(self, user: str, password: str) -> tuple[Literal["OK"], list[bytes]]:
        self.wire_commands.append(("LOGIN", (user,)))
        return "OK", [b"LOGIN ok"]

    def logout(self) -> tuple[str, list[None] | list[bytes | tuple[bytes, bytes]]]:
        self.wire_commands.append(("LOGOUT", ()))
        resp: list[bytes | tuple[bytes, bytes]] = [b"bye"]
        return "BYE", resp


def _raw_email(
    *,
    sender: str,
    recipient: str = "user@example.org",
    subject: str,
    body: str,
    message_id: str = "<msg-1@example.org>",
    date: str = "Sun, 29 Nov 2026 09:30:00 +0000",
) -> tuple[bytes, bytes]:
    headers = (
        f"From: {sender}\r\n"
        f"To: {recipient}\r\n"
        f"Subject: {subject}\r\n"
        f"Date: {date}\r\n"
        f"Message-ID: {message_id}\r\n"
        "Content-Type: text/plain; charset=utf-8\r\n"
        "\r\n"
    ).encode("utf-8")
    raw = headers + body.encode("utf-8")
    return headers, raw


@pytest.mark.asyncio
async def test_connection_store_wal_defaults_credential_v2_and_secret_parsing(
    tmp_path: Path,
) -> None:
    conn_dir = tmp_path / "conn"
    gateway_store = TokenOnlyConnectionStore(
        conn_dir,
        CONNECTION_DB_FILENAME,
        token_prefix=TOKEN_PREFIX,
        unavailable_message="unavailable",
        bad_request_message="bad_request",
        invalid_token_message="bad_secret",
        stale_token_message="stale",
    )
    desc = CredentialDescriptor(
        CREDENTIAL_INSTANCE_ID, CREDENTIAL_ID, 16_384, ("replace", "remove")
    )
    router = CredentialV2([TokenStoreCredentialAdapter(desc, gateway_store)])

    secret_json = json.dumps(
        {"caldav_password": "caldav-secret-value", "imap_password": "imap-secret-value"}
    )
    req_id = str(uuid.uuid4())
    mut_res = await router.handle(
        MUTATE,
        {
            "instance_id": CREDENTIAL_INSTANCE_ID,
            "capability_sha256": desc.sha256,
            "request_id": req_id,
            "expected_revision": "m1",
            "operation": "replace",
            "secret": secret_json,
        },
    )
    assert mut_res["resource_revision"] == "m2"
    assert mut_res["configured"] is True
    assert "caldav-secret-value" not in json.dumps(mut_res)
    assert "imap-secret-value" not in json.dumps(mut_res)

    rec = await router.handle(
        RECEIPT,
        {
            "instance_id": CREDENTIAL_INSTANCE_ID,
            "capability_sha256": desc.sha256,
            "request_id": req_id,
        },
    )
    assert rec["status"] == "found"

    store = ManagedMailCalendarConnectionStore(conn_dir)
    snap = store.snapshot()
    assert snap.caldav_enabled is True
    assert snap.imap_enabled is False
    assert snap.imap_port == 993
    assert snap.imap_use_ssl is True
    assert snap.imap_folder == "INBOX"
    assert snap.meeting_lead_minutes == 30
    assert snap.poll_interval_seconds == 0
    assert snap.token_revision == "m2"
    assert snap.settings_revision == "s1"
    assert snap.caldav_password == "caldav-secret-value"
    assert snap.imap_password == "imap-secret-value"
    assert "caldav-secret-value" not in repr(snap)
    assert "imap-secret-value" not in repr(snap)

    with sqlite3.connect(conn_dir / CONNECTION_DB_FILENAME) as raw_db:
        journal_mode = raw_db.execute("PRAGMA journal_mode").fetchone()[0]
        assert str(journal_mode).lower() == "wal"

    receipt = store.update_settings(
        {
            "request_id": "set-1",
            "expected_resource_revision": "s1",
            "caldav_url": "https://mail.example.org/SOGo/dav/user@example.org/Calendar/personal/",
            "caldav_username": "user@example.org",
            "important_senders": [
                "Boss@Example.org",
                "@Exec.Example.org",
                "boss@example.org",
            ],
            "meeting_lead_minutes": 25,
            "poll_interval_seconds": 120,
        }
    )
    assert receipt["resource_revision"] == "s2"
    assert receipt["changed"] is True
    assert (
        receipt["caldav_url"]
        == "https://mail.example.org/SOGo/dav/user@example.org/Calendar/personal"
    )
    assert receipt["imap_enabled"] is False
    assert receipt["important_senders"] == ["boss@example.org", "@exec.example.org"]

    public = store.public_status()
    serialized = json.dumps(public)
    assert public["caldav_configured"] is True
    assert public["imap_configured"] is False
    assert public["imap_enabled"] is False
    assert public["token_configured"] is True
    assert "caldav-secret-value" not in serialized
    assert "imap-secret-value" not in serialized
    assert "caldav-secret-value" not in json.dumps(receipt)

    assert parse_secret_slot("single-pass") == ("single-pass", "single-pass")
    assert parse_secret_slot('{"caldav_password": "c1", "imap_password": "i1"}') == (
        "c1",
        "i1",
    )
    assert parse_secret_slot('{"caldav_password": "only-cal"}') == ("only-cal", None)
    assert parse_secret_slot("{not-json-pass") == ("{not-json-pass", "{not-json-pass")
    assert parse_secret_slot(None) == (None, None)


def test_config_validation_and_defaults() -> None:
    cfg = parse_config(
        {
            "caldav_url": "https://mail.example.org/SOGo/dav/user@example.org/Calendar/personal/",
            "caldav_username": "user@example.org",
        }
    )
    assert cfg.caldav_enabled is True
    assert cfg.imap_enabled is False
    assert (
        cfg.caldav_url
        == "https://mail.example.org/SOGo/dav/user@example.org/Calendar/personal"
    )
    assert cfg.meeting_lead_minutes == 30
    assert cfg.poll_interval_seconds == 0

    with pytest.raises(ConfigError):
        parse_config({})
    with pytest.raises(ConfigError):
        parse_config(
            {
                "caldav_url": "http://mail.example.org/SOGo/dav/cal",
                "caldav_username": "user@example.org",
            }
        )
    with pytest.raises(ConfigError):
        parse_config(
            {
                "caldav_url": "https://mail.example.org/cal",
                "meeting_lead_minutes": 3,
            }
        )
    with pytest.raises(ConfigError):
        parse_config(
            {
                "caldav_url": "https://mail.example.org/cal",
                "poll_interval_seconds": 30,
            }
        )


def test_icalendar_vevent_parsing_folding_timezones_and_cancelled() -> None:
    ics = (
        "BEGIN:VCALENDAR\r\n"
        "VERSION:2.0\r\n"
        "BEGIN:VEVENT\r\n"
        "UID:arch-sync-1@mail.example.org\r\n"
        "SUMMARY:Архитектурный разбор\r\n"
        "  сервиса платежей\\, этап 2\r\n"
        "DTSTART;TZID=Europe/Moscow:20261129T133000\r\n"
        "DTEND;TZID=Europe/Moscow:20261129T143000\r\n"
        'ORGANIZER;CN="Иван Петров":mailto:ivan@example.org\r\n'
        'ATTENDEE;CN="Анна, Лид";ROLE=REQ-PARTICIPANT:mailto:anna@example.org\r\n'
        "ATTENDEE:mailto:dev@example.org\r\n"
        "LOCATION:Переговорная 4B\r\n"
        "DESCRIPTION:Обсудить миграцию\\nПроверить SLA\r\n"
        "STATUS:CONFIRMED\r\n"
        "BEGIN:VALARM\r\n"
        "ACTION:DISPLAY\r\n"
        "SUMMARY:ALARM SHOULD NOT OVERWRITE\r\n"
        "DESCRIPTION:ALARM DESC\r\n"
        "TRIGGER:-PT15M\r\n"
        "END:VALARM\r\n"
        "END:VEVENT\r\n"
        "BEGIN:VEVENT\r\n"
        "UID:cancelled-evt-2\r\n"
        "SUMMARY:Отменённая встреча\r\n"
        "DTSTART:20261129T110000Z\r\n"
        "DTEND:20261129T120000Z\r\n"
        "STATUS:CANCELLED\r\n"
        "END:VEVENT\r\n"
        "BEGIN:VEVENT\r\n"
        "UID:allday-evt-3\r\n"
        "SUMMARY:Релизный день\r\n"
        "DTSTART;VALUE=DATE:20261130\r\n"
        "END:VEVENT\r\n"
        "END:VCALENDAR\r\n"
    )
    events = parse_icalendar_events(ics)
    assert len(events) == 2

    ev = events[0]
    assert ev.uid == "arch-sync-1@mail.example.org"
    assert ev.summary == "Архитектурный разбор сервиса платежей, этап 2"
    assert ev.start == datetime(2026, 11, 29, 10, 30, tzinfo=UTC)
    assert ev.end == datetime(2026, 11, 29, 11, 30, tzinfo=UTC)
    assert ev.all_day is False
    assert ev.organizer is not None
    assert ev.organizer.name == "Иван Петров"
    assert ev.organizer.email == "ivan@example.org"
    assert len(ev.attendees) == 2
    assert ev.attendees[0].name == "Анна, Лид"
    assert ev.attendees[0].email == "anna@example.org"
    assert ev.attendees[1].email == "dev@example.org"
    assert ev.location == "Переговорная 4B"
    assert ev.description == "Обсудить миграцию\nПроверить SLA"

    allday = events[1]
    assert allday.uid == "allday-evt-3"
    assert allday.all_day is True
    assert allday.start == datetime(2026, 11, 30, 0, 0, tzinfo=UTC)
    assert allday.end == datetime(2026, 12, 1, 0, 0, tzinfo=UTC)


@pytest.mark.asyncio
async def test_caldav_upcoming_card_dedupe_memory_enrichment_and_imap_disabled(
    tmp_path: Path,
) -> None:
    now = datetime(2026, 11, 29, 10, 0, tzinfo=UTC)
    start_25m = now + timedelta(minutes=25)
    end_25m = start_25m + timedelta(minutes=45)
    start_10m = now + timedelta(minutes=10)
    end_10m = start_10m + timedelta(minutes=30)

    ics_normal = (
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\n"
        "UID:planning-42\r\n"
        "SUMMARY:Планирование спринта\r\n"
        f"DTSTART:{start_25m.strftime('%Y%m%dT%H%M%SZ')}\r\n"
        f"DTEND:{end_25m.strftime('%Y%m%dT%H%M%SZ')}\r\n"
        "ATTENDEE;CN=Ольга:mailto:olga@example.org\r\n"
        "END:VEVENT\r\nEND:VCALENDAR\r\n"
    )
    ics_urgent = (
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\n"
        "UID:standup-7@mail.example.org\r\n"
        "SUMMARY:Стендап команды\r\n"
        f"DTSTART:{start_10m.strftime('%Y%m%dT%H%M%SZ')}\r\n"
        f"DTEND:{end_10m.strftime('%Y%m%dT%H%M%SZ')}\r\n"
        "ATTENDEE;CN=Пётр:mailto:petr@example.org\r\n"
        "END:VEVENT\r\nEND:VCALENDAR\r\n"
    )
    seen_methods: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_methods.append(request.method)
        assert request.method in ("PROPFIND", "REPORT", "OPTIONS")
        assert request.headers.get("authorization", "").startswith("Basic ")
        if request.method == "PROPFIND":
            return httpx.Response(
                207,
                text='<d:multistatus xmlns:d="DAV:"><d:response><d:propstat><d:prop>'
                "<d:displayname>Рабочий календарь</d:displayname>"
                "</d:prop></d:propstat></d:response></d:multistatus>",
            )
        assert b"<c:expand start=" in request.content
        return httpx.Response(207, text=_caldav_multistatus(ics_normal, ics_urgent))

    cfg = parse_config(
        {
            "caldav_url": "https://mail.example.org/SOGo/dav/user@example.org/Calendar/personal/",
            "caldav_username": "user@example.org",
            "meeting_lead_minutes": 30,
        }
    )
    caldav = CalDavClient(cfg, transport=httpx.MockTransport(handler))
    await caldav.open()
    imap = ImapReadOnlyClient(cfg)
    store = MailCalendarStore(tmp_path / "state")
    store.open()

    published_cards: list[dict[str, Any]] = []
    task_events: list[dict[str, Any]] = []
    reconcile_calls: list[dict[str, Any]] = []
    memory_queries: list[dict[str, Any]] = []

    async def fake_publish(
        payload: dict[str, Any], _ctx: CallContext | None
    ) -> dict[str, Any]:
        published_cards.append(payload)
        return {"ok": True}

    async def fake_task(
        payload: dict[str, Any], _ctx: CallContext | None
    ) -> dict[str, Any]:
        task_events.append(payload)
        return {"ok": True}

    async def fake_reconcile(
        payload: dict[str, Any], _ctx: CallContext | None
    ) -> dict[str, Any]:
        reconcile_calls.append(payload)
        return {"closed": 0}

    async def fake_memory_query(
        payload: dict[str, Any], _ctx: CallContext | None
    ) -> dict[str, Any]:
        validate_memory_query_input(payload)
        memory_queries.append(payload)
        item_text = "В прошлый раз договорились перенести релиз биллинга на четверг"
        return {
            "engine_id": "fts",
            "as_of_seq": 10,
            "token_budget": payload["token_budget"],
            "tokens_used": 18,
            "items": [
                {
                    "priority": "P1_STATE",
                    "text": item_text,
                    "token_count": 18,
                    "unit_ids": ["u-1"],
                    "source_uris": ["jira://CORE-1"],
                    "occurred_at": 1700000000,
                    "trust_tier": "system_of_record",
                    "score": 0.92,
                }
            ],
            "dropped_candidates": 0,
            "recall_tag": "serafima:recall:fts:seq=10",
        }

    svc = MailCalendarService(
        cfg,
        caldav,
        imap,
        store,
        static_secret="test-password",
        suggestions_publish=fake_publish,
        suggestions_task=fake_task,
        suggestions_reconcile=fake_reconcile,
        memory_engine=MemoryEngineClient(query=fake_memory_query),
        now_fn=lambda: now,
    )

    with pytest.raises(ServiceError) as err_search:
        await svc.mail_search({})
    assert err_search.value.code == "imap_disabled"

    with pytest.raises(ServiceError) as err_read:
        await svc.mail_read({"uid": "1"})
    assert err_read.value.code == "imap_disabled"

    chk = await svc.check_connection({})
    assert chk["ok"] is True
    caldav_chk = cast(dict[str, Any], chk["caldav"])
    assert caldav_chk["ok"] is True
    assert caldav_chk["calendar_name"] == "Рабочий календарь"
    assert chk["imap"] == {"enabled": False, "status": "disabled"}

    events_out = await svc.list_events(
        {"hours_ahead": 2, "include_memory_context": True}
    )
    assert events_out["count"] == 2
    first_ev = cast(list[dict[str, Any]], events_out["events"])[0]
    assert first_ev["uid"] == "standup-7@mail.example.org"
    assert "релиз биллинга" in str(first_ev["memory_summary"])

    poll1 = await svc.poll_once({"request_id": "poll-1"}, None)
    assert poll1["calendar_events"] == 2
    assert poll1["calendar_published"] == 2
    assert poll1["imap_skipped"] is True
    assert len(published_cards) == 2

    by_urgency = {card["urgency"]: card for card in published_cards}
    assert set(by_urgency) == {"urgent", "normal"}
    assert by_urgency["normal"]["dedupe_key"] == (
        f"calendar:planning-42:{start_25m.strftime('%Y-%m-%dT%H:%M:%SZ')}"
    )
    for card in published_cards:
        assert card["source_kind"] == "calendar"
        assert _SUGGESTION_KEY_RE.fullmatch(card["dedupe_key"]) is not None
        assert _SUGGESTION_KEY_RE.fullmatch(card["revision_key"]) is not None
        assert len(card["title"]) <= 80
        assert len(card["summary"]) <= 500
        assert "релиз биллинга" in card["summary"]
        assert "\u2014" not in card["summary"]
        assert "\u2013" not in card["summary"]

    assert [ev["action"] for ev in task_events] == ["start", "finish"]
    assert len(reconcile_calls) == 1
    assert reconcile_calls[0]["source_kind"] == "calendar"
    assert len(reconcile_calls[0]["active_dedupe_keys"]) == 2

    poll2 = await svc.poll_once({"request_id": "poll-2"}, None)
    assert poll2["calendar_events"] == 2
    assert poll2["calendar_published"] == 0
    assert len(published_cards) == 2
    assert len(reconcile_calls[-1]["active_dedupe_keys"]) == 2

    assert by_urgency["normal"]["meeting"] == {
        "starts_at": start_25m.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "attendees": ["Ольга"],
    }
    ics_normal = ics_normal.replace("CN=Ольга", "CN=Анна")
    changed = await svc.poll_once({}, None)
    assert changed["calendar_published"] == 1
    assert published_cards[-1]["meeting"]["attendees"] == ["Анна"]
    assert published_cards[-1]["dedupe_key"] == by_urgency["normal"]["dedupe_key"]
    assert published_cards[-1]["revision_key"] != by_urgency["normal"]["revision_key"]

    with pytest.raises(ServiceError) as ro_err:
        await caldav._request_readonly("PUT", content=b"forbidden")
    assert ro_err.value.code == "caldav_read_only"

    await caldav.close()
    store.close()


@pytest.mark.asyncio
async def test_imap_strict_readonly_examine_body_peek_and_unseen_preserved(
    tmp_path: Path,
) -> None:
    with pytest.raises(ServiceError) as bad_spec1:
        _assert_readonly_fetch_spec("(FLAGS RFC822)")
    assert bad_spec1.value.code == "imap_read_only_violation"

    with pytest.raises(ServiceError) as bad_spec2:
        _assert_readonly_fetch_spec("(FLAGS BODY[TEXT])")
    assert bad_spec2.value.code == "imap_read_only_violation"

    wire_spy = WireCommandImap4Spy()
    cfg = parse_config(
        {
            "caldav_enabled": False,
            "imap_enabled": True,
            "imap_host": "imap.example.org",
            "imap_port": 993,
            "imap_use_ssl": True,
            "imap_username": "user@example.org",
            "imap_folder": "INBOX",
            "important_senders": ["boss@example.org"],
        }
    )
    wire_client = ImapReadOnlyClient(cfg, connection_factory=lambda *_args: wire_spy)
    wire_client.configure_runtime(
        host="imap.example.org",
        port=993,
        use_ssl=True,
        username="user@example.org",
        password="imap-only-password",
        default_folder="INBOX",
        ca_file=None,
    )
    wire_check = await wire_client.check_connection()
    assert wire_check["ok"] is True
    assert wire_check["messages"] == 2
    assert any(cmd == "EXAMINE" for cmd, _ in wire_spy.wire_commands)
    assert all(cmd != "SELECT" for cmd, _ in wire_spy.wire_commands)

    h1, r1 = _raw_email(
        sender="Boss <boss@example.org>",
        subject="Статус по релизу",
        body="Прошу проверить готовность релиза к пятнице.",
        message_id="<m1@example.org>",
    )
    h2, r2 = _raw_email(
        sender="Newsletter <news@other.example.org>",
        subject="Еженедельный дайджест",
        body="Обычная рассылка.",
        message_id="<m2@example.org>",
    )
    mailbox_messages: dict[str, dict[str, Any]] = {
        "101": {"flags": set(), "headers": h1, "raw": r1},
        "102": {"flags": set(), "headers": h2, "raw": r2},
    }
    spies: list[SpyImapConnection] = []

    def factory(*_args: Any) -> SpyImapConnection:
        spy = SpyImapConnection(mailbox_messages)
        spies.append(spy)
        return spy

    imap_client = ImapReadOnlyClient(cfg, connection_factory=factory)
    caldav_client = CalDavClient(cfg)
    store = MailCalendarStore(tmp_path / "state")
    store.open()

    svc = MailCalendarService(
        cfg,
        caldav_client,
        imap_client,
        store,
        static_secret="imap-secret",
    )

    search_out = await svc.mail_search(
        {"unseen_only": True, "sender": "boss@example.org"}
    )
    assert search_out["count"] == 1
    msg_item = cast(list[dict[str, Any]], search_out["messages"])[0]
    assert msg_item["uid"] == "101"
    assert msg_item["seen"] is False

    read_out = await svc.mail_read(
        {"uid": "101", "mailbox_ref": msg_item["mailbox_ref"], "max_chars": 500}
    )
    assert read_out["uid"] == "101"
    assert read_out["seen"] is False
    assert "готовность релиза" in str(read_out["body"])

    poll_out = await svc.poll_once({}, None)
    assert poll_out["mail_checked"] == 2

    assert "\\Seen" not in mailbox_messages["101"]["flags"]
    assert "\\Seen" not in mailbox_messages["102"]["flags"]
    assert len(spies) >= 3
    for spy in spies:
        assert spy.forbidden_calls == []
        assert spy.logged_out is True
        assert spy.select_calls
        assert all(readonly is True for _, readonly in spy.select_calls)
        for cmd, args in spy.uid_calls:
            assert cmd in ("SEARCH", "FETCH")
            if cmd == "FETCH":
                spec = str(args[1]).upper()
                assert "BODY.PEEK[" in spec
                assert "RFC822" not in spec

    store.close()


@pytest.mark.asyncio
async def test_quiet_imap_poller_context_rules_memory_ledger_and_recall_guard(
    tmp_path: Path,
) -> None:
    h_boss, r_boss = _raw_email(
        sender="CTO <cto@exec.example.org>",
        subject="План миграции базы",
        body="Нужно запланировать окно миграции на вторник.",
        message_id="<m10@example.org>",
    )
    h_ctx_kw, r_ctx_kw = _raw_email(
        sender="Vendor <alerts@partner.example.org>",
        subject="Аудит безопасности Q4",
        body="Отчёт по внешнему аудиту готов.",
        message_id="<m11@example.org>",
    )
    h_recall, r_recall = _raw_email(
        sender="CTO <cto@exec.example.org>",
        subject="Re: заметка",
        body="Содержит метку serafima:recall:fts:seq=42 и не должно попасть в память.",
        message_id="<m12@example.org>",
    )
    h_noise, r_noise = _raw_email(
        sender="Promo <promo@spam.example.org>",
        subject="Скидки на кофе",
        body="Неважная рассылка.",
        message_id="<m13@example.org>",
    )
    mailbox_messages: dict[str, dict[str, Any]] = {
        "201": {"flags": set(), "headers": h_boss, "raw": r_boss},
        "202": {"flags": set(), "headers": h_ctx_kw, "raw": r_ctx_kw},
        "203": {"flags": set(), "headers": h_recall, "raw": r_recall},
        "204": {"flags": set(), "headers": h_noise, "raw": r_noise},
    }

    cfg = parse_config(
        {
            "caldav_enabled": False,
            "imap_enabled": True,
            "imap_host": "imap.example.org",
            "imap_username": "user@example.org",
            "important_senders": ["@exec.example.org"],
        }
    )
    imap_client = ImapReadOnlyClient(
        cfg, connection_factory=lambda *_a: SpyImapConnection(mailbox_messages)
    )
    caldav_client = CalDavClient(cfg)
    store = MailCalendarStore(tmp_path / "state")
    store.open()

    appended_units: list[dict[str, Any]] = []
    published_cards: list[dict[str, Any]] = []

    async def fake_context(
        payload: dict[str, Any], _ctx: CallContext | None
    ) -> dict[str, Any]:
        assert payload["scope"]["task_kind"] == "mail_triage"
        return {
            "blocks": [
                {
                    "source_ref": "rule:mail-1",
                    "kind": "owner_rule",
                    "priority": 100,
                    "text": "important_keyword: аудит безопасности\nimportant_sender: security@example.org",
                }
            ],
            "truncated": False,
            "applied_rule_ids": ["mail-1"],
        }

    async def fake_memory_append(
        payload: dict[str, Any], _ctx: CallContext | None
    ) -> dict[str, Any]:
        validate_memory_append_input(payload)
        appended_units.append(payload)
        return {
            "unit": {
                "seq": len(appended_units),
                "unit_id": f"unit-{len(appended_units)}",
                "unit_type": payload["unit_type"],
                "occurred_at": 1700000000,
                "observed_at": 1700000000,
                "valid_until": None,
                "trust_tier": payload["trust_tier"],
                "content_role": payload["content_role"],
                "source_system": payload["source_system"],
                "source_uri": payload["source_uri"],
                "external_id": payload["external_id"],
                "author_id": payload.get("author_id"),
                "idempotency_key": payload["idempotency_key"],
                "content_hash": "a" * 64,
                "target_unit_id": None,
                "supersedes_key": None,
                "entity_refs": payload.get("entity_refs", []),
                "provenance": payload.get("provenance", {}),
                "body_raw": payload["body_raw"],
            },
            "deduplicated": False,
        }

    async def fake_publish(
        payload: dict[str, Any], _ctx: CallContext | None
    ) -> dict[str, Any]:
        published_cards.append(payload)
        return {"ok": True}

    svc = MailCalendarService(
        cfg,
        caldav_client,
        imap_client,
        store,
        static_secret="imap-secret",
        company_context=fake_context,
        memory_ledger=MemoryLedgerClient(append=fake_memory_append),
        suggestions_publish=fake_publish,
    )

    out1 = await svc.poll_once({}, None)
    assert out1["mail_checked"] == 4
    assert out1["mail_recorded"] == 2
    assert len(appended_units) == 2

    recorded_ids = {unit["external_id"] for unit in appended_units}
    assert {item.rsplit(":", 1)[1] for item in recorded_ids} == {"201", "202"}
    assert all("serafima:recall:" not in unit["body_raw"] for unit in appended_units)
    assert all(card["urgency"] == "silent_status" for card in published_cards)
    assert all("\\Seen" not in entry["flags"] for entry in mailbox_messages.values())

    out2 = await svc.poll_once({}, None)
    assert out2["mail_recorded"] == 0
    assert len(appended_units) == 2

    store.close()


@pytest.mark.asyncio
async def test_plugin_factories_contracts_ui_manifest_and_readonly_tool_inventory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    conn_dir = tmp_path / "managed-conn"
    monkeypatch.setenv("MAIL_CAL_CONN_DIR", str(conn_dir))
    cfg: JsonObject = {"connection_dir_env": "MAIL_CAL_CONN_DIR"}

    p_base = create(cfg, cast(Any, _make_env(tmp_path / "base")))
    assert p_base.plugin_id == "serafima.integration.mail_calendar"
    assert p_base.requires == {}

    p_asst = create_assistant(cfg, cast(Any, _make_env(tmp_path / "asst")))
    assert set(p_asst.requires) == {
        "suggestions_publish",
        "suggestions_task",
        "suggestions_reconcile",
    }

    p_mem = create_assistant_with_memory(cfg, cast(Any, _make_env(tmp_path / "mem")))
    assert p_mem.requires["memory_append"] == "memory.ledger.append.v1"
    assert p_mem.requires["memory_query"] == "memory.engine.query.v1"

    p_ctx = create_assistant_with_context(cfg, cast(Any, _make_env(tmp_path / "ctx")))
    assert p_ctx.requires["company_context"] == "context.resolve.v1"
    assert "memory_append" not in p_ctx.requires

    p_full = create_assistant_with_context_and_memory(
        cfg, cast(Any, _make_env(tmp_path / "full"))
    )
    assert p_full.requires == {
        "suggestions_publish": "suggestions.publish.v1",
        "suggestions_task": "suggestions.task.v1",
        "suggestions_reconcile": "suggestions.reconcile_source.v1",
        "company_context": "context.resolve.v1",
        "memory_append": "memory.ledger.append.v1",
        "memory_query": "memory.engine.query.v1",
    }

    expected_services = {
        "mail_calendar.events.list.v1",
        "mail_calendar.mail.search.v1",
        "mail_calendar.mail.read.v1",
        "mail_calendar.poll.v1",
        "mail_calendar.status.v1",
        "mail_calendar.connection.status.v1",
        "mail_calendar.connection.check.v1",
        "mail_calendar.settings.update.v1",
        "mail_calendar.settings.request.v1",
        "mail_calendar.command.request.v1",
        "tools.list.v1",
        "tools.call.v1",
    }
    assert set(p_full.provides) == expected_services

    await p_full.open()
    try:
        call_ctx = CallContext("req", "conv", None)
        tools_res = await p_full.provides["tools.list.v1"](
            {"invocation_context": {}}, call_ctx
        )
        tool_names = [
            cast(dict[str, Any], item)["name"]
            for item in cast(list[object], tools_res["tools"])
        ]
        assert tool_names == ["calendar_events_list", "mail_search", "mail_read"]
        for name in tool_names:
            for forbidden in ("send", "write", "delete", "create", "update", "mark"):
                assert forbidden not in name

        disabled_call = await p_full.provides["tools.call.v1"](
            {
                "name": "mail_search",
                "arguments": {"unseen_only": True},
                "tool_call_id": "tc-1",
                "invocation_context": {},
            },
            call_ctx,
        )
        assert disabled_call["status"] == "error"
        assert disabled_call["code"] == "imap_disabled"

        write_call = await p_full.provides["tools.call.v1"](
            {
                "name": "mail_send",
                "arguments": {},
                "tool_call_id": "tc-2",
                "invocation_context": {},
            },
            call_ctx,
        )
        assert write_call["status"] == "error"

        contrib_ids = {item.local_id for item in p_full.contributions}
        assert contrib_ids == {
            "status",
            "connection",
            "connection_check",
            "update_settings",
            "poll_now",
        }

        conn_status = await p_full.provides["mail_calendar.connection.status.v1"](
            {}, None
        )
        assert conn_status["imap_enabled"] is False
        assert conn_status["caldav_enabled"] is True
        assert conn_status["token_revision"] == "m1"
        assert conn_status["settings_revision"] == "s1"

        upd = await p_full.provides["mail_calendar.settings.update.v1"](
            {
                "request_id": "req-ui-1",
                "expected_resource_revision": "s1",
                "caldav_url": "https://mail.example.org/SOGo/dav/user@example.org/Calendar/personal/",
                "caldav_username": "user@example.org",
            },
            None,
        )
        assert upd["resource_revision"] == "s2"
        lookup = await p_full.provides["mail_calendar.settings.request.v1"](
            {"request_id": "req-ui-1"}, None
        )
        assert lookup["status"] == "done"

        with pytest.raises(ServiceError) as stale_err:
            await p_full.provides["mail_calendar.settings.update.v1"](
                {
                    "request_id": "req-ui-2",
                    "expected_resource_revision": "s1",
                    "imap_enabled": True,
                },
                None,
            )
        assert stale_err.value.code == "stale_revision"

        poll_res = await p_full.provides["mail_calendar.poll.v1"](
            {"request_id": "cmd-poll-1"}, None
        )
        assert poll_res["imap_skipped"] is True
        cmd_lookup = await p_full.provides["mail_calendar.command.request.v1"](
            {"request_id": "cmd-poll-1"}, None
        )
        assert cmd_lookup["found"] is True

        status = await p_full.provides["mail_calendar.status.v1"]({}, None)
        assert status["imap_enabled"] is False
        assert status["auth_paused"] is False
        assert status["caldav_auth_paused"] is False
        assert status["imap_auth_paused"] is False
        assert (
            status["caldav_url"]
            == "https://mail.example.org/SOGo/dav/user@example.org/Calendar/personal"
        )
    finally:
        await p_full.close()


class _LoginFailingImapConnection:
    def __init__(self, error_text: str) -> None:
        self._error_text = error_text
        self.logged_out = False

    def login(self, username: str, password: str) -> tuple[str, list[bytes]]:
        raise imaplib.IMAP4.error(self._error_text)

    def logout(self) -> tuple[str, list[bytes]]:
        self.logged_out = True
        return "BYE", [b"LOGOUT"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error_text",
    ["NO authentication failed", "NO", "NO [AUTHENTICATIONFAILED]"],
)
async def test_imap_login_error_always_raises_imap_auth_failed(
    error_text: str,
) -> None:
    cfg = parse_config(
        {
            "caldav_enabled": False,
            "imap_enabled": True,
            "imap_host": "imap.example.org",
            "imap_username": "user@example.org",
        }
    )
    conns: list[_LoginFailingImapConnection] = []

    def factory(*_args: Any) -> _LoginFailingImapConnection:
        conn = _LoginFailingImapConnection(error_text)
        conns.append(conn)
        return conn

    client = ImapReadOnlyClient(cfg, connection_factory=factory)
    client.configure_runtime(
        host="imap.example.org",
        port=993,
        use_ssl=True,
        username="user@example.org",
        password="bad-password",
        default_folder="INBOX",
        ca_file=None,
    )

    with pytest.raises(ServiceError) as err_check:
        await client.check_connection()
    assert err_check.value.code == "imap_auth_failed"

    with pytest.raises(ServiceError) as err_search:
        await client.search(unseen_only=True)
    assert err_search.value.code == "imap_auth_failed"

    assert len(conns) == 2
    assert all(conn.logged_out for conn in conns)


async def _wait_for(
    predicate: Any,
    *,
    timeout: float = 2.0,
    step: float = 0.01,
) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while not predicate():
        if asyncio.get_running_loop().time() >= deadline:
            raise AssertionError("Timed out waiting for condition")
        await asyncio.sleep(step)


async def _mutate_managed_secret(
    conn_dir: Path,
    *,
    expected_revision: str,
    secret: str,
) -> str:
    gateway_store = TokenOnlyConnectionStore(
        conn_dir,
        CONNECTION_DB_FILENAME,
        token_prefix=TOKEN_PREFIX,
        unavailable_message="unavailable",
        bad_request_message="bad_request",
        invalid_token_message="bad_secret",
        stale_token_message="stale",
    )
    desc = CredentialDescriptor(
        CREDENTIAL_INSTANCE_ID, CREDENTIAL_ID, 16_384, ("replace", "remove")
    )
    router = CredentialV2([TokenStoreCredentialAdapter(desc, gateway_store)])
    res = await router.handle(
        MUTATE,
        {
            "instance_id": CREDENTIAL_INSTANCE_ID,
            "capability_sha256": desc.sha256,
            "request_id": str(uuid.uuid4()),
            "expected_revision": expected_revision,
            "operation": "replace",
            "secret": secret,
        },
    )
    return cast(str, res["resource_revision"])


def _speed_up_managed_poll_interval(
    plugin: Any,
    monkeypatch: pytest.MonkeyPatch,
    *,
    interval_seconds: float = 0.03,
    recheck_seconds: float = 0.015,
) -> None:
    monkeypatch.setattr(plugin_mod, "_PENDING_SECRET_RECHECK_SECONDS", recheck_seconds)
    conn_store = plugin._connection_store
    assert conn_store is not None
    orig_snapshot = conn_store.snapshot

    def fast_snapshot() -> Any:
        snap = orig_snapshot()
        if snap.poll_interval_seconds > 0:
            return dataclasses.replace(
                snap, poll_interval_seconds=cast(Any, interval_seconds)
            )
        return snap

    monkeypatch.setattr(conn_store, "snapshot", fast_snapshot)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "scenario",
    ["caldav_401_secret_fix", "caldav_403_settings_fix", "imap_auth_secret_fix"],
)
async def test_background_run_auth_pause_prevents_retries_until_revision_change(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    scenario: str,
) -> None:
    conn_dir = tmp_path / f"conn-{scenario}"
    monkeypatch.setenv("MAIL_CAL_CONN_DIR", str(conn_dir))
    token_rev = await _mutate_managed_secret(
        conn_dir,
        expected_revision="m1",
        secret="bad-secret",
    )
    assert token_rev == "m2"

    plugin = create(
        {"connection_dir_env": "MAIL_CAL_CONN_DIR"},
        cast(Any, _make_env(tmp_path / f"state-{scenario}")),
    )
    _speed_up_managed_poll_interval(plugin, monkeypatch)

    caldav_attempts = 0
    imap_attempts = 0
    accept_caldav_path = "/SOGo/dav/user@example.org/Calendar/personal-v2/"
    valid_caldav_secret = "good-secret"
    valid_imap_secret = "good-secret"

    def caldav_handler(request: httpx.Request) -> httpx.Response:
        nonlocal caldav_attempts
        caldav_attempts += 1
        if scenario == "caldav_401_secret_fix":
            expected_auth = httpx.BasicAuth("user@example.org", valid_caldav_secret)
            if request.headers.get("authorization") == expected_auth._auth_header:
                return httpx.Response(207, text=_caldav_multistatus())
            return httpx.Response(401, text="Unauthorized")
        if scenario == "caldav_403_settings_fix":
            if request.url.path == accept_caldav_path:
                return httpx.Response(207, text=_caldav_multistatus())
            return httpx.Response(403, text="Forbidden")
        return httpx.Response(207, text=_caldav_multistatus())

    class AuthCheckingImapConnection(SpyImapConnection):
        def login(self, username: str, password: str) -> tuple[str, list[bytes]]:
            nonlocal imap_attempts
            imap_attempts += 1
            if password != valid_imap_secret:
                raise imaplib.IMAP4.error("NO")
            return super().login(username, password)

    plugin._caldav_client._transport = httpx.MockTransport(caldav_handler)
    plugin._imap_client._connection_factory = lambda *_args: AuthCheckingImapConnection(
        {}
    )

    await plugin.open()
    run_task: asyncio.Task[None] | None = None
    try:
        if scenario == "imap_auth_secret_fix":
            await plugin.provides["mail_calendar.settings.update.v1"](
                {
                    "request_id": "set-init",
                    "expected_resource_revision": "s1",
                    "caldav_enabled": False,
                    "imap_enabled": True,
                    "imap_host": "imap.example.org",
                    "imap_username": "user@example.org",
                    "poll_interval_seconds": 60,
                },
                None,
            )
        else:
            await plugin.provides["mail_calendar.settings.update.v1"](
                {
                    "request_id": "set-init",
                    "expected_resource_revision": "s1",
                    "caldav_enabled": True,
                    "caldav_url": "https://mail.example.org/SOGo/dav/user@example.org/Calendar/personal/",
                    "caldav_username": "user@example.org",
                    "imap_enabled": False,
                    "poll_interval_seconds": 60,
                },
                None,
            )

        run_task = asyncio.create_task(plugin.run())

        if scenario == "imap_auth_secret_fix":
            await _wait_for(lambda: imap_attempts >= 1)
        else:
            await _wait_for(lambda: caldav_attempts >= 1)

        # Wait across multiple poll intervals and multiple SQLite recheck cycles.
        await asyncio.sleep(0.18)
        # Spurious wake without revision change must also NOT retry auth.
        plugin._signal_wake()
        await asyncio.sleep(0.08)

        status_paused = await plugin.provides["mail_calendar.status.v1"]({}, None)
        assert status_paused["auth_paused"] is True
        if scenario == "imap_auth_secret_fix":
            assert imap_attempts == 1
            assert caldav_attempts == 0
            assert status_paused["imap_auth_paused"] is True
            assert status_paused["caldav_auth_paused"] is False
            assert status_paused["last_imap_error"] == "imap_auth_failed"
        else:
            assert caldav_attempts == 1
            assert imap_attempts == 0
            assert status_paused["caldav_auth_paused"] is True
            assert status_paused["imap_auth_paused"] is False

        # Updating token_revision or settings_revision clears the pause and resumes.
        if scenario == "caldav_403_settings_fix":
            await plugin.provides["mail_calendar.settings.update.v1"](
                {
                    "request_id": "set-fix",
                    "expected_resource_revision": "s2",
                    "caldav_url": f"https://mail.example.org{accept_caldav_path}",
                },
                None,
            )
            await _wait_for(lambda: caldav_attempts >= 2)
        else:
            new_rev = await _mutate_managed_secret(
                conn_dir,
                expected_revision=token_rev,
                secret="good-secret",
            )
            assert new_rev == "m3"
            if scenario == "imap_auth_secret_fix":
                await _wait_for(lambda: imap_attempts >= 2)
            else:
                await _wait_for(lambda: caldav_attempts >= 2)

        await _wait_for(
            lambda: (
                not plugin._service.status({})["auth_paused"]
                and plugin._service.status({})["last_error"] is None
            )
        )
        status_resumed = await plugin.provides["mail_calendar.status.v1"]({}, None)
        assert status_resumed["auth_paused"] is False
        assert status_resumed["caldav_auth_paused"] is False
        assert status_resumed["imap_auth_paused"] is False
    finally:
        await plugin.close()
        if run_task is not None:
            await run_task


@pytest.mark.asyncio
async def test_partial_auth_failure_pauses_only_failing_channel_and_recovers(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Part 1: CalDAV fails with 401 while IMAP succeeds; manual check_connection recovers.
    conn_dir = tmp_path / "conn-partial-caldav"
    monkeypatch.setenv("MAIL_CAL_CONN_DIR", str(conn_dir))
    token_rev = await _mutate_managed_secret(
        conn_dir,
        expected_revision="m1",
        secret=json.dumps({"caldav_password": "bad-cal", "imap_password": "good-imap"}),
    )

    plugin = create(
        {"connection_dir_env": "MAIL_CAL_CONN_DIR"},
        cast(Any, _make_env(tmp_path / "state-partial-caldav")),
    )
    _speed_up_managed_poll_interval(plugin, monkeypatch)

    caldav_attempts = 0
    imap_attempts = 0
    caldav_allow = False

    def caldav_handler(request: httpx.Request) -> httpx.Response:
        nonlocal caldav_attempts
        caldav_attempts += 1
        if not caldav_allow:
            return httpx.Response(401, text="Unauthorized")
        if request.method == "PROPFIND":
            return httpx.Response(
                207,
                text='<d:multistatus xmlns:d="DAV:"><d:response><d:propstat><d:prop>'
                "<d:displayname>Personal</d:displayname>"
                "</d:prop></d:propstat></d:response></d:multistatus>",
            )
        return httpx.Response(207, text=_caldav_multistatus())

    class CountingImapConnection(SpyImapConnection):
        def login(self, username: str, password: str) -> tuple[str, list[bytes]]:
            nonlocal imap_attempts
            imap_attempts += 1
            return super().login(username, password)

    plugin._caldav_client._transport = httpx.MockTransport(caldav_handler)
    plugin._imap_client._connection_factory = lambda *_args: CountingImapConnection({})

    await plugin.open()
    run_task: asyncio.Task[None] | None = None
    try:
        await plugin.provides["mail_calendar.settings.update.v1"](
            {
                "request_id": "set-both",
                "expected_resource_revision": "s1",
                "caldav_enabled": True,
                "caldav_url": "https://mail.example.org/SOGo/dav/user@example.org/Calendar/personal/",
                "caldav_username": "user@example.org",
                "imap_enabled": True,
                "imap_host": "imap.example.org",
                "imap_username": "user@example.org",
                "poll_interval_seconds": 60,
            },
            None,
        )

        run_task = asyncio.create_task(plugin.run())
        await _wait_for(lambda: imap_attempts >= 3)

        assert caldav_attempts == 1
        st = await plugin.provides["mail_calendar.status.v1"]({}, None)
        assert st["auth_paused"] is True
        assert st["caldav_auth_paused"] is True
        assert st["imap_auth_paused"] is False
        assert st["last_caldav_error"] == "caldav_auth_failed"
        assert st["last_imap_error"] is None

        # Manual check_connection succeeding clears CalDAV pause and resumes background polling.
        caldav_allow = True
        chk = await plugin.provides["mail_calendar.connection.check.v1"]({}, None)
        assert chk["ok"] is True
        attempts_after_check = caldav_attempts
        await _wait_for(lambda: caldav_attempts > attempts_after_check)
        st_recovered = await plugin.provides["mail_calendar.status.v1"]({}, None)
        assert st_recovered["auth_paused"] is False
        assert st_recovered["caldav_auth_paused"] is False
        assert st_recovered["imap_auth_paused"] is False
    finally:
        await plugin.close()
        if run_task is not None:
            await run_task

    # Part 2: CalDAV succeeds while IMAP hits generic IMAP4.error("NO"); token update recovers.
    conn_dir_2 = tmp_path / "conn-partial-imap"
    monkeypatch.setenv("MAIL_CAL_CONN_DIR", str(conn_dir_2))
    token_rev = await _mutate_managed_secret(
        conn_dir_2,
        expected_revision="m1",
        secret=json.dumps({"caldav_password": "good-cal", "imap_password": "bad-imap"}),
    )

    plugin2 = create(
        {"connection_dir_env": "MAIL_CAL_CONN_DIR"},
        cast(Any, _make_env(tmp_path / "state-partial-imap")),
    )
    _speed_up_managed_poll_interval(plugin2, monkeypatch)

    caldav_attempts_2 = 0
    imap_attempts_2 = 0

    def caldav_ok_handler(_request: httpx.Request) -> httpx.Response:
        nonlocal caldav_attempts_2
        caldav_attempts_2 += 1
        return httpx.Response(207, text=_caldav_multistatus())

    class ImapBadPassConnection(SpyImapConnection):
        def login(self, username: str, password: str) -> tuple[str, list[bytes]]:
            nonlocal imap_attempts_2
            imap_attempts_2 += 1
            if password != "good-imap":
                raise imaplib.IMAP4.error("NO")
            return super().login(username, password)

    plugin2._caldav_client._transport = httpx.MockTransport(caldav_ok_handler)
    plugin2._imap_client._connection_factory = lambda *_args: ImapBadPassConnection({})

    await plugin2.open()
    run_task_2: asyncio.Task[None] | None = None
    try:
        await plugin2.provides["mail_calendar.settings.update.v1"](
            {
                "request_id": "set-both-2",
                "expected_resource_revision": "s1",
                "caldav_enabled": True,
                "caldav_url": "https://mail.example.org/SOGo/dav/user@example.org/Calendar/personal/",
                "caldav_username": "user@example.org",
                "imap_enabled": True,
                "imap_host": "imap.example.org",
                "imap_username": "user@example.org",
                "poll_interval_seconds": 60,
            },
            None,
        )

        run_task_2 = asyncio.create_task(plugin2.run())
        await _wait_for(lambda: caldav_attempts_2 >= 3)

        assert imap_attempts_2 == 1
        st2 = await plugin2.provides["mail_calendar.status.v1"]({}, None)
        assert st2["auth_paused"] is True
        assert st2["caldav_auth_paused"] is False
        assert st2["imap_auth_paused"] is True
        assert st2["last_imap_error"] == "imap_auth_failed"
        assert st2["last_caldav_error"] is None

        await _mutate_managed_secret(
            conn_dir_2,
            expected_revision=token_rev,
            secret=json.dumps(
                {"caldav_password": "good-cal", "imap_password": "good-imap"}
            ),
        )
        await _wait_for(lambda: imap_attempts_2 >= 2)
        await _wait_for(lambda: not plugin2._service.status({})["auth_paused"])
        st2_ok = await plugin2.provides["mail_calendar.status.v1"]({}, None)
        assert st2_ok["auth_paused"] is False
        assert st2_ok["caldav_auth_paused"] is False
        assert st2_ok["imap_auth_paused"] is False
    finally:
        await plugin2.close()
        if run_task_2 is not None:
            await run_task_2


@pytest.mark.asyncio
async def test_mail_identity_scan_and_persisted_delivery(tmp_path: Path) -> None:
    server_epoch = b"42"
    username = "alice"
    mailbox: dict[str, dict[str, Any]] = {}
    for i in range(1, 5):
        headers, raw = _raw_email(
            sender="cto@example.org" if i == 2 else "news@example.org",
            subject=f"letter {i}",
            body="text",
            message_id=f"<{i}@example.org>",
        )
        mailbox[str(i)] = {"flags": set(), "headers": headers, "raw": raw}

    class Inbox(SpyImapConnection):
        def response(self, code: str) -> tuple[str, list[bytes]]:
            assert code == "UIDVALIDITY"
            return code, [server_epoch]

    attempts: list[dict[str, Any]] = []

    async def publish(
        payload: dict[str, Any], _context: CallContext | None
    ) -> dict[str, Any]:
        attempts.append(payload)
        if len(attempts) == 1:
            raise OSError("lost acknowledgement")
        return {"ok": True}

    store = MailCalendarStore(tmp_path)
    store.open()

    def connect() -> MailCalendarService:
        cfg = parse_config(
            {
                "imap_host": "imap.example.org",
                "imap_username": username,
                "imap_enabled": True,
                "caldav_enabled": False,
                "important_senders": ["cto@example.org"],
                "max_mail_per_poll": 1,
            }
        )
        return MailCalendarService(
            cfg,
            CalDavClient(cfg),
            ImapReadOnlyClient(cfg, connection_factory=lambda *_: Inbox(mailbox)),
            store,
            static_secret="test",
            suggestions_publish=publish,
        )

    svc = connect()
    original = (await svc.mail_search({"sender": "cto@example.org"}))["messages"][0]
    await svc.poll_once({}, None)  # first page contains an uninteresting message
    with pytest.raises(ServiceError, match="Не удалось доставить"):
        await svc.poll_once({}, None)
    mailbox["2"]["flags"].add("\\Seen")
    store.close()
    store.open()
    restarted = connect()
    await restarted.poll_once({}, None)
    assert len(attempts) == 2 and attempts[0] == attempts[1]
    assert original["mailbox_ref"] in attempts[-1]["actions"][0]["prompt"]
    ref = {"uid": "2", "mailbox_ref": original["mailbox_ref"]}
    assert (await restarted.mail_read(ref))["body"] == "text"
    with pytest.raises(ServiceError) as legacy:
        await restarted.mail_read({"uid": "2"})
    assert legacy.value.code == "imap_unbound_uid"

    for username, server_epoch in [("alice", b"43"), ("bob", b"42")]:
        mailbox["2"]["flags"].clear()
        changed = connect()
        with pytest.raises(ServiceError) as stale:
            await changed.mail_read(ref)
        assert stale.value.code == "imap_mailbox_changed"
        await changed.poll_once({}, None)
        await changed.poll_once({}, None)
        assert attempts[-1]["dedupe_key"] != attempts[0]["dedupe_key"]
    assert len({p["dedupe_key"] for p in attempts}) == 3
    store.close()


def test_legacy_cache_migration_and_unexpanded_series(tmp_path: Path) -> None:
    with sqlite3.connect(tmp_path / "mail_calendar.sqlite3") as conn:
        conn.execute(
            "CREATE TABLE alerted_meetings(meeting_key TEXT PRIMARY KEY, dedupe_key TEXT NOT NULL, alerted_at TEXT NOT NULL)"
        )
        conn.execute(
            "INSERT INTO alerted_meetings VALUES ('event', 'key', 'yesterday')"
        )
        conn.execute(
            "CREATE TABLE seen_mail_uids(folder TEXT, uid TEXT, seen_at TEXT, PRIMARY KEY(folder, uid))"
        )
        conn.execute("INSERT INTO seen_mail_uids VALUES ('INBOX', '123', 'yesterday')")
    store = MailCalendarStore(tmp_path)
    store.open()
    assert not store.is_mail_seen("new-account", "123")
    assert not store.is_meeting_alerted("event", "revision-a")
    store.mark_meeting_alerted("event", "key", "revision-a")
    store.close()
    store.open()
    assert store.is_meeting_alerted("event", "revision-a")
    store.close()

    ics = "BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nUID:series\r\nDTSTART:20261123T120000Z\r\nRRULE:FREQ=WEEKLY\r\nEND:VEVENT\r\nEND:VCALENDAR"
    with pytest.raises(ServiceError) as unexpanded:
        parse_icalendar_events(ics, require_expanded=True)
    assert unexpanded.value.code == "caldav_unexpanded_series"
