"""SQLite persistence for Sentry poller state, seen issues, and command receipts."""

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


class SentryStore:
    def __init__(self, state_dir: Path) -> None:
        self._dir = state_dir
        self._db_path = state_dir / "sentry.sqlite3"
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
                CREATE TABLE IF NOT EXISTS seen_issues (
                    issue_id TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    level TEXT NOT NULL,
                    count INTEGER NOT NULL,
                    last_seen TEXT NOT NULL,
                    fingerprint TEXT NOT NULL,
                    revision_key TEXT NOT NULL,
                    is_unhandled INTEGER NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            columns = {
                row["name"] for row in conn.execute("PRAGMA table_info(seen_issues)")
            }
            if "first_signal" not in columns:
                conn.execute("ALTER TABLE seen_issues ADD COLUMN first_signal TEXT")
            self._receipts.ensure_schema(conn, clear_stale_pending=True)
        self._conn = conn

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def _require(self) -> sqlite3.Connection:
        if self._conn is None:
            raise ServiceError("sentry_unavailable", "Хранилище Sentry не открыто", {})
        return self._conn

    def poll_cursor(self, scope: str) -> str | None:
        row = (
            self._require()
            .execute("SELECT value FROM poll_meta WHERE key = ?", (scope,))
            .fetchone()
        )
        return str(row["value"]) if row is not None else None

    def save_poll_cursors(self, cursors: dict[str, str | None]) -> None:
        conn = self._require()
        with immediate_transaction(conn):
            for scope, cursor in cursors.items():
                if cursor is None:
                    conn.execute("DELETE FROM poll_meta WHERE key = ?", (scope,))
                else:
                    conn.execute(
                        "INSERT OR REPLACE INTO poll_meta(key, value) VALUES (?, ?)",
                        (scope, cursor),
                    )

    def record_poll(
        self,
        *,
        polled: int,
        published: int,
        skipped_silent: int,
        resolved: int,
        error: str | None = None,
    ) -> None:
        conn = self._require()
        now_iso = datetime.now(UTC).isoformat()
        payload = json.dumps(
            {
                "last_poll_at": now_iso,
                "last_polled": polled,
                "last_published": published,
                "last_skipped_silent": skipped_silent,
                "last_resolved": resolved,
                "last_error": error,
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
                "last_polled": 0,
                "last_published": 0,
                "last_skipped_silent": 0,
                "last_resolved": 0,
                "last_error": None,
            }
        return cast(JsonObject, json.loads(cast(str, row["value"])))

    def get_seen_issue(self, issue_id: str) -> JsonObject | None:
        conn = self._require()
        row = conn.execute(
            """
            SELECT issue_id, status, level, count, last_seen,
                   fingerprint, revision_key, is_unhandled, first_signal, updated_at
            FROM seen_issues WHERE issue_id = ?
            """,
            (issue_id,),
        ).fetchone()
        if row is None:
            return None
        return {
            "issue_id": cast(str, row["issue_id"]),
            "status": cast(str, row["status"]),
            "level": cast(str, row["level"]),
            "count": int(row["count"]),
            "last_seen": cast(str, row["last_seen"]),
            "fingerprint": cast(str, row["fingerprint"]),
            "first_signal": cast(str | None, row["first_signal"]),
            "revision_key": cast(str, row["revision_key"]),
            "is_unhandled": bool(row["is_unhandled"]),
            "updated_at": cast(str, row["updated_at"]),
        }

    def upsert_seen_issue(
        self,
        *,
        issue_id: str,
        status: str,
        level: str,
        count: int,
        last_seen: str,
        fingerprint: str,
        revision_key: str,
        is_unhandled: bool,
        first_signal: str = "observed",
    ) -> None:
        conn = self._require()
        now_iso = datetime.now(UTC).isoformat()
        with immediate_transaction(conn):
            conn.execute(
                """
                INSERT INTO seen_issues (
                    issue_id, status, level, count, last_seen,
                    fingerprint, revision_key, is_unhandled, updated_at, first_signal
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(issue_id) DO UPDATE SET
                    status = excluded.status,
                    level = excluded.level,
                    count = excluded.count,
                    last_seen = excluded.last_seen,
                    fingerprint = excluded.fingerprint,
                    revision_key = excluded.revision_key,
                    is_unhandled = excluded.is_unhandled,
                    first_signal = excluded.first_signal,
                    updated_at = excluded.updated_at
                """,
                (
                    issue_id,
                    status,
                    level,
                    count,
                    last_seen,
                    fingerprint,
                    revision_key,
                    int(is_unhandled),
                    now_iso,
                    first_signal,
                ),
            )

    def save_receipt(
        self, request_id: str, response: JsonObject, *, fingerprint: str = ""
    ) -> None:
        conn = self._require()
        with immediate_transaction(conn):
            self._receipts.save(conn, request_id, response, fingerprint=fingerprint)

    def check_receipt(
        self,
        request_id: str,
        fingerprint: str,
        *,
        conflict_message: str,
        in_progress_message: str,
    ) -> JsonObject | None:
        conn = self._require()
        return self._receipts.check(
            conn,
            request_id,
            fingerprint,
            conflict_message=conflict_message,
            in_progress_message=in_progress_message,
        )

    def reserve_receipt(
        self,
        request_id: str,
        fingerprint: str,
        *,
        conflict_message: str,
        in_progress_message: str,
    ) -> JsonObject | None:
        conn = self._require()
        return self._receipts.reserve(
            conn,
            request_id,
            fingerprint,
            conflict_message=conflict_message,
            in_progress_message=in_progress_message,
        )

    def finalize_receipt(
        self, request_id: str, fingerprint: str, response: JsonObject
    ) -> None:
        conn = self._require()
        self._receipts.finalize(conn, request_id, fingerprint, response)

    def clear_receipt(self, request_id: str, fingerprint: str = "") -> None:
        conn = self._require()
        self._receipts.clear_pending(conn, request_id, fingerprint)

    def lookup_entry(
        self, request_id: str
    ) -> tuple[bool, str | None, JsonObject | None]:
        conn = self._require()
        return self._receipts.lookup(conn, request_id)

    def lookup_receipt(self, request_id: str) -> JsonObject:
        exists, _, receipt = self.lookup_entry(request_id)
        if not exists or receipt is None:
            return {"found": False, "receipt": None}
        return {"found": True, "receipt": receipt}
