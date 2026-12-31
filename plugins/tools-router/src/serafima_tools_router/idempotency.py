"""SQLite idempotency guard preventing duplicate mutating tool calls after timeouts."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path
from typing import Literal, cast

from serafima_plugin_api.context import JsonObject, canonical_json
from serafima_plugin_sdk.sqlite_store import immediate_transaction, open_plugin_sqlite

GuardState = Literal["reserved", "succeeded", "ambiguous_timeout"]


def make_tool_intent_key(
    *,
    scope_id: str,
    tool_name: str,
    arguments: JsonObject,
) -> str:
    preimage = canonical_json(
        {
            "scope_id": scope_id,
            "tool_name": tool_name,
            "arguments": arguments,
        }
    )
    return hashlib.sha256(preimage.encode("utf-8")).hexdigest()


class ToolIdempotencyGuard:
    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path
        self._conn: sqlite3.Connection | None = None

    def open(self) -> sqlite3.Connection:
        if self._conn is not None:
            return self._conn
        conn = open_plugin_sqlite(self._db_path)
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS tool_idempotency (
                intent_key TEXT PRIMARY KEY,
                tool_name TEXT NOT NULL,
                state TEXT NOT NULL,
                result_json TEXT,
                created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
            )
            """
        )
        conn.commit()
        self._conn = conn
        return conn

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def reserve(self, intent_key: str, tool_name: str) -> tuple[
        Literal["execute", "cached", "blocked_ambiguous", "in_progress"],
        JsonObject | None,
    ]:
        conn = self.open()
        with immediate_transaction(conn):
            row = conn.execute(
                "SELECT state, result_json FROM tool_idempotency WHERE intent_key = ?",
                (intent_key,),
            ).fetchone()
            if row is not None:
                state = str(row["state"])
                if state == "succeeded" and isinstance(row["result_json"], str):
                    return "cached", cast(JsonObject, json.loads(row["result_json"]))
                if state == "ambiguous_timeout":
                    return "blocked_ambiguous", None
                return "in_progress", None
            conn.execute(
                "INSERT INTO tool_idempotency(intent_key, tool_name, state) VALUES (?, ?, 'reserved')",
                (intent_key, tool_name),
            )
            return "execute", None

    def record_success(self, intent_key: str, result: JsonObject) -> None:
        conn = self.open()
        with immediate_transaction(conn):
            conn.execute(
                "UPDATE tool_idempotency SET state = 'succeeded', result_json = ? WHERE intent_key = ?",
                (canonical_json(result), intent_key),
            )

    def record_ambiguous(self, intent_key: str) -> None:
        conn = self.open()
        with immediate_transaction(conn):
            conn.execute(
                "UPDATE tool_idempotency SET state = 'ambiguous_timeout', result_json = NULL WHERE intent_key = ?",
                (intent_key,),
            )

    def release(self, intent_key: str) -> None:
        conn = self.open()
        with immediate_transaction(conn):
            conn.execute(
                "DELETE FROM tool_idempotency WHERE intent_key = ? AND state = 'reserved'",
                (intent_key,),
            )
