from __future__ import annotations

import json
import os
import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from serafima_plugin_api import ConfigError

from application.runtime.ports import TraceWriteError
from domain.runtime.invocation import CallRecord

SCHEMA_VERSION = 1
TRACE_PAYLOADS_ENV = "SERAFIMA_HOST_TRACE_PAYLOADS"
DEFAULT_MAX_CALLS = 10000
DEFAULT_MAX_EVENTS = 25000
DEFAULT_MAX_EPOCHS = 200
DEFAULT_PRUNE_EVERY = 100
_REDACTED_JSON = '{"redacted":true}'

_SCHEMA = (
    """
    CREATE TABLE epochs (
        epoch TEXT PRIMARY KEY,
        python_version TEXT NOT NULL,
        host_version TEXT NOT NULL,
        api_version TEXT,
        sdk_version TEXT,
        code_digests TEXT NOT NULL,
        profile TEXT NOT NULL,
        snapshot TEXT,
        started_at TEXT NOT NULL,
        finished_at TEXT,
        fatal_cause TEXT
    )
    """,
    """
    CREATE TABLE calls (
        call_id TEXT PRIMARY KEY,
        run_id TEXT NOT NULL,
        parent_call_id TEXT,
        epoch TEXT NOT NULL,
        caller_instance TEXT,
        provider_instance TEXT NOT NULL,
        contract TEXT NOT NULL,
        input TEXT NOT NULL,
        started_at TEXT NOT NULL,
        finished_at TEXT,
        state TEXT NOT NULL,
        result TEXT,
        error TEXT
    )
    """,
    """
    CREATE TABLE events (
        seq INTEGER PRIMARY KEY AUTOINCREMENT,
        epoch TEXT NOT NULL,
        instance TEXT,
        call_id TEXT,
        kind TEXT NOT NULL,
        payload TEXT NOT NULL,
        at TEXT NOT NULL
    )
    """,
)

_INDEXES = (
    "CREATE INDEX IF NOT EXISTS idx_calls_run_id ON calls (run_id)",
    "CREATE INDEX IF NOT EXISTS idx_calls_epoch ON calls (epoch)",
    "CREATE INDEX IF NOT EXISTS idx_events_epoch ON events (epoch)",
    "CREATE INDEX IF NOT EXISTS idx_events_call_id ON events (call_id)",
)


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


def _trace_payloads_enabled() -> bool:
    return os.environ.get(TRACE_PAYLOADS_ENV, "0").strip() == "1"


