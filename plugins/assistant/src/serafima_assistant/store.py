from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

from serafima_plugin_api import ConfigError, ServiceError
from serafima_plugin_api.context import JsonObject, canonical_json
from serafima_plugin_sdk import validate_sc_submit_input

from .context import (
    MATERIALIZATION_KEYS,
    SOURCE_PROMPT,
    canonical_list_bytes,
    sha256_hex,
)
from .triggers import group_sha256
from .schema import SCHEMA_V6 as SC_SCHEMA_STATEMENTS, check_schema, migrate_v4_to_v6

SC_SCHEMA_VERSION = 6
MAX_STARTUP_VERIFY_TURNS_PER_CONVERSATION = 50
TERMINAL_STATES = frozenset({"answered", "failed", "cancelled", "interrupted"})

HANDOFF_TRANSITIONS: dict[str, frozenset[str]] = {
    "none": frozenset({"pending"}),
    "pending": frozenset({"offering"}),
    "offering": frozenset({"accepted", "rejected", "unknown"}),
    "accepted": frozenset(),
    "rejected": frozenset(),
    "unknown": frozenset(),
}


class StoreError(Exception):
    pass


class StateError(StoreError):
    pass


@contextmanager
def _immediate_transaction(
    conn: sqlite3.Connection,
) -> Iterator[sqlite3.Connection]:
    try:
        conn.execute("BEGIN IMMEDIATE")
    except sqlite3.Error as exc:
        raise StoreError(str(exc)) from exc
    try:
        yield conn
        conn.commit()
    except sqlite3.Error as exc:
        _safe_rollback(conn)
        raise StoreError(str(exc)) from exc
    except BaseException:
        _safe_rollback(conn)
        raise


def _safe_rollback(conn: sqlite3.Connection) -> None:
    try:
        conn.rollback()
    except sqlite3.Error:
        pass


_TURN_FIELDS = "t.*"
_TURN_FROM = "FROM turns t"

_SC_BODY_KEYS = (
    "accepted_at",
    "cancel_requested",
    "execution",
    "context_basis",
    "context_materialization",
    "output",
    "error",
    "reply",
    "receipt",
    "delivery_error",
)

_SC_BODY_TYPES: dict[str, type | tuple[type, ...]] = {
    "accepted_at": str,
    "cancel_requested": bool,
    "execution": (dict, type(None)),
    "context_basis": (dict, type(None)),
    "context_materialization": (dict, type(None)),
    "output": (dict, type(None)),
    "error": (dict, type(None)),
    "reply": (dict, type(None)),
    "receipt": (dict, type(None)),
    "delivery_error": (dict, type(None)),
}

_SC_BASIS_KEYS = {
    "conversation_id",
    "turn_id",
    "execution_seq",
    "context_revision",
    "input_sha256",
    "source_prompt",
    "limits",
    "sources",
    "omitted_execution_range",
    "basis_sha256",
}

_SC_SOURCE_KEYS = {"turn_id", "execution_seq", "state", "source_kind", "group_sha256"}

_SC_LIMIT_KEYS = {"max_history_turns", "max_context_chars", "max_prepared_chars"}


def sc_reply_id(provider_instance_id: str, conversation_id: str, turn_id: str) -> str:
    return f"{provider_instance_id}:{conversation_id}:{turn_id}:reply"


@dataclass(frozen=True)
class SCTurnRow:
    turn_id: str
    conversation_id: str
    source_kind: str
    input_id: str | None
    accepted_seq: int
    execution_seq: int | None
    requested_mode: str
    effective_mode: str
    interrupt_target_turn_id: str | None
    admission_result: str
    state: str
    handoff: str
    body: JsonObject
    request: JsonObject


def _new_sc_body() -> JsonObject:
    return {
        "accepted_at": datetime.now(UTC).isoformat(),
        "cancel_requested": False,
        "execution": None,
        "context_basis": None,
        "context_materialization": None,
        "output": None,
        "error": None,
        "reply": None,
        "receipt": None,
        "delivery_error": None,
    }


def _load_sc_body(turn_id: str, raw: str) -> JsonObject:
    try:
        body = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise StoreError(f"битый body_json хода {turn_id}: {exc}") from exc
    if not isinstance(body, dict) or set(body) != set(_SC_BODY_KEYS):
        raise StoreError(f"неожиданные поля body_json хода {turn_id}")
    for key, expected in _SC_BODY_TYPES.items():
        if not isinstance(body[key], expected):
            raise StoreError(f"битое поле {key} body_json хода {turn_id}")
    return cast(JsonObject, body)


def _sc_request(turn_id: str, raw: str) -> JsonObject:
    try:
        request = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise StoreError(f"битый request_json хода {turn_id}: {exc}") from exc
    if not isinstance(request, dict):
        raise StoreError(f"неожиданный request_json хода {turn_id}")
    return cast(JsonObject, request)


