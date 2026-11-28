from __future__ import annotations

import sqlite3
from collections.abc import Callable

SCHEMA_V3 = (
    """
    CREATE TABLE conversations (
      conversation_id TEXT PRIMARY KEY NOT NULL,
      last_accepted_seq INTEGER NOT NULL DEFAULT 0 CHECK(last_accepted_seq >= 0),
      last_execution_seq INTEGER NOT NULL DEFAULT 0 CHECK(last_execution_seq >= 0),
      context_revision INTEGER NOT NULL DEFAULT 0 CHECK(context_revision >= 0)
    )
    """,
    """
    CREATE TABLE result_events (
      event_id TEXT PRIMARY KEY NOT NULL,
      request_json TEXT NOT NULL,
      request_sha256 TEXT NOT NULL,
      receipt_json TEXT NOT NULL,
      accepted_result_ref_json TEXT NOT NULL,
      goal TEXT NOT NULL,
      result_text TEXT NOT NULL,
      result_text_sha256 TEXT NOT NULL,
      model_payload_json TEXT NOT NULL,
      model_payload_sha256 TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE turns (
      turn_id TEXT PRIMARY KEY NOT NULL,
      conversation_id TEXT NOT NULL REFERENCES conversations(conversation_id),
      source_kind TEXT NOT NULL CHECK(source_kind IN ('user_input','work_result')),
      input_id TEXT,
      event_id TEXT UNIQUE REFERENCES result_events(event_id),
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
      CHECK((source_kind='user_input' AND input_id IS NOT NULL AND event_id IS NULL) OR
            (source_kind='work_result' AND input_id IS NULL AND event_id IS NOT NULL AND
             requested_mode='queued' AND effective_mode='queued' AND
             interrupt_target_turn_id IS NULL AND admission_result='queued')),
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

FAILURE_TABLE = """
CREATE TABLE failure_events (
  event_id TEXT PRIMARY KEY NOT NULL,
  request_json TEXT NOT NULL,
  request_sha256 TEXT NOT NULL,
  receipt_json TEXT NOT NULL,
  source_json TEXT NOT NULL,
  template_version INTEGER NOT NULL CHECK(template_version > 0),
  message_text TEXT NOT NULL,
  message_sha256 TEXT NOT NULL
)
"""

TURN_TABLE = """
    CREATE TABLE turns (
      turn_id TEXT PRIMARY KEY NOT NULL,
      conversation_id TEXT NOT NULL REFERENCES conversations(conversation_id),
      source_kind TEXT NOT NULL CHECK(source_kind IN ('user_input','work_result','work_failure')),
      input_id TEXT,
      event_id TEXT UNIQUE REFERENCES result_events(event_id),
      failure_event_id TEXT UNIQUE REFERENCES failure_events(event_id),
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
      CHECK((source_kind='user_input' AND input_id IS NOT NULL AND event_id IS NULL AND failure_event_id IS NULL) OR
            (source_kind='work_result' AND input_id IS NULL AND event_id IS NOT NULL AND
             failure_event_id IS NULL AND
             requested_mode='queued' AND effective_mode='queued' AND
             interrupt_target_turn_id IS NULL AND admission_result='queued') OR
            (source_kind='work_failure' AND input_id IS NULL AND event_id IS NULL AND
             failure_event_id IS NOT NULL AND requested_mode='queued' AND
             effective_mode='queued' AND interrupt_target_turn_id IS NULL AND
             admission_result='queued')),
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
    """

SCHEMA_V4 = (*SCHEMA_V3[:2], FAILURE_TABLE, TURN_TABLE, *SCHEMA_V3[3:])

DIRECTORY_TABLES = (
    "CREATE TABLE directory_authority ("
    "singleton INTEGER PRIMARY KEY CHECK(singleton=1),authority_json TEXT NOT NULL)",
    "CREATE TABLE context_enrichment ("
    "turn_id TEXT PRIMARY KEY NOT NULL REFERENCES turns(turn_id),"
    "observation_json TEXT NOT NULL)",
)

SCHEMA_V5 = (*SCHEMA_V4, *DIRECTORY_TABLES)


def _signature(conn: sqlite3.Connection) -> list[tuple[str, str, str]]:
    return [
        (row[0], row[1], " ".join(row[2].replace('"', "").split()))
        for row in conn.execute(
            "SELECT type, name, sql FROM sqlite_master WHERE sql IS NOT NULL "
            "AND name NOT LIKE 'sqlite_%' ORDER BY type,name"
        )
    ]


def check_schema(conn: sqlite3.Connection, version: int) -> None:
    schemas = {3: SCHEMA_V3, 4: SCHEMA_V4, 5: SCHEMA_V5}
    if version == 6:
        from .change_schema import SCHEMA_V6

        schemas[6] = SCHEMA_V6
    if version == 7:
        from .model_schema import SCHEMA_V7

        schemas[7] = SCHEMA_V7
    if version not in schemas:
        raise ValueError(f"неизвестная версия схемы: {version}")
    with sqlite3.connect(":memory:") as reference:
        for statement in schemas[version]:
            reference.execute(statement)
        if _signature(conn) != _signature(reference):
            raise ValueError(f"схема user_version={version} не соответствует формату")
    if [tuple(row) for row in conn.execute("PRAGMA integrity_check")] != [("ok",)]:
        raise ValueError("integrity_check не прошёл")
    if conn.execute("PRAGMA foreign_key_check").fetchone() is not None:
        raise ValueError("foreign_key_check не прошёл")


def migrate_v3(conn: sqlite3.Connection, validate: Callable[[int], None]) -> None:
    conn.execute("PRAGMA foreign_keys=OFF")
    try:
        conn.execute("BEGIN IMMEDIATE")
        check_schema(conn, 3)
        validate(3)
        conn.execute(FAILURE_TABLE)
        conn.execute(
            TURN_TABLE.replace("CREATE TABLE turns (", "CREATE TABLE new_turns (", 1)
        )
        columns = ",".join(row[1] for row in conn.execute("PRAGMA table_info(turns)"))
        conn.execute(f"INSERT INTO new_turns ({columns}) SELECT {columns} FROM turns")
        conn.execute("DROP TABLE turns")
        conn.execute("ALTER TABLE new_turns RENAME TO turns")
        for statement in SCHEMA_V3[3:]:
            conn.execute(statement)
        conn.execute("PRAGMA user_version=4")
        check_schema(conn, 4)
        validate(4)
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.execute("PRAGMA foreign_keys=ON")
