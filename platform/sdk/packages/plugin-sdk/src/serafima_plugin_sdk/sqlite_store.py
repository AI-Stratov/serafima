"""SQLite connection setup and idempotent command receipt ledger for plugins."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

from serafima_plugin_api import JsonObject, JsonValue, ServiceError
from serafima_plugin_api.context import canonical_json

_IDENT_RE = re.compile(r"[a-z_][a-z0-9_]{0,63}\Z")
DEFAULT_MAX_RECEIPTS = 1024


def open_plugin_sqlite(
    db_path: Path,
    *,
    busy_timeout_ms: int = 5000,
    foreign_keys: bool = False,
    secure_delete: bool = False,
    cache_size_kb: int | None = None,
    mmap_size_bytes: int | None = None,
    wal_autocheckpoint: int | None = None,
) -> sqlite3.Connection:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    timeout_s = max(0.1, busy_timeout_ms / 1000.0)
    conn = sqlite3.connect(path, timeout=timeout_s)
    conn.row_factory = sqlite3.Row
    conn.execute(f"PRAGMA busy_timeout = {int(busy_timeout_ms)}")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = NORMAL")
    if foreign_keys:
        conn.execute("PRAGMA foreign_keys = ON")
    if secure_delete:
        conn.execute("PRAGMA secure_delete = ON")
    if cache_size_kb is not None:
        conn.execute(f"PRAGMA cache_size = -{abs(int(cache_size_kb))}")
    if mmap_size_bytes is not None:
        conn.execute(f"PRAGMA mmap_size = {max(0, int(mmap_size_bytes))}")
    if wal_autocheckpoint is not None:
        conn.execute(f"PRAGMA wal_autocheckpoint = {max(1, int(wal_autocheckpoint))}")
    return conn


def open_memory_sqlite(
    db_path: Path,
    *,
    busy_timeout_ms: int = 5000,
    cache_size_kb: int = 32000,
    mmap_size_bytes: int = 67108864,
    wal_autocheckpoint: int = 2000,
) -> sqlite3.Connection:
    """Open SQLite WAL connection with ARM64 and secure_delete PRAGMAs."""
    return open_plugin_sqlite(
        db_path,
        busy_timeout_ms=busy_timeout_ms,
        foreign_keys=True,
        secure_delete=True,
        cache_size_kb=cache_size_kb,
        mmap_size_bytes=mmap_size_bytes,
        wal_autocheckpoint=wal_autocheckpoint,
    )


@contextmanager
def immediate_transaction(conn: sqlite3.Connection) -> Iterator[None]:
    if conn.in_transaction:
        conn.rollback()
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
        conn.commit()
    except BaseException:
        if conn.in_transaction:
            conn.rollback()
        raise


def command_fingerprint(*parts: JsonValue) -> str:
    payload = canonical_json({"parts": list(parts)})
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _checked_ident(name: str, label: str) -> str:
    if _IDENT_RE.fullmatch(name) is None:
        raise ValueError(f"Invalid SQLite identifier for {label}: {name!r}")
    return name


class CommandReceiptStore:
    def __init__(
        self,
        *,
        table: str = "command_receipts",
        payload_column: str = "response_json",
        max_entries: int = DEFAULT_MAX_RECEIPTS,
    ) -> None:
        self._table = _checked_ident(table, "table")
        self._col = _checked_ident(payload_column, "payload_column")
        self._max_entries = max_entries

    def ensure_schema(
        self,
        conn: sqlite3.Connection,
        *,
        clear_stale_pending: bool = True,
    ) -> None:
        conn.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {self._table} (
                request_id TEXT PRIMARY KEY,
                fingerprint TEXT NOT NULL DEFAULT '',
                {self._col} TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        cols = {
            cast(str, row["name"])
            for row in conn.execute(f"PRAGMA table_info({self._table})").fetchall()
        }
        if "fingerprint" not in cols:
            conn.execute(
                f"ALTER TABLE {self._table} ADD COLUMN fingerprint TEXT NOT NULL DEFAULT ''"
            )
        if clear_stale_pending:
            rows = conn.execute(
                f"SELECT request_id, {self._col} FROM {self._table} WHERE {self._col} LIKE '%\"pending\"%'"
            ).fetchall()
            stale_ids: list[tuple[str]] = []
            for row in rows:
                try:
                    parsed = json.loads(cast(str, row[self._col]))
                except ValueError:
                    continue
                if isinstance(parsed, dict) and parsed.get("status") == "pending":
                    stale_ids.append((cast(str, row["request_id"]),))
            if stale_ids:
                conn.executemany(
                    f"DELETE FROM {self._table} WHERE request_id = ?",
                    stale_ids,
                )

    def _decode_row(self, row: sqlite3.Row) -> tuple[str, JsonObject | None]:
        stored_fp = str(row["fingerprint"] or "")
        raw_json = cast(str, row[self._col])
        data = json.loads(raw_json)
        if isinstance(data, dict) and data.get("status") == "pending":
            if not stored_fp and isinstance(data.get("fingerprint"), str):
                stored_fp = cast(str, data["fingerprint"])
            return stored_fp, None
        if (
            not stored_fp
            and isinstance(data, dict)
            and set(data) == {"fingerprint", "result"}
            and isinstance(data.get("fingerprint"), str)
            and isinstance(data.get("result"), dict)
        ):
            return cast(str, data["fingerprint"]), cast(JsonObject, data["result"])
        return stored_fp, cast(JsonObject, data)

    @staticmethod
    def _matches(stored_fp: str, expected_fp: str) -> bool:
        return not stored_fp or not expected_fp or stored_fp == expected_fp

    def _prune(self, conn: sqlite3.Connection) -> None:
        if self._max_entries <= 0:
            return
        conn.execute(
            f"""
            DELETE FROM {self._table}
            WHERE json_extract({self._col}, '$.status') IS NOT 'pending'
              AND rowid IN (
                SELECT rowid FROM {self._table}
                WHERE json_extract({self._col}, '$.status') IS NOT 'pending'
                ORDER BY rowid DESC
                LIMIT -1 OFFSET ?
            )
            """,
            (self._max_entries,),
        )

    def lookup(
        self, conn: sqlite3.Connection, request_id: str
    ) -> tuple[bool, str | None, JsonObject | None]:
        row = conn.execute(
            f"SELECT fingerprint, {self._col} FROM {self._table} WHERE request_id = ?",
            (request_id,),
        ).fetchone()
        if row is None:
            return False, None, None
        fp, receipt = self._decode_row(row)
        return True, fp, receipt

    def lookup_or_unknown(
        self, conn: sqlite3.Connection, request_id: str
    ) -> JsonObject:
        exists, _, receipt = self.lookup(conn, request_id)
        if not exists or receipt is None:
            return {"status": "unknown", "request_id": request_id}
        return receipt

    def check(
        self,
        conn: sqlite3.Connection,
        request_id: str | None,
        fingerprint: str = "",
        *,
        conflict_message: str = "request_id уже использован с другими параметрами",
        in_progress_message: str = "Команда уже выполняется",
    ) -> JsonObject | None:
        if request_id is None:
            return None
        exists, stored_fp, receipt = self.lookup(conn, request_id)
        if not exists:
            return None
        if not self._matches(stored_fp or "", fingerprint):
            raise ServiceError("request_id_conflict", conflict_message, {})
        if receipt is None:
            raise ServiceError("in_progress", in_progress_message, {})
        return receipt

    def save(
        self,
        conn: sqlite3.Connection,
        request_id: str | None,
        response: JsonObject,
        *,
        fingerprint: str = "",
    ) -> None:
        if request_id is None:
            return
        now = datetime.now(UTC).isoformat()
        conn.execute(
            f"""
            INSERT OR IGNORE INTO {self._table} (request_id, fingerprint, {self._col}, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (request_id, fingerprint, json.dumps(response, ensure_ascii=False), now),
        )
        self._prune(conn)

    def upsert(
        self,
        conn: sqlite3.Connection,
        request_id: str | None,
        response: JsonObject,
        *,
        fingerprint: str = "",
    ) -> None:
        if request_id is None:
            return
        cursor = conn.execute(
            f"""
            INSERT INTO {self._table} (request_id, fingerprint, {self._col}, created_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(request_id) DO UPDATE SET
                fingerprint = excluded.fingerprint,
                {self._col} = excluded.{self._col}
            WHERE {self._table}.fingerprint = '' OR {self._table}.fingerprint = excluded.fingerprint
            """,
            (
                request_id,
                fingerprint,
                json.dumps(response, ensure_ascii=False),
                datetime.now(UTC).isoformat(),
            ),
        )
        if cursor.rowcount == 0:
            raise ServiceError(
                "request_id_conflict",
                "request_id уже использован с другими параметрами",
                {},
            )
        self._prune(conn)

    def reserve(
        self,
        conn: sqlite3.Connection,
        request_id: str,
        fingerprint: str,
        *,
        conflict_message: str = "request_id уже использован с другими параметрами",
        in_progress_message: str = "Команда уже выполняется",
    ) -> JsonObject | None:
        with immediate_transaction(conn):
            exists, stored_fp, receipt = self.lookup(conn, request_id)
            if exists:
                if not self._matches(stored_fp or "", fingerprint):
                    raise ServiceError("request_id_conflict", conflict_message, {})
                if receipt is None:
                    raise ServiceError("in_progress", in_progress_message, {})
                return receipt
            conn.execute(
                f"""
                INSERT INTO {self._table} (request_id, fingerprint, {self._col}, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (
                    request_id,
                    fingerprint,
                    json.dumps({"status": "pending"}, ensure_ascii=False),
                    datetime.now(UTC).isoformat(),
                ),
            )
            self._prune(conn)
            return None

    def finalize(
        self,
        conn: sqlite3.Connection,
        request_id: str,
        fingerprint: str,
        response: JsonObject,
    ) -> None:
        with immediate_transaction(conn):
            self.upsert(conn, request_id, response, fingerprint=fingerprint)

    def clear_pending(
        self,
        conn: sqlite3.Connection,
        request_id: str,
        fingerprint: str = "",
    ) -> None:
        with immediate_transaction(conn):
            exists, stored_fp, receipt = self.lookup(conn, request_id)
            if (
                exists
                and receipt is None
                and self._matches(stored_fp or "", fingerprint)
            ):
                conn.execute(
                    f"DELETE FROM {self._table} WHERE request_id = ?",
                    (request_id,),
                )
