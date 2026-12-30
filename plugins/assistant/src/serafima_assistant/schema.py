from __future__ import annotations

import sqlite3
from collections.abc import Callable

SCHEMA_V6 = (
    """
    CREATE TABLE conversations (
      conversation_id TEXT PRIMARY KEY NOT NULL,
      last_accepted_seq INTEGER NOT NULL DEFAULT 0 CHECK(last_accepted_seq >= 0),
      last_execution_seq INTEGER NOT NULL DEFAULT 0 CHECK(last_execution_seq >= 0),
      context_revision INTEGER NOT NULL DEFAULT 0 CHECK(context_revision >= 0)
    )
    """,
    """
    CREATE TABLE turns (
      turn_id TEXT PRIMARY KEY NOT NULL,
      conversation_id TEXT NOT NULL REFERENCES conversations(conversation_id),
      source_kind TEXT NOT NULL CHECK(source_kind = 'user_input'),
      input_id TEXT NOT NULL,
      accepted_seq INTEGER NOT NULL CHECK(accepted_seq > 0),
      request_json TEXT NOT NULL,
      request_sha256 TEXT NOT NULL,
      requested_mode TEXT NOT NULL CHECK(requested_mode IN ('queued','interrupt')),
      effective_mode TEXT NOT NULL CHECK(effective_mode IN ('queued','interrupt')),
      interrupt_target_turn_id TEXT REFERENCES turns(turn_id),
      admission_result TEXT NOT NULL CHECK(
        admission_result IN ('queued','interrupt_requested','target_finished')
      ),
      execution_seq INTEGER CHECK(execution_seq IS NULL OR execution_seq > 0),
      state TEXT NOT NULL CHECK(
        state IN ('queued','running','answered','failed','cancelled','interrupted')
      ),
      handoff TEXT NOT NULL CHECK(
        handoff IN ('none','pending','offering','accepted','rejected','unknown')
      ),
      body_json TEXT NOT NULL,
      UNIQUE(conversation_id,input_id),
      UNIQUE(conversation_id,accepted_seq),
      UNIQUE(conversation_id,execution_seq),
      CHECK((requested_mode='queued' AND effective_mode='queued'
             AND interrupt_target_turn_id IS NULL AND admission_result='queued') OR
            (requested_mode='interrupt' AND interrupt_target_turn_id IS NOT NULL AND
             ((effective_mode='interrupt' AND
               admission_result='interrupt_requested') OR
              (effective_mode='queued' AND admission_result='target_finished')))),
      CHECK((state='queued' AND execution_seq IS NULL) OR state='cancelled' OR
            (state IN ('running','answered','failed','interrupted')
             AND execution_seq IS NOT NULL))
    )
    """,
    "CREATE UNIQUE INDEX one_running ON turns(conversation_id) WHERE state='running'",
    "CREATE INDEX pending_turns "
    "ON turns(conversation_id,state,effective_mode,accepted_seq)",
    "CREATE INDEX pending_replies ON turns(handoff,conversation_id,execution_seq)",
)

_SHARED_TURN_COLUMNS = (
    "turn_id, conversation_id, source_kind, input_id, accepted_seq, request_json, "
    "request_sha256, requested_mode, effective_mode, interrupt_target_turn_id, "
    "admission_result, execution_seq, state, handoff, body_json"
)


def _signature(conn: sqlite3.Connection) -> list[tuple[str, str, str]]:
    return [
        (row[0], row[1], " ".join(row[2].replace('"', "").split()))
        for row in conn.execute(
            "SELECT type, name, sql FROM sqlite_master WHERE sql IS NOT NULL "
            "AND name NOT LIKE 'sqlite_%' ORDER BY type,name"
        )
    ]


def check_schema(conn: sqlite3.Connection, version: int) -> None:
    if version != 6:
        raise ValueError(f"неизвестная версия схемы: {version}")
    with sqlite3.connect(":memory:") as reference:
        for statement in SCHEMA_V6:
            reference.execute(statement)
        if _signature(conn) != _signature(reference):
            raise ValueError(f"схема user_version={version} не соответствует формату")
    if [tuple(row) for row in conn.execute("PRAGMA integrity_check")] != [("ok",)]:
        raise ValueError("integrity_check не прошёл")
    if conn.execute("PRAGMA foreign_key_check").fetchone() is not None:
        raise ValueError("foreign_key_check не прошёл")


def migrate_v4_to_v6(conn: sqlite3.Connection, validate: Callable[[int], None]) -> None:
    conn.execute("PRAGMA foreign_keys=OFF")
    try:
        conn.execute("BEGIN IMMEDIATE")
        non_user = conn.execute(
            "SELECT COUNT(*) FROM turns WHERE source_kind != 'user_input'"
        ).fetchone()[0]
        if non_user:
            raise ValueError("схема v4 содержит неподдерживаемые ходы (не user_input)")
        conn.execute(
            SCHEMA_V6[1].replace("CREATE TABLE turns (", "CREATE TABLE new_turns (", 1)
        )
        conn.execute(
            f"INSERT INTO new_turns ({_SHARED_TURN_COLUMNS}) "
            f"SELECT {_SHARED_TURN_COLUMNS} FROM turns"
        )
        conn.execute("DROP TABLE turns")
        conn.execute("DROP TABLE IF EXISTS result_events")
        conn.execute("DROP TABLE IF EXISTS failure_events")
        conn.execute("ALTER TABLE new_turns RENAME TO turns")
        for statement in SCHEMA_V6[2:]:
            conn.execute(statement)
        conn.execute("PRAGMA user_version=6")
        check_schema(conn, 6)
        validate(6)
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.execute("PRAGMA foreign_keys=ON")
