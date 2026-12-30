"""SQLite persistence for mail/calendar poll state, deduplication, and receipts."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, cast

from serafima_plugin_api import JsonObject, ServiceError
from serafima_plugin_sdk.sqlite_store import (
    CommandReceiptStore,
    immediate_transaction,
    open_plugin_sqlite,
)

_MAX_ALERTED_MEETINGS = 1024


@dataclass(frozen=True, slots=True)
class PendingMailDelivery:
    mailbox_ref: str
    uid: str
    kind: Literal["memory", "card"]
    payload: JsonObject


class MailCalendarStore:
    def __init__(self, state_dir: Path) -> None:
        self._dir = state_dir
        self._db_path = state_dir / "mail_calendar.sqlite3"
        self._conn: sqlite3.Connection | None = None
        self._receipts = CommandReceiptStore()

    def open(self) -> None:
        if self._conn is not None:
            return
        conn = open_plugin_sqlite(self._db_path)
        with immediate_transaction(conn):
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS poll_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS alerted_meetings (
                    meeting_key TEXT PRIMARY KEY,
                    dedupe_key TEXT NOT NULL,
                    alerted_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS processed_mail (
                    mailbox_ref TEXT NOT NULL,
                    uid TEXT NOT NULL,
                    seen_at TEXT NOT NULL,
                    PRIMARY KEY (mailbox_ref, uid)
                )
                """
            )
            # Historical UID markers lack account and UIDVALIDITY; assigning them to a new
            # mailbox could hide unrelated messages during the first scan.
            conn.execute("DROP TABLE IF EXISTS seen_mail_uids")
            if "revision" not in {
                row[1] for row in conn.execute("PRAGMA table_info(alerted_meetings)")
            }:
                conn.execute("ALTER TABLE alerted_meetings ADD COLUMN revision TEXT")
            conn.execute(
                """CREATE TABLE IF NOT EXISTS imap_scan (
                    singleton INTEGER PRIMARY KEY CHECK(singleton = 1), mailbox_ref TEXT NOT NULL,
                    last_uid INTEGER NOT NULL
                )"""
            )
            conn.execute(
                """CREATE TABLE IF NOT EXISTS pending_mail (
                    mailbox_ref TEXT NOT NULL, uid TEXT NOT NULL, kind TEXT NOT NULL,
                    payload TEXT NOT NULL, PRIMARY KEY (mailbox_ref, uid, kind)
                )"""
            )
            self._receipts.ensure_schema(conn, clear_stale_pending=True)
        self._conn = conn

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def _require(self) -> sqlite3.Connection:
        if self._conn is None:
            raise ServiceError(
                "mail_calendar_unavailable",
                "Хранилище почты и календаря не открыто",
                {},
            )
        return self._conn

    def record_poll(
        self,
        *,
        calendar_events: int,
        calendar_published: int,
        mail_checked: int,
        mail_recorded: int,
        error: str | None = None,
        caldav_error: str | None = None,
        imap_error: str | None = None,
    ) -> None:
        conn = self._require()
        now_iso = datetime.now(UTC).isoformat()
        payload = json.dumps(
            {
                "last_poll_at": now_iso,
                "last_calendar_events": calendar_events,
                "last_calendar_published": calendar_published,
                "last_mail_checked": mail_checked,
                "last_mail_recorded": mail_recorded,
                "last_error": error,
                "last_caldav_error": caldav_error,
                "last_imap_error": imap_error,
            },
            ensure_ascii=False,
        )
        with immediate_transaction(conn):
            conn.execute(
                """
                INSERT INTO poll_meta(key, value) VALUES ('status', ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (payload,),
            )

    def get_status_meta(self) -> JsonObject:
        conn = self._require()
        row = conn.execute(
            "SELECT value FROM poll_meta WHERE key = 'status'"
        ).fetchone()
        if row is None:
            return {
                "last_poll_at": None,
                "last_calendar_events": 0,
                "last_calendar_published": 0,
                "last_mail_checked": 0,
                "last_mail_recorded": 0,
                "last_error": None,
                "last_caldav_error": None,
                "last_imap_error": None,
            }
        return cast(JsonObject, json.loads(cast(str, row["value"])))

    def is_meeting_alerted(self, meeting_key: str, revision: str) -> bool:
        conn = self._require()
        row = conn.execute(
            "SELECT 1 FROM alerted_meetings WHERE meeting_key = ? AND revision = ?",
            (meeting_key, revision),
        ).fetchone()
        return row is not None

    def mark_meeting_alerted(
        self, meeting_key: str, dedupe_key: str, revision: str
    ) -> None:
        conn = self._require()
        now_iso = datetime.now(UTC).isoformat()
        with immediate_transaction(conn):
            conn.execute(
                """
                INSERT INTO alerted_meetings(meeting_key, dedupe_key, alerted_at, revision)
                VALUES (?, ?, ?, ?) ON CONFLICT(meeting_key) DO UPDATE SET
                revision = excluded.revision, alerted_at = excluded.alerted_at
                """,
                (meeting_key, dedupe_key, now_iso, revision),
            )
            conn.execute(
                """
                DELETE FROM alerted_meetings
                WHERE rowid IN (
                    SELECT rowid FROM alerted_meetings
                    ORDER BY rowid DESC
                    LIMIT -1 OFFSET ?
                )
                """,
                (_MAX_ALERTED_MEETINGS,),
            )

    def forget_closed_meetings(self, closed_keys: list[str]) -> None:
        conn = self._require()
        with immediate_transaction(conn):
            conn.executemany(
                "DELETE FROM alerted_meetings WHERE dedupe_key = ?",
                [(key,) for key in closed_keys],
            )

    def scan_cursor(self) -> tuple[str, int] | None:
        row = (
            self._require()
            .execute("SELECT mailbox_ref, last_uid FROM imap_scan WHERE singleton=1")
            .fetchone()
        )
        return (row[0], row[1]) if row else None

    def advance_scan(self, mailbox_ref: str, uid: str) -> None:
        conn = self._require()
        with immediate_transaction(conn):
            conn.execute(
                "INSERT OR REPLACE INTO imap_scan(singleton, mailbox_ref, last_uid) VALUES(1, ?, ?)",
                (mailbox_ref, int(uid)),
            )

    def is_mail_seen(self, mailbox_ref: str, uid: str) -> bool:
        conn = self._require()
        row = conn.execute(
            "SELECT 1 FROM processed_mail WHERE mailbox_ref = ? AND uid = ?",
            (mailbox_ref, uid),
        ).fetchone()
        return row is not None

    def pending_deliveries(self, mailbox_ref: str) -> list[PendingMailDelivery]:
        rows = self._require().execute(
            "SELECT uid, kind, payload FROM pending_mail WHERE mailbox_ref = ? ORDER BY rowid",
            (mailbox_ref,),
        )
        return [
            PendingMailDelivery(mailbox_ref, row[0], row[1], json.loads(row[2]))
            for row in rows
        ]

    def acknowledge(self, item: PendingMailDelivery) -> None:
        conn = self._require()
        with immediate_transaction(conn):
            conn.execute(
                "DELETE FROM pending_mail WHERE mailbox_ref = ? AND uid = ? AND kind = ?",
                (item.mailbox_ref, item.uid, item.kind),
            )

    def stage_mail(
        self,
        mailbox_ref: str,
        uid: str,
        *,
        memory: JsonObject | None,
        card: JsonObject | None,
    ) -> None:
        conn = self._require()
        now_iso = datetime.now(UTC).isoformat()
        with immediate_transaction(conn):
            inserted = conn.execute(
                """
                INSERT OR IGNORE INTO processed_mail(mailbox_ref, uid, seen_at)
                VALUES (?, ?, ?)
                """,
                (mailbox_ref, uid, now_iso),
            )
            if not inserted.rowcount:
                return
            conn.executemany(
                "INSERT OR IGNORE INTO pending_mail VALUES (?, ?, ?, ?)",
                [
                    (mailbox_ref, uid, kind, json.dumps(payload))
                    for kind, payload in (("memory", memory), ("card", card))
                    if payload is not None
                ],
            )

    def save_receipt(
        self, request_id: str, response: JsonObject, *, fingerprint: str = ""
    ) -> None:
        conn = self._require()
        with immediate_transaction(conn):
            self._receipts.save(conn, request_id, response, fingerprint=fingerprint)

    def lookup_receipt(self, request_id: str) -> JsonObject:
        conn = self._require()
        exists, _, receipt = self._receipts.lookup(conn, request_id)
        if not exists or receipt is None:
            return {"found": False, "receipt": None}
        return {"found": True, "receipt": receipt}
