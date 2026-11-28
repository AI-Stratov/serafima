"""Assistant schema6 adds owned change events to the existing conversation writer."""

from .schema import DIRECTORY_TABLES, SCHEMA_V4

CHANGE_TABLES = (
    "CREATE TABLE change_binding(singleton INTEGER PRIMARY KEY CHECK(singleton=1),identity_json TEXT NOT NULL,identity_sha256 TEXT NOT NULL)",
    "CREATE TABLE change_events(event_id TEXT PRIMARY KEY NOT NULL,request_json TEXT NOT NULL,request_sha256 TEXT NOT NULL,receipt_json TEXT NOT NULL,source_json TEXT NOT NULL,source_sha256 TEXT NOT NULL)",
)

TURN_TABLE = """
CREATE TABLE turns (
  turn_id TEXT PRIMARY KEY NOT NULL,
  conversation_id TEXT NOT NULL REFERENCES conversations(conversation_id),
  source_kind TEXT NOT NULL CHECK(source_kind IN ('user_input','work_result','work_failure','change_outcome')),
  input_id TEXT,
  event_id TEXT UNIQUE REFERENCES result_events(event_id),
  failure_event_id TEXT UNIQUE REFERENCES failure_events(event_id),
  change_event_id TEXT UNIQUE REFERENCES change_events(event_id),
  accepted_seq INTEGER NOT NULL CHECK(accepted_seq > 0),
  request_json TEXT NOT NULL,
  request_sha256 TEXT NOT NULL,
  requested_mode TEXT NOT NULL CHECK(requested_mode IN ('queued','interrupt')),
  effective_mode TEXT NOT NULL CHECK(effective_mode IN ('queued','interrupt')),
  interrupt_target_turn_id TEXT REFERENCES turns(turn_id),
  admission_result TEXT NOT NULL CHECK(admission_result IN ('queued','interrupt_requested','target_finished')),
  execution_seq INTEGER CHECK(execution_seq IS NULL OR execution_seq > 0),
  state TEXT NOT NULL CHECK(state IN ('queued','running','answered','failed','cancelled','interrupted')),
  handoff TEXT NOT NULL CHECK(handoff IN ('none','pending','offering','accepted','rejected','unknown')),
  body_json TEXT NOT NULL,
  UNIQUE(conversation_id,input_id),
  UNIQUE(conversation_id,accepted_seq),
  UNIQUE(conversation_id,execution_seq),
  CHECK((source_kind='user_input' AND input_id IS NOT NULL AND event_id IS NULL AND failure_event_id IS NULL AND change_event_id IS NULL) OR
        (source_kind='work_result' AND input_id IS NULL AND event_id IS NOT NULL AND failure_event_id IS NULL AND change_event_id IS NULL AND requested_mode='queued' AND effective_mode='queued' AND interrupt_target_turn_id IS NULL AND admission_result='queued') OR
        (source_kind='work_failure' AND input_id IS NULL AND event_id IS NULL AND failure_event_id IS NOT NULL AND change_event_id IS NULL AND requested_mode='queued' AND effective_mode='queued' AND interrupt_target_turn_id IS NULL AND admission_result='queued') OR
        (source_kind='change_outcome' AND input_id IS NULL AND event_id IS NULL AND failure_event_id IS NULL AND change_event_id IS NOT NULL AND requested_mode='queued' AND effective_mode='queued' AND interrupt_target_turn_id IS NULL AND admission_result='queued')),
  CHECK((requested_mode='queued' AND effective_mode='queued' AND interrupt_target_turn_id IS NULL AND admission_result='queued') OR
        (requested_mode='interrupt' AND interrupt_target_turn_id IS NOT NULL AND ((effective_mode='interrupt' AND admission_result='interrupt_requested') OR (effective_mode='queued' AND admission_result='target_finished')))),
  CHECK((state='queued' AND execution_seq IS NULL) OR state='cancelled' OR (state IN ('running','answered','failed','interrupted') AND execution_seq IS NOT NULL))
)
"""

SCHEMA_V6 = (
    *SCHEMA_V4[:3],
    *CHANGE_TABLES,
    TURN_TABLE,
    *SCHEMA_V4[4:],
    *DIRECTORY_TABLES,
)
