"""SQLite persistence for Jira poller status and idempotent command receipts."""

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


class JiraStore:
    def __init__(self, state_dir: Path) -> None:
        self._dir = state_dir
        self._db_path = state_dir / "jira.sqlite3"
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
            self._receipts.ensure_schema(conn, clear_stale_pending=True)
        self._conn = conn

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def _require(self) -> sqlite3.Connection:
        if self._conn is None:
            raise ServiceError("jira_unavailable", "Хранилище Jira не открыто", {})
        return self._conn

    def poll_offset(self, scope: str) -> int:
        row = (
            self._require()
            .execute("SELECT value FROM poll_meta WHERE key = 'cursor'")
            .fetchone()
        )
        if row is None:
            return 0
        saved = json.loads(row["value"])
        return int(saved["offset"]) if saved["scope"] == scope else 0

    def save_poll_offset(self, scope: str, offset: int) -> None:
        conn = self._require()
        with immediate_transaction(conn):
            conn.execute(
                "INSERT INTO poll_meta(key, value) VALUES ('cursor', ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (json.dumps({"scope": scope, "offset": offset}),),
            )

    def record_poll(
        self,
        *,
        polled: int,
        published: int,
        skipped_done: int,
        error: str | None = None,
    ) -> None:
        conn = self._require()
        now_iso = datetime.now(UTC).isoformat()
        payload = json.dumps(
            {
                "last_poll_at": now_iso,
                "last_polled": polled,
                "last_published": published,
                "last_skipped_done": skipped_done,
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
                "last_skipped_done": 0,
                "last_error": None,
            }
        return cast(JsonObject, json.loads(cast(str, row["value"])))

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