def _turn_row(row: sqlite3.Row) -> SCTurnRow:
    return SCTurnRow(
        row["turn_id"],
        row["conversation_id"],
        row["source_kind"],
        row["input_id"],
        row["accepted_seq"],
        row["execution_seq"],
        row["requested_mode"],
        row["effective_mode"],
        row["interrupt_target_turn_id"],
        row["admission_result"],
        row["state"],
        row["handoff"],
        _load_sc_body(row["turn_id"], row["body_json"]),
        _sc_request(row["turn_id"], row["request_json"]),
    )


def _sc_receipt(row: sqlite3.Row) -> JsonObject:
    return {
        "conversation_id": row["conversation_id"],
        "input_id": row["input_id"],
        "turn_id": row["turn_id"],
        "accepted_seq": row["accepted_seq"],
        "requested_mode": row["requested_mode"],
        "effective_mode": row["effective_mode"],
        "target_turn_id": row["interrupt_target_turn_id"],
        "result": row["admission_result"],
    }


def _query_one(
    conn: sqlite3.Connection, sql: str, params: tuple[object, ...]
) -> sqlite3.Row:
    try:
        return conn.execute(sql, params).fetchone()
    except sqlite3.Error as exc:
        raise StoreError(str(exc)) from exc


def _query_all(
    conn: sqlite3.Connection, sql: str, params: tuple[object, ...]
) -> list[sqlite3.Row]:
    try:
        return conn.execute(sql, params).fetchall()
    except sqlite3.Error as exc:
        raise StoreError(str(exc)) from exc


def _validated_request(
    where: str, request: object, validator: Callable[[object, str], JsonObject]
) -> JsonObject:
    try:
        return validator(request, where)
    except (ConfigError, ValueError) as exc:
        raise StoreError(f"{where}: {exc}") from exc


def _check_sc_state_shape(turn_id: str, row: sqlite3.Row, body: JsonObject) -> None:
    basis = body["context_basis"]
    materialization = body["context_materialization"]
    if row["execution_seq"] is None:
        if basis is not None or materialization is not None:
            raise StoreError(
                f"ход {turn_id} без исполнения с basis или материализацией"
            )
        return
    if basis is None:
        raise StoreError(f"исполненный ход {turn_id} без basis")
    if row["state"] == "answered" and materialization is None:
        raise StoreError(f"ответ хода {turn_id} без материализации")


def _check_sc_basis(
    turn_id: str,
    row: sqlite3.Row,
    basis: JsonObject,
    *,
    source_kinds: tuple[str, ...] = ("user_input",),
) -> None:
    if set(basis) != _SC_BASIS_KEYS:
        raise StoreError(f"неожиданные поля basis хода {turn_id}")
    if (
        basis["conversation_id"] != row["conversation_id"]
        or basis["turn_id"] != turn_id
        or basis["execution_seq"] != row["execution_seq"]
        or basis["input_sha256"] != row["request_sha256"]
    ):
        raise StoreError(f"basis хода {turn_id} не соответствует ходу")
    if not isinstance(basis["source_prompt"], str) or not basis["source_prompt"]:
        raise StoreError(f"basis хода {turn_id} без source_prompt")
    limits = basis["limits"]
    if (
        not isinstance(limits, dict)
        or set(limits) != _SC_LIMIT_KEYS
        or any(
            isinstance(value, bool) or not isinstance(value, int) or value < 1
            for value in limits.values()
        )
    ):
        raise StoreError(f"limits хода {turn_id} не три положительных целых")
    sources = basis["sources"]
    if not isinstance(sources, list):
        raise StoreError(f"sources хода {turn_id} не список")
    previous = 0
    for source in sources:
        if not isinstance(source, dict) or set(source) != _SC_SOURCE_KEYS:
            raise StoreError(f"неожиданные поля источника в basis хода {turn_id}")
        if (
            not isinstance(source["turn_id"], str)
            or isinstance(source["execution_seq"], bool)
            or not isinstance(source["execution_seq"], int)
            or source["state"] not in TERMINAL_STATES
            or source["source_kind"] not in source_kinds
            or not isinstance(source["group_sha256"], str)
            or len(source["group_sha256"]) != 64
        ):
            raise StoreError(f"битый источник в basis хода {turn_id}")
        if source["execution_seq"] <= previous:
            raise StoreError(f"sources хода {turn_id} не по возрастанию execution_seq")
        previous = source["execution_seq"]
    omitted = basis["omitted_execution_range"]
    if omitted is not None:
        if (
            not isinstance(omitted, list)
            or len(omitted) != 2
            or any(
                isinstance(value, bool) or not isinstance(value, int)
                for value in omitted
            )
            or omitted[0] < 1
            or omitted[0] > omitted[1]
            or not sources
            or omitted[1] >= sources[0]["execution_seq"]
        ):
            raise StoreError(f"omitted_execution_range хода {turn_id} неверен")
    frozen = {key: value for key, value in basis.items() if key != "basis_sha256"}
    if basis["basis_sha256"] != sha256_hex(canonical_json(frozen).encode("utf-8")):
        raise StoreError(f"basis_sha256 хода {turn_id} не совпадает с basis")


