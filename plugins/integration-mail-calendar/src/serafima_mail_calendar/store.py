"""SQLite persistence for mail/calendar poll state, deduplication, and receipts."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

from serafima_plugin_api import JsonObject, ServiceError
from serafima_plugin_sdk.sqlite_store import (
    CommandReceiptStore,
    immediate_transaction,
    open_plugin_sqlite,
)

_MAX_ALERTED_MEETINGS = 1024
_MAX_SEEN_MAIL_UIDS = 2048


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
                CREATE TABLE IF NOT EXISTS seen_mail_uids (
                    folder TEXT NOT NULL,
                    uid TEXT NOT NULL,
                    seen_at TEXT NOT NULL,
                    PRIMARY KEY (folder, uid)
                )
                """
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

    def is_meeting_alerted(self, meeting_key: str) -> bool:
        conn = self._require()
        row = conn.execute(
            "SELECT 1 FROM alerted_meetings WHERE meeting_key = ?",
            (meeting_key,),
        ).fetchone()
        return row is not None

    def mark_meeting_alerted(self, meeting_key: str, dedupe_key: str) -> None:
        conn = self._require()
        now_iso = datetime.now(UTC).isoformat()
        with immediate_transaction(conn):
            conn.execute(
                """
                INSERT OR IGNORE INTO alerted_meetings(meeting_key, dedupe_key, alerted_at)
                VALUES (?, ?, ?)
                """,
                (meeting_key, dedupe_key, now_iso),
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

    def is_mail_seen(self, folder: str, uid: str) -> bool:
        conn = self._require()
        row = conn.execute(
            "SELECT 1 FROM seen_mail_uids WHERE folder = ? AND uid = ?",
            (folder, uid),
        ).fetchone()
        return row is not None

    def mark_mail_seen(self, folder: str, uid: str) -> None:
        conn = self._require()
        now_iso = datetime.now(UTC).isoformat()
        with immediate_transaction(conn):
            conn.execute(
                """
                INSERT OR IGNORE INTO seen_mail_uids(folder, uid, seen_at)
                VALUES (?, ?, ?)
                """,
                (folder, uid, now_iso),
            )
            conn.execute(
                """
                DELETE FROM seen_mail_uids
                WHERE rowid IN (
                    SELECT rowid FROM seen_mail_uids
                    ORDER BY rowid DESC
                    LIMIT -1 OFFSET ?
                )
                """,
                (_MAX_SEEN_MAIL_UIDS,),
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
