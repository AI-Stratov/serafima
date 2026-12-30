"""SQLite WAL store for Telegram digest window, cursors, status, and receipts."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from dataclasses import dataclass
from typing import Literal, cast

from serafima_plugin_api import JsonObject, ServiceError
from serafima_plugin_sdk.sqlite_store import (
    CommandReceiptStore,
    immediate_transaction,
    open_plugin_sqlite,
)


type DeliveryKind = Literal["memory", "card"]


@dataclass(frozen=True, slots=True)
class PendingDelivery:
    chat_id: str
    message_id: int
    kind: DeliveryKind
    payload: JsonObject


class TelegramStore:
    def __init__(self, state_dir: Path) -> None:
        self._dir = Path(state_dir)
        self._db_path = self._dir / "telegram.sqlite3"
        self._conn: sqlite3.Connection | None = None
        self._receipts = CommandReceiptStore()

    @property
    def db_path(self) -> Path:
        return self._db_path

    def open(self) -> None:
        if self._conn is not None:
            return
        conn = open_plugin_sqlite(self._db_path, secure_delete=True)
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
                CREATE TABLE IF NOT EXISTS chat_cursors (
                    chat_id TEXT PRIMARY KEY,
                    last_message_id INTEGER NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS digest_messages (
                    chat_id TEXT NOT NULL,
                    message_id INTEGER NOT NULL,
                    chat_title TEXT NOT NULL,
                    chat_mode TEXT NOT NULL,
                    sender_name TEXT NOT NULL,
                    sender_handle TEXT,
                    text TEXT NOT NULL,
                    occurred_at INTEGER NOT NULL,
                    mentioned INTEGER NOT NULL DEFAULT 0,
                    message_url TEXT,
                    stored_at TEXT NOT NULL,
                    PRIMARY KEY (chat_id, message_id)
                )
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_digest_chat_time
                ON digest_messages (chat_id, occurred_at DESC, message_id DESC)
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_digest_time
                ON digest_messages (occurred_at DESC, message_id DESC)
                """
            )
            conn.execute(
                """CREATE TABLE IF NOT EXISTS pending_deliveries (
                    chat_id TEXT NOT NULL, message_id INTEGER NOT NULL,
                    kind TEXT NOT NULL, payload TEXT NOT NULL,
                    PRIMARY KEY (chat_id, message_id, kind)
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
                "telegram_unavailable", "Хранилище Telegram не открыто", {}
            )
        return self._conn

    def get_cursor(self, chat_id: str) -> int:
        conn = self._require()
        row = conn.execute(
            "SELECT last_message_id FROM chat_cursors WHERE chat_id = ?",
            (chat_id,),
        ).fetchone()
        if row is None:
            return 0
        return int(cast(int, row["last_message_id"]))

    def save_message(
        self,
        *,
        chat_id: str,
        message_id: int,
        chat_title: str,
        chat_mode: str,
        sender_name: str,
        sender_handle: str | None,
        text: str,
        occurred_at_ms: int,
        mentioned: bool,
        message_url: str | None,
        deliveries: Sequence[tuple[DeliveryKind, JsonObject]],
    ) -> bool:
        conn = self._require()
        now_iso = datetime.now(UTC).isoformat()
        with immediate_transaction(conn):
            cursor = conn.execute(
                """
                INSERT OR IGNORE INTO digest_messages (
                    chat_id, message_id, chat_title, chat_mode, sender_name,
                    sender_handle, text, occurred_at, mentioned, message_url, stored_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    chat_id,
                    int(message_id),
                    chat_title,
                    chat_mode,
                    sender_name,
                    sender_handle,
                    text,
                    int(occurred_at_ms),
                    1 if mentioned else 0,
                    message_url,
                    now_iso,
                ),
            )
            is_new = cursor.rowcount > 0
            if is_new:
                conn.executemany(
                    "INSERT INTO pending_deliveries VALUES (?, ?, ?, ?)",
                    [
                        (chat_id, message_id, kind, json.dumps(payload))
                        for kind, payload in deliveries
                    ],
                )
            conn.execute(
                """
                INSERT INTO chat_cursors(chat_id, last_message_id, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(chat_id) DO UPDATE SET
                    last_message_id = MAX(chat_cursors.last_message_id, excluded.last_message_id),
                    updated_at = excluded.updated_at
                """,
                (chat_id, message_id, now_iso),
            )

            return is_new

    def pending_deliveries(self, chat_id: str) -> list[PendingDelivery]:
        rows = self._require().execute(
            "SELECT message_id, kind, payload FROM pending_deliveries "
            "WHERE chat_id = ? ORDER BY message_id, kind",
            (chat_id,),
        )
        return [
            PendingDelivery(
                chat_id, row["message_id"], row["kind"], json.loads(row["payload"])
            )
            for row in rows
        ]

    def acknowledge(self, delivery: PendingDelivery) -> None:
        conn = self._require()
        with immediate_transaction(conn):
            conn.execute(
                "DELETE FROM pending_deliveries WHERE chat_id = ? AND message_id = ? AND kind = ?",
                (delivery.chat_id, delivery.message_id, delivery.kind),
            )

    def prune_old_messages(self, min_occurred_at_ms: int) -> int:
        conn = self._require()
        with immediate_transaction(conn):
            cursor = conn.execute(
                "DELETE FROM digest_messages WHERE occurred_at < ?",
                (int(min_occurred_at_ms),),
            )
            return int(cursor.rowcount)

    @staticmethod
    def _row_to_message(row: sqlite3.Row) -> JsonObject:
        occurred_ms = int(cast(int, row["occurred_at"]))
        occurred_iso = datetime.fromtimestamp(occurred_ms / 1000.0, tz=UTC).isoformat()
        item: JsonObject = {
            "chat_id": cast(str, row["chat_id"]),
            "chat_title": cast(str, row["chat_title"]),
            "chat_mode": cast(str, row["chat_mode"]),
            "message_id": int(cast(int, row["message_id"])),
            "sender_name": cast(str, row["sender_name"]),
            "text": cast(str, row["text"]),
            "occurred_at_ms": occurred_ms,
            "occurred_at": occurred_iso,
            "mentioned": bool(row["mentioned"]),
        }
        if row["sender_handle"] is not None:
            item["sender_handle"] = cast(str, row["sender_handle"])
        if row["message_url"] is not None:
            item["message_url"] = cast(str, row["message_url"])
        return item

    def query_digest(
        self,
        allowed_chat_ids: Sequence[str],
        *,
        min_occurred_at_ms: int,
        limit: int,
    ) -> list[JsonObject]:
        if not allowed_chat_ids:
            return []
        conn = self._require()
        placeholders = ",".join("?" for _ in allowed_chat_ids)
        params: list[object] = [*allowed_chat_ids, int(min_occurred_at_ms), int(limit)]
        rows = conn.execute(
            f"""
            SELECT chat_id, message_id, chat_title, chat_mode, sender_name,
                   sender_handle, text, occurred_at, mentioned, message_url
            FROM digest_messages
            WHERE chat_id IN ({placeholders}) AND occurred_at >= ?
            ORDER BY occurred_at DESC, message_id DESC
            LIMIT ?
            """,
            params,
        ).fetchall()
        return [self._row_to_message(row) for row in rows]

    def search_messages(
        self,
        allowed_chat_ids: Sequence[str],
        query: str,
        *,
        limit: int,
    ) -> list[JsonObject]:
        if not allowed_chat_ids or not query.strip():
            return []
        conn = self._require()
        needle = query.strip().casefold()
        placeholders = ",".join("?" for _ in allowed_chat_ids)
        rows = conn.execute(
            f"""
            SELECT chat_id, message_id, chat_title, chat_mode, sender_name,
                   sender_handle, text, occurred_at, mentioned, message_url
            FROM digest_messages
            WHERE chat_id IN ({placeholders})
            ORDER BY occurred_at DESC, message_id DESC
            LIMIT 5000
            """,
            list(allowed_chat_ids),
        ).fetchall()
        matched: list[JsonObject] = []
        for row in rows:
            haystack = " ".join(
                part
                for part in (
                    cast(str, row["text"]),
                    cast(str, row["sender_name"]),
                    cast(str | None, row["sender_handle"]) or "",
                    cast(str, row["chat_title"]),
                )
                if part
            ).casefold()
            if needle in haystack:
                matched.append(self._row_to_message(row))
                if len(matched) >= limit:
                    break
        return matched

    def count_messages(self, allowed_chat_ids: Sequence[str] | None = None) -> int:
        conn = self._require()
        if allowed_chat_ids is None:
            row = conn.execute("SELECT COUNT(*) AS cnt FROM digest_messages").fetchone()
            return int(cast(int, row["cnt"])) if row is not None else 0
        if not allowed_chat_ids:
            return 0
        placeholders = ",".join("?" for _ in allowed_chat_ids)
        row = conn.execute(
            f"SELECT COUNT(*) AS cnt FROM digest_messages WHERE chat_id IN ({placeholders})",
            list(allowed_chat_ids),
        ).fetchone()
        return int(cast(int, row["cnt"])) if row is not None else 0

    def record_poll(
        self,
        *,
        polled_chats: int,
        ingested: int,
        urgent_published: int,
        memory_recorded: int,
        dropped_disallowed: int,
        error: str | None = None,
    ) -> None:
        conn = self._require()
        now_iso = datetime.now(UTC).isoformat()
        payload = json.dumps(
            {
                "last_poll_at": now_iso,
                "last_polled_chats": polled_chats,
                "last_ingested": ingested,
                "last_urgent_published": urgent_published,
                "last_memory_recorded": memory_recorded,
                "last_dropped_disallowed": dropped_disallowed,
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
                "last_polled_chats": 0,
                "last_ingested": 0,
                "last_urgent_published": 0,
                "last_memory_recorded": 0,
                "last_dropped_disallowed": 0,
                "last_error": None,
            }
        return cast(JsonObject, json.loads(cast(str, row["value"])))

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