def _int_env(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return value if value >= 1 else default


_SAFE_MODEL_METRIC_KEYS = frozenset(
    {
        "status",
        "requested_alias",
        "observed_model",
        "finish_reason",
        "usage",
        "total_ms",
        "request_elapsed_ms",
        "first_event_ms",
        "first_content_ms",
        "queue_wait_ms",
        "response_bytes",
        "stream_complete",
        "error_code",
    }
)


def _sanitize_event_payload(kind: str, payload: str) -> str:
    if kind.startswith("runtime."):
        return payload
    if kind in ("model.response", "model.failure"):
        try:
            parsed = json.loads(payload)
        except ValueError:
            return _REDACTED_JSON
        if isinstance(parsed, dict):
            safe = {k: v for k, v in parsed.items() if k in _SAFE_MODEL_METRIC_KEYS}
            if safe:
                return json.dumps(safe, ensure_ascii=False, separators=(",", ":"))
    return _REDACTED_JSON


def _redact_error(error: str | None) -> str | None:
    if error is None:
        return None
    try:
        parsed = json.loads(error)
    except ValueError:
        return _REDACTED_JSON
    if isinstance(parsed, dict) and isinstance(parsed.get("code"), str):
        return json.dumps(
            {"code": parsed["code"], "redacted": True},
            ensure_ascii=False,
            separators=(",", ":"),
        )
    return _REDACTED_JSON


class TraceStore:
    def __init__(
        self,
        connection: sqlite3.Connection,
        now: Callable[[], str] = _utc_now,
        *,
        store_payloads: bool | None = None,
        max_calls: int | None = None,
        max_events: int | None = None,
        max_epochs: int | None = None,
        prune_every: int | None = None,
    ) -> None:
        self._conn = connection
        self.now = now
        self._store_payloads = (
            _trace_payloads_enabled() if store_payloads is None else store_payloads
        )
        self._max_calls = (
            _int_env("SERAFIMA_HOST_TRACE_MAX_CALLS", DEFAULT_MAX_CALLS)
            if max_calls is None
            else max(1, max_calls)
        )
        self._max_events = (
            _int_env("SERAFIMA_HOST_TRACE_MAX_EVENTS", DEFAULT_MAX_EVENTS)
            if max_events is None
            else max(1, max_events)
        )
        self._max_epochs = (
            _int_env("SERAFIMA_HOST_TRACE_MAX_EPOCHS", DEFAULT_MAX_EPOCHS)
            if max_epochs is None
            else max(1, max_epochs)
        )
        self._prune_every = (
            DEFAULT_PRUNE_EVERY if prune_every is None else max(0, prune_every)
        )
        self._write_count = 0

    @property
    def stores_payloads(self) -> bool:
        return self._store_payloads

    @classmethod
    def open_writer(
        cls,
        path: Path,
        now: Callable[[], str] = _utc_now,
        *,
        store_payloads: bool | None = None,
        max_calls: int | None = None,
        max_events: int | None = None,
        max_epochs: int | None = None,
        prune_every: int | None = None,
    ) -> TraceStore:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            conn = sqlite3.connect(path)
        except (sqlite3.Error, OSError) as exc:
            raise TraceWriteError(f"trace не открывается: {exc}") from exc
        try:
            conn.execute("PRAGMA busy_timeout = 5000")
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA synchronous = NORMAL")
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                tables = conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                    " AND name NOT LIKE 'sqlite_%'"
                ).fetchall()
                if tables:
                    raise ConfigError("база trace без версии уже содержит таблицы")
                with conn:
                    for statement in _SCHEMA:
                        conn.execute(statement)
                    for statement in _INDEXES:
                        conn.execute(statement)
                    conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            elif version != SCHEMA_VERSION:
                raise ConfigError(f"неизвестная версия trace: {version}")
            else:
                with conn:
                    for statement in _INDEXES:
                        conn.execute(statement)
        except sqlite3.Error as exc:
            conn.close()
            raise TraceWriteError(f"trace не открывается: {exc}") from exc
        except BaseException:
            conn.close()
            raise
        return cls(
            conn,
            now,
            store_payloads=store_payloads,
            max_calls=max_calls,
            max_events=max_events,
            max_epochs=max_epochs,
            prune_every=prune_every,
        )

    @classmethod
    def open_inspect(cls, path: Path, now: Callable[[], str] = _utc_now) -> TraceStore:
        path = Path(path)
        if not path.is_file():
            raise ConfigError(f"trace не найден: {path}")
        try:
            conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
        except sqlite3.Error as exc:
            raise TraceWriteError(f"trace не открывается: {exc}") from exc
        try:
            conn.execute("PRAGMA busy_timeout = 5000")
            version = conn.execute("PRAGMA user_version").fetchone()[0]
        except sqlite3.Error as exc:
            conn.close()
            raise TraceWriteError(f"trace не читается: {exc}") from exc
        if version != SCHEMA_VERSION:
            conn.close()
            raise ConfigError(f"неизвестная версия trace: {version}")
        return cls(conn, now)

    def begin_epoch(
        self,
        epoch: str,
        *,
        python_version: str,
        host_version: str,
        api_version: str | None,
        sdk_version: str | None,
        code_digests: str,
        profile: str,
    ) -> None:
        at = self.now()
        stored_profile = profile if self._store_payloads else _REDACTED_JSON
        self._transaction(
            [
                (
                    "INSERT INTO epochs (epoch, python_version, host_version,"
                    " api_version, sdk_version, code_digests, profile, snapshot,"
                    " started_at) VALUES (?, ?, ?, ?, ?, ?, ?, NULL, ?)",
                    (
                        epoch,
                        python_version,
                        host_version,
                        api_version,
                        sdk_version,
                        code_digests,
                        stored_profile,
                        at,
                    ),
                ),
                (
                    "INSERT INTO events (epoch, instance, call_id, kind, payload, at)"
                    " VALUES (?, NULL, NULL, 'epoch_started', ?, ?)",
                    (epoch, epoch, at),
                ),
            ]
        )
        self._maybe_prune(force=True)

    def finish_epoch(self, epoch: str, fatal_cause: str | None = None) -> None:
        at = self.now()
        self._transaction(
            [
                (
                    "UPDATE epochs SET finished_at = ?, fatal_cause = ?"
                    " WHERE epoch = ?",
                    (at, fatal_cause, epoch),
                ),
                (
                    "INSERT INTO events (epoch, instance, call_id, kind, payload, at)"
                    " VALUES (?, NULL, NULL, 'epoch_finished', ?, ?)",
                    (epoch, epoch, at),
                ),
            ]
        )

    def set_snapshot(self, epoch: str, snapshot: str) -> None:
        self._transaction(
            [
                (
                    "UPDATE epochs SET snapshot = ? WHERE epoch = ?",
                    (snapshot, epoch),
                )
            ]
        )

    def start_call(self, record: CallRecord, event_payload: str) -> None:
        stored_input = record.input if self._store_payloads else _REDACTED_JSON
        self._transaction(
            [
                (
                    "INSERT INTO calls (call_id, run_id, parent_call_id, epoch,"
                    " caller_instance, provider_instance, contract, input,"
                    " started_at, finished_at, state, result, error)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, 'running', NULL, NULL)",
                    (
                        record.call_id,
                        record.run_id,
                        record.parent_call_id,
                        record.epoch,
                        record.caller_instance,
                        record.provider_instance,
                        record.contract,
                        stored_input,
                        record.started_at,
                    ),
                ),
                (
                    "INSERT INTO events (epoch, instance, call_id, kind, payload, at)"
                    " VALUES (?, ?, ?, 'call_started', ?, ?)",
                    (
                        record.epoch,
                        record.provider_instance,
                        record.call_id,
                        event_payload,
                        record.started_at,
                    ),
                ),
            ]
        )
        self._maybe_prune()

    def finish_call(
        self,
        call_id: str,
        state: str,
        event_payload: str,
        *,
        result: str | None = None,
        error: str | None = None,
        epoch: str | None = None,
        provider_instance: str | None = None,
    ) -> None:
        at = self.now()
        if epoch is None or provider_instance is None:
            epoch_row = self._conn.execute(
                "SELECT epoch, provider_instance FROM calls WHERE call_id = ?",
                (call_id,),
            ).fetchone()
            if epoch_row is None:
                raise TraceWriteError(f"вызов не найден в trace: {call_id}")
            epoch, instance = str(epoch_row[0]), str(epoch_row[1])
        else:
            instance = provider_instance
        stored_result = (
            result
            if self._store_payloads
            else (_REDACTED_JSON if result is not None else None)
        )
        stored_error = error if self._store_payloads else _redact_error(error)
        try:
            with self._conn:
                cursor = self._conn.execute(
                    "UPDATE calls SET state = ?, finished_at = ?, result = ?,"
                    " error = ? WHERE call_id = ?",
                    (state, at, stored_result, stored_error, call_id),
                )
                if getattr(cursor, "rowcount", 1) == 0:
                    raise TraceWriteError(f"вызов не найден в trace: {call_id}")
                self._conn.execute(
                    "INSERT INTO events (epoch, instance, call_id, kind, payload, at)"
                    " VALUES (?, ?, ?, 'call_finished', ?, ?)",
                    (epoch, instance, call_id, event_payload, at),
                )
        except sqlite3.Error as exc:
            raise TraceWriteError(f"ошибка записи trace: {exc}") from exc
        self._maybe_prune()

    def emit_event(
        self,
        epoch: str,
        instance: str | None,
        call_id: str | None,
        kind: str,
        payload: str,
    ) -> None:
        stored_payload = (
            payload if self._store_payloads else _sanitize_event_payload(kind, payload)
        )
        self._transaction(
            [
                (
                    "INSERT INTO events (epoch, instance, call_id, kind, payload, at)"
                    " VALUES (?, ?, ?, ?, ?, ?)",
                    (epoch, instance, call_id, kind, stored_payload, self.now()),
                )
            ]
        )
        self._maybe_prune()

    def prune(self, *, raise_on_error: bool = True) -> None:
        statements: list[tuple[str, tuple]] = [
            (
                "DELETE FROM calls WHERE state != 'running'"
                " AND rowid NOT IN ("
                "SELECT rowid FROM calls ORDER BY rowid DESC LIMIT ?)",
                (self._max_calls,),
            ),
            (
                "DELETE FROM events WHERE seq NOT IN ("
                "SELECT seq FROM events ORDER BY seq DESC LIMIT ?)",
                (self._max_events,),
            ),
            (
                "DELETE FROM epochs WHERE rowid NOT IN ("
                "SELECT rowid FROM epochs ORDER BY rowid DESC LIMIT ?)",
                (self._max_epochs,),
            ),
        ]
        try:
            self._transaction(statements)
        except TraceWriteError:
            if raise_on_error:
                raise

    def _maybe_prune(self, *, force: bool = False) -> None:
        self._write_count += 1
        if force or (
            self._prune_every > 0 and self._write_count % self._prune_every == 0
        ):
            self.prune(raise_on_error=False)

    def recover_interrupted(self) -> int:
        rows = self._conn.execute(
            "SELECT call_id, epoch, provider_instance FROM calls WHERE state ="
            " 'running'"
        ).fetchall()
        if not rows:
            return 0
        at = self.now()
        statements: list[tuple[str, tuple]] = [
            (
                "UPDATE calls SET state = 'interrupted', finished_at = ?"
                " WHERE state = 'running'",
                (at,),
            )
        ]
        for call_id, epoch, instance in rows:
            statements.append(
                (
                    "INSERT INTO events (epoch, instance, call_id, kind, payload, at)"
                    " VALUES (?, ?, ?, 'call_interrupted', ?, ?)",
                    (epoch, instance, call_id, call_id, at),
                )
            )
        self._transaction(statements)
        return len(rows)

    def _query_rows(
        self, sql: str, parameters: tuple[object, ...] = ()
    ) -> list[dict[str, object]]:
        self._conn.row_factory = sqlite3.Row
        try:
            return [dict(row) for row in self._conn.execute(sql, parameters)]
        except sqlite3.Error as exc:
            raise TraceWriteError(f"trace не читается: {exc}") from exc
        finally:
            self._conn.row_factory = None

    def read_calls(self) -> list[dict[str, object]]:
        return self._query_rows("SELECT * FROM calls")

    def read_root_call(self, run_id: str) -> dict[str, object] | None:
        rows = self._query_rows(
            "SELECT * FROM calls WHERE run_id = ? AND parent_call_id IS NULL"
            " ORDER BY rowid ASC LIMIT 1",
            (run_id,),
        )
        return rows[0] if rows else None

    def read_events(self) -> list[dict[str, object]]:
        return self._query_rows("SELECT * FROM events ORDER BY seq")

    def read_epoch(self, epoch: str) -> dict[str, object] | None:
        rows = self._query_rows("SELECT * FROM epochs WHERE epoch = ?", (epoch,))
        return rows[0] if rows else None

    def read_last_epoch(self) -> dict[str, object] | None:
        rows = self._query_rows(
            "SELECT * FROM epochs ORDER BY started_at DESC, rowid DESC LIMIT 1"
        )
        return rows[0] if rows else None

    def close(self) -> None:
        try:
            self._conn.close()
        except sqlite3.Error as exc:
            raise TraceWriteError(f"trace не закрывается: {exc}") from exc

    def _transaction(self, statements: list[tuple[str, tuple]]) -> None:
        try:
            with self._conn:
                for statement, parameters in statements:
                    self._conn.execute(statement, parameters)
        except sqlite3.Error as exc:
            raise TraceWriteError(f"ошибка записи trace: {exc}") from exc