def _check_sc_materialization(
    turn_id: str, basis: JsonObject, materialization: JsonObject
) -> None:
    if set(materialization) != set(MATERIALIZATION_KEYS):
        raise StoreError(f"неожиданные поля context_materialization хода {turn_id}")
    prepared = materialization["prepared_messages"]
    if not isinstance(prepared, list):
        raise StoreError(f"prepared_messages хода {turn_id} не список")
    if materialization["prepared_sha256"] != sha256_hex(canonical_list_bytes(prepared)):
        raise StoreError(
            f"prepared_sha256 хода {turn_id} не совпадает с prepared_messages"
        )
    sources = cast("list[JsonObject]", basis["sources"])
    used = materialization["used_source_turn_ids"]
    if (
        not isinstance(used, list)
        or len(used) > len(sources)
        or used != [source["turn_id"] for source in sources[len(sources) - len(used) :]]
    ):
        raise StoreError(
            f"used_source_turn_ids хода {turn_id} не суффикс sources basis"
        )


class ConversationStore:
    _turn_fields = _TURN_FIELDS
    _turn_from = _TURN_FROM
    _basis_kinds: tuple[str, ...] = ("user_input",)

    def _row(self, row: sqlite3.Row) -> SCTurnRow:
        return _turn_row(row)

    def __init__(
        self,
        state_dir: Path,
        provider_instance_id: str,
        *,
        recover: bool = True,
    ) -> None:
        self.provider_instance_id = provider_instance_id
        connection: sqlite3.Connection | None = None
        try:
            path = state_dir / "conversation.sqlite3"
            state_dir.mkdir(parents=True, exist_ok=True)
            connection = sqlite3.connect(
                path,
                timeout=5.0,
                isolation_level=None,
            )
            self._conn = connection
            self._conn.row_factory = sqlite3.Row
            self._conn.execute("PRAGMA busy_timeout=5000")
            self._conn.execute("PRAGMA foreign_keys=ON")
            self._conn.execute("PRAGMA synchronous=FULL")
            self._init_schema()
            self._validate()
            if recover:
                self._recover()
        except BaseException as exc:
            if connection is not None:
                connection.close()
            if isinstance(exc, (sqlite3.Error, OSError)):
                raise StoreError(f"store недоступен: {exc}") from exc
            raise

    def _init_schema(self) -> None:
        version = _query_one(self._conn, "PRAGMA user_version", ())[0]
        if version == 5:
            raise StoreError("Для хранилища требуется подтверждение подключения")
        tables = {
            row[0]
            for row in _query_all(
                self._conn, "SELECT name FROM sqlite_master WHERE type='table'", ()
            )
        }
        if version == 0:
            if tables:
                raise StoreError("база не пуста, но user_version=0")
            with _immediate_transaction(self._conn) as conn:
                for statement in SC_SCHEMA_STATEMENTS:
                    conn.execute(statement)
                conn.execute(f"PRAGMA user_version={SC_SCHEMA_VERSION}")
        elif version == 4:
            try:
                migrate_v4_to_v6(self._conn, self._validate)
            except ValueError as exc:
                raise StoreError(str(exc)) from exc
        elif version == SC_SCHEMA_VERSION:
            if not {"conversations", "turns"} <= tables:
                raise StoreError(f"схема user_version={version} неполна")
        else:
            raise StoreError(f"неизвестная версия базы: {version}")

    def _validate(self, version: int | None = None) -> None:
        if version is None:
            version = _query_one(self._conn, "PRAGMA user_version", ())[0]
        try:
            check_schema(self._conn, version)
        except ValueError as exc:
            raise StoreError(str(exc)) from exc
        orphan_turns = _query_one(
            self._conn,
            "SELECT COUNT(*) FROM turns t LEFT JOIN conversations c "
            "ON c.conversation_id = t.conversation_id WHERE c.conversation_id IS NULL",
            (),
        )[0]
        if orphan_turns:
            raise StoreError("turns содержит ходы без разговора")
        orphan_targets = _query_one(
            self._conn,
            "SELECT COUNT(*) FROM turns t LEFT JOIN turns g "
            "ON g.turn_id = t.interrupt_target_turn_id "
            "WHERE t.interrupt_target_turn_id IS NOT NULL AND g.turn_id IS NULL",
            (),
        )[0]
        if orphan_targets:
            raise StoreError("turns содержит interrupt_target без хода")
        terminal = ",".join("?" * len(TERMINAL_STATES))
        for row in _query_all(self._conn, "SELECT * FROM conversations", ()):
            conversation_id = row["conversation_id"]
            stats = _query_one(
                self._conn,
                "SELECT COUNT(*) AS total, COALESCE(MAX(accepted_seq), 0) "
                "AS max_accepted, COUNT(execution_seq) AS executed, "
                "COALESCE(MAX(execution_seq), 0) AS max_execution "
                "FROM turns WHERE conversation_id = ?",
                (conversation_id,),
            )
            if (
                row["last_accepted_seq"] != stats["max_accepted"]
                or stats["max_accepted"] != stats["total"]
            ):
                raise StoreError(
                    f"счётчик last_accepted_seq разговора {conversation_id} "
                    "не совпадает с принятыми ходами"
                )
            if (
                row["last_execution_seq"] != stats["max_execution"]
                or stats["max_execution"] != stats["executed"]
            ):
                raise StoreError(
                    f"счётчик last_execution_seq разговора {conversation_id} "
                    "не совпадает с исполненными ходами"
                )
            counted = _query_one(
                self._conn,
                "SELECT COUNT(*) FROM turns WHERE conversation_id = ? "
                f"AND execution_seq IS NOT NULL AND state IN ({terminal})",
                (conversation_id, *TERMINAL_STATES),
            )[0]
            if row["context_revision"] != counted:
                raise StoreError(
                    f"context_revision разговора {conversation_id} "
                    "не равен числу terminal исполнений"
                )
        import os

        full_verify = (
            os.environ.get("SERAFIMA_ASSISTANT_FULL_VERIFY", "").strip() == "1"
        )
        if full_verify:
            rows_to_check = _query_all(
                self._conn, f"SELECT {self._turn_fields} {self._turn_from}", ()
            )
        else:
            rows_to_check = _query_all(
                self._conn,
                f"""
                SELECT {self._turn_fields} {self._turn_from}
                WHERE t.state IN ('queued', 'running')
                   OR t.handoff IN ('pending', 'offering')
                   OR t.turn_id IN (
                        SELECT turn_id FROM (
                            SELECT turn_id,
                                   ROW_NUMBER() OVER (
                                       PARTITION BY conversation_id
                                       ORDER BY accepted_seq DESC
                                   ) AS rn
                            FROM turns
                        ) WHERE rn <= ?
                   )
                """,
                (MAX_STARTUP_VERIFY_TURNS_PER_CONVERSATION,),
            )
        for row in rows_to_check:
            self._verify_turn_row(row)

    def _verify_turn_row(self, row: sqlite3.Row) -> None:
        digest = hashlib.sha256(row["request_json"].encode("utf-8")).hexdigest()
        if digest != row["request_sha256"]:
            raise StoreError(
                f"request_sha256 хода {row['turn_id']} " "не совпадает с request_json"
            )
        body = _load_sc_body(row["turn_id"], row["body_json"])
        _check_sc_state_shape(row["turn_id"], row, body)
        if row["source_kind"] != "user_input":
            raise StoreError(
                f"ход {row['turn_id']} имеет неподдерживаемый source_kind: {row['source_kind']}"
            )
        self._check_user_request(row)
        basis = body["context_basis"]
        if basis is not None:
            _check_sc_basis(
                row["turn_id"],
                row,
                basis,
                source_kinds=self._basis_kinds,
            )
            materialization = body["context_materialization"]
            if materialization is not None:
                _check_sc_materialization(row["turn_id"], basis, materialization)

    def verify_full_integrity(self) -> int:
        rows = _query_all(
            self._conn, f"SELECT {self._turn_fields} {self._turn_from}", ()
        )
        for row in rows:
            self._verify_turn_row(row)
        return len(rows)

    def _conversation_ids(self) -> set[str]:
        return {
            cast(str, row["conversation_id"])
            for row in _query_all(
                self._conn, "SELECT conversation_id FROM conversations", ()
            )
        }

    def _check_user_request(self, row: sqlite3.Row) -> None:
        request = _validated_request(
            f"ход {row['turn_id']}",
            _sc_request(row["turn_id"], row["request_json"]),
            validate_sc_submit_input,
        )
        if (
            request["input_id"] != row["input_id"]
            or request["conversation_id"] != row["conversation_id"]
        ):
            raise StoreError(
                f"request_json хода {row['turn_id']} не соответствует ходу"
            )

    def _recover(self) -> None:
        with _immediate_transaction(self._conn) as conn:
            rows = conn.execute(
                "SELECT * FROM turns WHERE state='running'", ()
            ).fetchall()
            for row in rows:
                body = _load_sc_body(row["turn_id"], row["body_json"])
                state = "cancelled" if body["cancel_requested"] else "interrupted"
                handoff = "pending" if body["reply"] is not None else row["handoff"]
                conn.execute(
                    "UPDATE turns SET state = ?, handoff = ? WHERE turn_id = ?",
                    (state, handoff, row["turn_id"]),
                )
                conn.execute(
                    "UPDATE conversations SET context_revision = "
                    "context_revision + 1 WHERE conversation_id = ?",
                    (row["conversation_id"],),
                )

    def close(self) -> None:
        try:
            self._conn.close()
        finally:
            lease = getattr(self, "_directory_lease", None)
            self._directory_lease = None
            if lease is not None:
                import os

                os.close(lease)

    def ensure(self, conversation_id: str) -> None:
        with _immediate_transaction(self._conn) as conn:
            conn.execute(
                "INSERT OR IGNORE INTO conversations (conversation_id) VALUES (?)",
                (conversation_id,),
            )

    def conversation_exists(self, conversation_id: str) -> bool:
        return (
            _query_one(
                self._conn,
                "SELECT 1 FROM conversations WHERE conversation_id = ?",
                (conversation_id,),
            )
            is not None
        )

    def admit(self, request: JsonObject) -> JsonObject:
        with _immediate_transaction(self._conn):
            return self._admit(request)

    def _admit(self, request: JsonObject) -> JsonObject:
        conn = self._conn
        conversation_id = cast(str, request["conversation_id"])
        input_id = cast(str, request["input_id"])
        request_json = canonical_json(request)
        request_sha256 = hashlib.sha256(request_json.encode("utf-8")).hexdigest()
        conversation = conn.execute(
            "SELECT 1 FROM conversations WHERE conversation_id = ?",
            (conversation_id,),
        ).fetchone()
        if conversation is None:
            raise ServiceError(
                "conversation_not_found",
                f"разговор {conversation_id} не найден",
                {},
            )
        existing = conn.execute(
            "SELECT * FROM turns WHERE conversation_id = ? AND input_id = ?",
            (conversation_id, input_id),
        ).fetchone()
        if existing is not None:
            if existing["request_sha256"] != request_sha256:
                raise ServiceError(
                    "input_id_conflict",
                    f"input_id {input_id} уже принят с другим payload",
                    {},
                )
            return _sc_receipt(existing)
        effective_mode = cast(str, request["mode"])
        result = "queued"
        target_turn_id = cast("str | None", request.get("target_turn_id"))
        if effective_mode == "interrupt":
            target_turn_id = cast(str, request["target_turn_id"])
            target = conn.execute(
                "SELECT * FROM turns WHERE turn_id = ?", (target_turn_id,)
            ).fetchone()
            if target is None:
                raise ServiceError("not_found", f"ход {target_turn_id} не найден", {})
            if target["conversation_id"] != conversation_id:
                raise ServiceError(
                    "target_mismatch",
                    f"ход {target_turn_id} принадлежит другому разговору",
                    {},
                )
            if target["state"] == "queued":
                raise ServiceError(
                    "target_not_running",
                    f"ход {target_turn_id} не является running",
                    {},
                )
            if target["state"] == "running":
                target_body = _load_sc_body(target_turn_id, target["body_json"])
                target_body["cancel_requested"] = True
                conn.execute(
                    "UPDATE turns SET body_json = ? WHERE turn_id = ?",
                    (canonical_json(target_body), target_turn_id),
                )
                result = "interrupt_requested"
            else:
                effective_mode = "queued"
                result = "target_finished"
        turn_id = str(uuid.uuid4())
        accepted_seq = (
            conn.execute(
                "SELECT last_accepted_seq FROM conversations "
                "WHERE conversation_id = ?",
                (conversation_id,),
            ).fetchone()["last_accepted_seq"]
            + 1
        )
        conn.execute(
            "INSERT INTO turns (turn_id, conversation_id, source_kind, input_id, "
            "accepted_seq, request_json, request_sha256, requested_mode, "
            "effective_mode, interrupt_target_turn_id, admission_result, state, "
            "handoff, body_json) VALUES (?, ?, 'user_input', ?, ?, ?, ?, ?, "
            "?, ?, ?, 'queued', 'none', ?)",
            (
                turn_id,
                conversation_id,
                input_id,
                accepted_seq,
                request_json,
                request_sha256,
                request["mode"],
                effective_mode,
                target_turn_id,
                result,
                canonical_json(_new_sc_body()),
            ),
        )
        conn.execute(
            "UPDATE conversations SET last_accepted_seq = ? "
            "WHERE conversation_id = ?",
            (accepted_seq, conversation_id),
        )
        row = conn.execute(
            "SELECT * FROM turns WHERE turn_id = ?", (turn_id,)
        ).fetchone()
        return _sc_receipt(row)

    def claim(
        self,
        conversation_id: str,
        turn_id: str,
        execution: JsonObject | None,
        max_active_conversations: int,
        *,
        source_prompt: str | None = None,
        max_history_turns: int = 8,
        max_context_chars: int = 4000,
        max_prepared_chars: int = 24000,
    ) -> str:
        limits = {
            "max_history_turns": max_history_turns,
            "max_context_chars": max_context_chars,
            "max_prepared_chars": max_prepared_chars,
        }
        for name, value in limits.items():
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise StoreError(f"{name} должен быть положительным целым")
        with _immediate_transaction(self._conn) as conn:
            return self._claim(
                conn,
                conversation_id,
                turn_id,
                execution,
                max_active_conversations,
                source_prompt,
                limits,
            )

    def _claim(
        self,
        conn: sqlite3.Connection,
        conversation_id: str,
        turn_id: str,
        execution: JsonObject | None,
        max_active_conversations: int,
        source_prompt: str | None,
        limits: dict[str, int],
    ) -> str:
        conversation = conn.execute(
            "SELECT last_execution_seq, context_revision FROM conversations "
            "WHERE conversation_id = ?",
            (conversation_id,),
        ).fetchone()
        if conversation is None:
            raise ServiceError(
                "conversation_not_found",
                f"разговор {conversation_id} не найден",
                {},
            )
        requested = conn.execute(
            f"SELECT {self._turn_fields} {self._turn_from} "
            "WHERE t.turn_id = ? AND t.conversation_id = ?",
            (turn_id, conversation_id),
        ).fetchone()
        if requested is None:
            if (
                conn.execute(
                    "SELECT 1 FROM turns WHERE turn_id = ?", (turn_id,)
                ).fetchone()
                is not None
            ):
                raise ServiceError(
                    "turn_mismatch",
                    f"ход {turn_id} принадлежит другому разговору",
                    {},
                )
            raise ServiceError("not_found", f"ход {turn_id} не найден", {})
        if requested["state"] != "queued":
            if requested["state"] == "running":
                raise ServiceError(
                    "assistant_turn_running",
                    f"ход {turn_id} уже running",
                    {},
                )
            return cast(str, requested["state"])
        running = conn.execute(
            "SELECT 1 FROM turns WHERE conversation_id = ? AND state='running'",
            (conversation_id,),
        ).fetchone()
        candidate = self._next_candidate(conn, conversation_id)
        if running is not None or candidate != turn_id:
            raise ServiceError(
                "assistant_not_next",
                f"ход {turn_id} не является первым queued ходом без running",
                {},
            )
        active = conn.execute(
            "SELECT COUNT(DISTINCT conversation_id) AS conversations "
            "FROM turns WHERE state='running'"
        ).fetchone()["conversations"]
        if active >= max_active_conversations:
            raise ServiceError(
                "assistant_capacity",
                f"достигнут предел активных разговоров: " f"{max_active_conversations}",
                {},
            )
        execution_seq = conversation["last_execution_seq"] + 1
        body = _load_sc_body(turn_id, requested["body_json"])
        body["execution"] = execution
        body["context_basis"] = self._freeze_basis(
            conn,
            conversation_id,
            turn_id,
            execution_seq,
            conversation["context_revision"],
            cast(str, requested["request_sha256"]),
            source_prompt if source_prompt is not None else SOURCE_PROMPT,
            limits,
        )
        conn.execute(
            "UPDATE turns SET state='running', execution_seq = ?, body_json = ? "
            "WHERE turn_id = ?",
            (execution_seq, canonical_json(body), turn_id),
        )
        conn.execute(
            "UPDATE conversations SET last_execution_seq = ? "
            "WHERE conversation_id = ?",
            (execution_seq, conversation_id),
        )
        return "running"

    def _freeze_basis(
        self,
        conn: sqlite3.Connection,
        conversation_id: str,
        turn_id: str,
        execution_seq: int,
        context_revision: int,
        input_sha256: str,
        source_prompt: str,
        limits: dict[str, int],
    ) -> JsonObject:
        terminal = ",".join("?" * len(TERMINAL_STATES))
        rows = conn.execute(
            f"SELECT {self._turn_fields} {self._turn_from} "
            "WHERE t.conversation_id = ? AND t.execution_seq IS NOT NULL "
            f"AND t.execution_seq < ? AND t.state IN ({terminal}) "
            "ORDER BY t.execution_seq",
            (conversation_id, execution_seq, *TERMINAL_STATES),
        ).fetchall()
        candidates = [
            {
                "turn_id": row["turn_id"],
                "execution_seq": row["execution_seq"],
                "state": row["state"],
                "source_kind": row["source_kind"],
                "group_sha256": group_sha256(self._row(row)),
            }
            for row in rows
        ]
        kept = candidates[-limits["max_history_turns"] :]
        omitted: list[int] | None = None
        if len(kept) < len(candidates):
            omitted = [
                candidates[0]["execution_seq"],
                candidates[len(candidates) - len(kept) - 1]["execution_seq"],
            ]
        basis: JsonObject = {
            "conversation_id": conversation_id,
            "turn_id": turn_id,
            "execution_seq": execution_seq,
            "context_revision": context_revision,
            "input_sha256": input_sha256,
            "source_prompt": source_prompt,
            "limits": dict(limits),
            "sources": kept,
            "omitted_execution_range": omitted,
        }
        basis["basis_sha256"] = sha256_hex(canonical_json(basis).encode("utf-8"))
        return basis

    def save_materialization(
        self,
        conversation_id: str,
        turn_id: str,
        materialization: JsonObject,
    ) -> None:
        if not isinstance(materialization, dict) or set(materialization) != set(
            MATERIALIZATION_KEYS
        ):
            raise StoreError(f"неожиданные поля context_materialization хода {turn_id}")
        with _immediate_transaction(self._conn) as conn:
            row = conn.execute(
                "SELECT * FROM turns WHERE turn_id = ? AND conversation_id = ?",
                (turn_id, conversation_id),
            ).fetchone()
            if row is None:
                raise StoreError(f"ход {turn_id} не найден")
            if row["state"] != "running":
                raise StateError(
                    f"ход {turn_id} не running: {row['state']}, "
                    "материализация невозможна"
                )
            body = _load_sc_body(turn_id, row["body_json"])
            if body["context_basis"] is None:
                raise StoreError(f"ход {turn_id} без context_basis")
            if body["context_materialization"] is not None:
                raise StateError(f"ход {turn_id} уже имеет context_materialization")
            body["context_materialization"] = materialization
            conn.execute(
                "UPDATE turns SET body_json = ? WHERE turn_id = ?",
                (canonical_json(body), turn_id),
            )

    def list_turns(
        self,
        conversation_id: str,
        before_accepted_seq: int | None,
        limit: int,
    ) -> list[SCTurnRow]:
        conversation = _query_one(
            self._conn,
            "SELECT 1 FROM conversations WHERE conversation_id = ?",
            (conversation_id,),
        )
        if conversation is None:
            raise ServiceError(
                "conversation_not_found",
                f"разговор {conversation_id} не найден",
                {},
            )
        sql = (
            f"SELECT {self._turn_fields} {self._turn_from} WHERE t.conversation_id = ?"
        )
        params: list[object] = [conversation_id]
        if before_accepted_seq is not None:
            sql += " AND t.accepted_seq < ?"
            params.append(before_accepted_seq)
        sql += " ORDER BY t.accepted_seq DESC LIMIT ?"
        params.append(limit)
        rows = _query_all(self._conn, sql, tuple(params))
        return [self._row(row) for row in reversed(rows)]

    def conversation_ids(self) -> list[str]:
        rows = _query_all(
            self._conn,
            "SELECT conversation_id FROM conversations ORDER BY conversation_id",
            (),
        )
        return [cast(str, row["conversation_id"]) for row in rows]

    def running_conversations(self) -> set[str]:
        rows = _query_all(
            self._conn,
            "SELECT DISTINCT conversation_id FROM turns WHERE state='running'",
            (),
        )
        return {cast(str, row["conversation_id"]) for row in rows}

    def next_candidate(self, conversation_id: str) -> str | None:
        return self._next_candidate(self._conn, conversation_id)

    def pending_replies(self) -> list[SCTurnRow]:
        rows = _query_all(
            self._conn,
            f"SELECT {self._turn_fields} {self._turn_from} "
            "WHERE t.handoff IN ('pending', 'offering') "
            "ORDER BY t.conversation_id, t.execution_seq",
            (),
        )
        return [self._row(row) for row in rows]

    def save_delivery(
        self,
        conversation_id: str,
        turn_id: str,
        *,
        handoff: str,
        receipt: JsonObject | None,
        delivery_error: JsonObject | None,
    ) -> SCTurnRow:
        with _immediate_transaction(self._conn) as conn:
            row = conn.execute(
                "SELECT * FROM turns WHERE turn_id = ? AND conversation_id = ?",
                (turn_id, conversation_id),
            ).fetchone()
            if row is None:
                raise StoreError(f"ход {turn_id} не найден")
            current = cast(str, row["handoff"])
            if handoff not in HANDOFF_TRANSITIONS[current]:
                raise StateError(
                    f"недопустимый переход handoff хода {turn_id}: "
                    f"{current} -> {handoff}"
                )
            body = _load_sc_body(turn_id, row["body_json"])
            body["receipt"] = receipt
            body["delivery_error"] = delivery_error
            conn.execute(
                "UPDATE turns SET handoff = ?, body_json = ? WHERE turn_id = ?",
                (handoff, canonical_json(body), turn_id),
            )
            updated = conn.execute(
                f"SELECT {self._turn_fields} {self._turn_from} WHERE t.turn_id = ?",
                (turn_id,),
            ).fetchone()
            return self._row(cast(sqlite3.Row, updated))

    def _next_candidate(
        self, conn: sqlite3.Connection, conversation_id: str
    ) -> str | None:
        queued = conn.execute(
            "SELECT turn_id, effective_mode, interrupt_target_turn_id, accepted_seq "
            "FROM turns WHERE conversation_id = ? AND state='queued'",
            (conversation_id,),
        ).fetchall()
        eligible = [
            row
            for row in queued
            if row["interrupt_target_turn_id"] is None
            or self._is_terminal(conn, row["interrupt_target_turn_id"])
        ]
        if not eligible:
            return None
        eligible.sort(
            key=lambda row: (
                0 if row["effective_mode"] == "interrupt" else 1,
                row["accepted_seq"],
            )
        )
        return cast(str, eligible[0]["turn_id"])

    def _is_terminal(self, conn: sqlite3.Connection, turn_id: str) -> bool:
        row = conn.execute(
            "SELECT state FROM turns WHERE turn_id = ?", (turn_id,)
        ).fetchone()
        return row is not None and row["state"] in TERMINAL_STATES

    def cancel(self, conversation_id: str, turn_id: str) -> JsonObject:
        with _immediate_transaction(self._conn) as conn:
            conversation = conn.execute(
                "SELECT 1 FROM conversations WHERE conversation_id = ?",
                (conversation_id,),
            ).fetchone()
            if conversation is None:
                raise ServiceError(
                    "conversation_not_found",
                    f"разговор {conversation_id} не найден",
                    {},
                )
            row = conn.execute(
                "SELECT * FROM turns WHERE turn_id = ? AND conversation_id = ?",
                (turn_id, conversation_id),
            ).fetchone()
            if row is None:
                if (
                    conn.execute(
                        "SELECT 1 FROM turns WHERE turn_id = ?", (turn_id,)
                    ).fetchone()
                    is not None
                ):
                    raise ServiceError(
                        "turn_mismatch",
                        f"ход {turn_id} принадлежит другому разговору",
                        {},
                    )
                raise ServiceError("not_found", f"ход {turn_id} не найден", {})
            body = _load_sc_body(turn_id, row["body_json"])
            state = cast(str, row["state"])
            if state in ("queued", "running"):
                body["cancel_requested"] = True
                if state == "queued":
                    state = "cancelled"
                conn.execute(
                    "UPDATE turns SET state = ?, body_json = ? WHERE turn_id = ?",
                    (state, canonical_json(body), turn_id),
                )
            return {
                "conversation_id": conversation_id,
                "turn_id": turn_id,
                "state": state,
                "cancel_requested": body["cancel_requested"],
            }

    def finish(
        self,
        conversation_id: str,
        turn_id: str,
        *,
        state: str,
        output: JsonObject | None = None,
        error: JsonObject | None = None,
    ) -> SCTurnRow:
        if state not in TERMINAL_STATES:
            raise StoreError(f"неизвестный terminal state хода {turn_id}: {state}")
        with _immediate_transaction(self._conn) as conn:
            return self._finish(conn, conversation_id, turn_id, state, output, error)

    def _finish(
        self,
        conn: sqlite3.Connection,
        conversation_id: str,
        turn_id: str,
        state: str,
        output: JsonObject | None,
        error: JsonObject | None,
    ) -> SCTurnRow:
        row = conn.execute(
            "SELECT * FROM turns WHERE turn_id = ? AND conversation_id = ?",
            (turn_id, conversation_id),
        ).fetchone()
        if row is None:
            raise StoreError(f"ход {turn_id} не найден")
        if row["state"] != "running":
            raise StateError(
                f"недопустимый переход state хода {turn_id}: "
                f"{row['state']} -> {state}"
            )
        body = _load_sc_body(turn_id, row["body_json"])
        handoff = row["handoff"]
        if state == "answered":
            if output is None:
                raise StoreError(f"terminal answered хода {turn_id} требует output")
            body["output"] = output
            body["reply"] = {
                "id": sc_reply_id(self.provider_instance_id, conversation_id, turn_id),
                "text": cast(str, output["text"]),
            }
            handoff = "pending"
        elif error is not None:
            body["error"] = error
        conn.execute(
            "UPDATE turns SET state = ?, handoff = ?, body_json = ? "
            "WHERE turn_id = ? AND state='running'",
            (state, handoff, canonical_json(body), turn_id),
        )
        conn.execute(
            "UPDATE conversations SET context_revision = context_revision + 1 "
            "WHERE conversation_id = ?",
            (conversation_id,),
        )
        updated = conn.execute(
            f"SELECT {self._turn_fields} {self._turn_from} WHERE t.turn_id = ?",
            (turn_id,),
        ).fetchone()
        return self._row(cast(sqlite3.Row, updated))

    def get_turn(self, conversation_id: str, turn_id: str) -> SCTurnRow | None:
        conversation = _query_one(
            self._conn,
            "SELECT 1 FROM conversations WHERE conversation_id = ?",
            (conversation_id,),
        )
        if conversation is None:
            raise ServiceError(
                "conversation_not_found",
                f"разговор {conversation_id} не найден",
                {},
            )
        row = _query_one(
            self._conn,
            f"SELECT {self._turn_fields} {self._turn_from} "
            "WHERE t.turn_id = ? AND t.conversation_id = ?",
            (turn_id, conversation_id),
        )
        if row is None:
            foreign = _query_one(
                self._conn, "SELECT 1 FROM turns WHERE turn_id = ?", (turn_id,)
            )
            if foreign is not None:
                raise ServiceError(
                    "turn_mismatch",
                    f"ход {turn_id} принадлежит другому разговору",
                    {},
                )
            return None
        return self._row(row)
