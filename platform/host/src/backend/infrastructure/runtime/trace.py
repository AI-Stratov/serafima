"""SQLite runtime trace store with optional buffered async batch commits."""

from __future__ import annotations

import json
import os
import queue
import sqlite3
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from serafima_plugin_api import ConfigError

from application.runtime.ports import TraceWriteError
from domain.runtime.invocation import REDACTED_JSON, CallRecord

SCHEMA_VERSION = 1
TRACE_PAYLOADS_ENV = "SERAFIMA_HOST_TRACE_PAYLOADS"
TRACE_SYNC_ENV = "SERAFIMA_HOST_TRACE_SYNC"
DEFAULT_MAX_CALLS = 10000
DEFAULT_MAX_EVENTS = 25000
DEFAULT_MAX_EPOCHS = 200
DEFAULT_PRUNE_EVERY = 100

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


def _trace_buffered_default() -> bool:
    return os.environ.get(TRACE_SYNC_ENV, "0").strip() != "1"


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
        "provider_finish_reason",
        "usage",
        "total_ms",
        "request_elapsed_ms",
        "first_event_ms",
        "first_content_ms",
        "queue_wait_ms",
        "response_bytes",
        "stream_complete",
        "reasoning_seen",
        "discarded_partial_calls",
        "http_attempt_started",
        "error_code",
    }
)
_SAFE_ERROR_DETAIL_KEYS = ("phase", "status", "error_kind", "execution_state")


def _sanitize_event_payload(kind: str, payload: str) -> str:
    if kind.startswith("runtime."):
        return payload
    if kind in ("model.response", "model.failure"):
        try:
            parsed = json.loads(payload)
        except ValueError:
            return REDACTED_JSON
        if isinstance(parsed, dict):
            safe = {k: v for k, v in parsed.items() if k in _SAFE_MODEL_METRIC_KEYS}
            if safe:
                return json.dumps(safe, ensure_ascii=False, separators=(",", ":"))
    return REDACTED_JSON


def _redact_error(error: str | None) -> str | None:
    if error is None:
        return None
    try:
        parsed = json.loads(error)
    except ValueError:
        return REDACTED_JSON
    if isinstance(parsed, dict) and isinstance(parsed.get("code"), str):
        out: dict[str, object] = {"code": parsed["code"], "redacted": True}
        raw_details = parsed.get("details")
        if isinstance(raw_details, dict):
            safe_details = {
                key: raw_details[key]
                for key in _SAFE_ERROR_DETAIL_KEYS
                if key in raw_details
            }
            if safe_details:
                out["details"] = safe_details
        return json.dumps(out, ensure_ascii=False, separators=(",", ":"))
    return REDACTED_JSON


@dataclass(frozen=True)
class _BatchWrite:
    statements: list[tuple[str, tuple]]
    check_rowcount_on_first: bool = False
    missing_call_message: str = ""
    prune_force: bool = False


@dataclass(frozen=True)
class _FlushSignal:
    done: threading.Event


@dataclass(frozen=True)
class _StopSignal:
    done: threading.Event


type _QueueItem = _BatchWrite | _FlushSignal | _StopSignal


_TRACE_QUEUE_MAXSIZE = 4096
_TRACE_WAIT_TIMEOUT_SECONDS = 15.0


class _MissingTraceCallError(TraceWriteError):
    """Raised when a finish_call targets a missing call row."""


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
        buffered: bool = False,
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
        self._buffered = buffered
        self._io_lock = threading.Lock()
        self._async_error: TraceWriteError | None = None
        self._queue: queue.Queue[_QueueItem] | None = None
        self._writer_thread: threading.Thread | None = None
        if buffered:
            self._queue = queue.Queue(maxsize=_TRACE_QUEUE_MAXSIZE)
            self._writer_thread = threading.Thread(
                target=self._writer_loop,
                name="serafima-trace-writer",
                daemon=True,
            )
            self._writer_thread.start()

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
        buffered: bool | None = None,
    ) -> TraceStore:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        use_buffered = _trace_buffered_default() if buffered is None else buffered
        try:
            conn = sqlite3.connect(path, check_same_thread=not use_buffered)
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
            buffered=use_buffered,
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
        return cls(conn, now, buffered=False)

    def _set_async_error(self, exc: TraceWriteError) -> None:
        with self._io_lock:
            if self._async_error is None:
                self._async_error = exc

    def _get_async_error(self) -> TraceWriteError | None:
        with self._io_lock:
            return self._async_error

    def _raise_if_failed(self) -> None:
        err = self._get_async_error()
        if err is not None:
            raise err

    def _raise_and_clear_missing(self) -> None:
        with self._io_lock:
            err = self._async_error
            if isinstance(err, _MissingTraceCallError):
                self._async_error = None
        if err is not None:
            raise err

    def _can_buffer(self) -> bool:
        return (
            self._buffered
            and self._queue is not None
            and self._writer_thread is not None
            and self._writer_thread.is_alive()
            and isinstance(self._conn, sqlite3.Connection)
        )

    def _writer_loop(self) -> None:
        assert self._queue is not None
        try:
            while True:
                item = self._queue.get()
                if isinstance(item, _StopSignal):
                    item.done.set()
                    return
                if isinstance(item, _FlushSignal):
                    item.done.set()
                    continue
                batch: list[_BatchWrite] = [item]
                signals: list[_FlushSignal | _StopSignal] = []
                while True:
                    try:
                        nxt = self._queue.get_nowait()
                    except queue.Empty:
                        break
                    if isinstance(nxt, _BatchWrite):
                        batch.append(nxt)
                    elif isinstance(nxt, _FlushSignal):
                        signals.append(nxt)
                    elif isinstance(nxt, _StopSignal):
                        signals.append(nxt)
                        break
                try:
                    if self._get_async_error() is None:
                        self._commit_batches(batch)
                except TraceWriteError as exc:
                    self._set_async_error(exc)
                except BaseException as exc:
                    self._set_async_error(
                        TraceWriteError(f"внутренний сбой записи trace: {exc}")
                    )
                    return
                finally:
                    stop_now = False
                    for sig in signals:
                        sig.done.set()
                        if isinstance(sig, _StopSignal):
                            stop_now = True
                    if stop_now:
                        return
        except BaseException as exc:
            self._set_async_error(
                TraceWriteError(f"внутренний сбой writer-потока trace: {exc}")
            )
        finally:
            while True:
                try:
                    leftover = self._queue.get_nowait()
                except queue.Empty:
                    break
                if isinstance(leftover, (_FlushSignal, _StopSignal)):
                    leftover.done.set()

    def _commit_batches(self, batches: list[_BatchWrite]) -> None:
        should_prune = False
        try:
            with self._io_lock:
                with self._conn:
                    for batch in batches:
                        for idx, (sql, params) in enumerate(batch.statements):
                            cursor = self._conn.execute(sql, params)
                            if (
                                idx == 0
                                and batch.check_rowcount_on_first
                                and getattr(cursor, "rowcount", 1) == 0
                            ):
                                raise _MissingTraceCallError(batch.missing_call_message)
                        self._write_count += 1
                        if batch.prune_force or (
                            self._prune_every > 0
                            and self._write_count % self._prune_every == 0
                        ):
                            should_prune = True
            if should_prune:
                self._prune_sync(raise_on_error=False)
        except sqlite3.Error as exc:
            raise TraceWriteError(f"ошибка записи trace: {exc}") from exc

    def _enqueue(self, batch: _BatchWrite) -> None:
        if self._can_buffer():
            self._raise_if_failed()
            assert self._queue is not None
            try:
                self._queue.put(batch, timeout=_TRACE_WAIT_TIMEOUT_SECONDS)
            except queue.Full:
                self.flush()
                self._commit_batches([batch])
            return
        self.flush()
        self._commit_batches([batch])

    def flush(self) -> None:
        if self._queue is not None and self._writer_thread is not None:
            if self._writer_thread.is_alive():
                done = threading.Event()
                try:
                    self._queue.put(
                        _FlushSignal(done), timeout=_TRACE_WAIT_TIMEOUT_SECONDS
                    )
                except queue.Full as exc:
                    raise TraceWriteError(
                        "очередь trace переполнена при flush"
                    ) from exc
                if not done.wait(timeout=_TRACE_WAIT_TIMEOUT_SECONDS):
                    raise TraceWriteError("таймаут ожидания flush trace-потока")
        self._raise_if_failed()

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
        stored_profile = profile if self._store_payloads else REDACTED_JSON
        self._enqueue(
            _BatchWrite(
                statements=[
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
                ],
                prune_force=True,
            )
        )

    def finish_epoch(self, epoch: str, fatal_cause: str | None = None) -> None:
        at = self.now()
        self._enqueue(
            _BatchWrite(
                statements=[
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
        )
        self.flush()

    def set_snapshot(self, epoch: str, snapshot: str) -> None:
        self._enqueue(
            _BatchWrite(
                statements=[
                    (
                        "UPDATE epochs SET snapshot = ? WHERE epoch = ?",
                        (snapshot, epoch),
                    )
                ]
            )
        )

    def start_call(self, record: CallRecord, event_payload: str) -> None:
        stored_input = record.input if self._store_payloads else REDACTED_JSON
        self._enqueue(
            _BatchWrite(
                statements=[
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
        )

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
            self.flush()
            with self._io_lock:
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
            else (REDACTED_JSON if result is not None else None)
        )
        stored_error = error if self._store_payloads else _redact_error(error)
        self._enqueue(
            _BatchWrite(
                statements=[
                    (
                        "UPDATE calls SET state = ?, finished_at = ?, result = ?,"
                        " error = ? WHERE call_id = ?",
                        (state, at, stored_result, stored_error, call_id),
                    ),
                    (
                        "INSERT INTO events (epoch, instance, call_id, kind, payload, at)"
                        " VALUES (?, ?, ?, 'call_finished', ?, ?)",
                        (epoch, instance, call_id, event_payload, at),
                    ),
                ],
                check_rowcount_on_first=True,
                missing_call_message=f"вызов не найден в trace: {call_id}",
            )
        )
        try:
            self.flush()
        except TraceWriteError:
            self._raise_and_clear_missing()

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
        self._enqueue(
            _BatchWrite(
                statements=[
                    (
                        "INSERT INTO events (epoch, instance, call_id, kind, payload, at)"
                        " VALUES (?, ?, ?, ?, ?, ?)",
                        (epoch, instance, call_id, kind, stored_payload, self.now()),
                    )
                ]
            )
        )

    def _prune_sync(self, *, raise_on_error: bool = True) -> None:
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
            with self._io_lock:
                with self._conn:
                    for sql, params in statements:
                        self._conn.execute(sql, params)
        except sqlite3.Error as exc:
            if raise_on_error:
                raise TraceWriteError(f"ошибка записи trace: {exc}") from exc

    def recover_interrupted(self) -> int:
        self.flush()
        with self._io_lock:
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
        self._commit_batches([_BatchWrite(statements=statements)])
        return len(rows)

    def _query_rows(
        self, sql: str, parameters: tuple[object, ...] = ()
    ) -> list[dict[str, object]]:
        self.flush()
        with self._io_lock:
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

    def close(self) -> None:
        first_err: TraceWriteError | None = None
        if self._queue is not None and self._writer_thread is not None:
            if self._writer_thread.is_alive():
                done = threading.Event()
                try:
                    self._queue.put(
                        _StopSignal(done), timeout=_TRACE_WAIT_TIMEOUT_SECONDS
                    )
                    if not done.wait(timeout=_TRACE_WAIT_TIMEOUT_SECONDS):
                        first_err = TraceWriteError(
                            "таймаут ожидания остановки trace-потока"
                        )
                except queue.Full:
                    first_err = TraceWriteError("очередь trace переполнена при close")
                self._writer_thread.join(timeout=5.0)
        async_err = self._get_async_error()
        if async_err is not None:
            first_err = async_err
        try:
            with self._io_lock:
                self._conn.close()
        except sqlite3.Error as exc:
            if first_err is None:
                first_err = TraceWriteError(f"trace не закрывается: {exc}")
        if first_err is not None:
            raise first_err
