"""Model preferences and accepted routing share the Assistant schema7 writer."""

from .change_schema import SCHEMA_V6

MODEL_TABLES = (
    "CREATE TABLE model_preferences(singleton INTEGER PRIMARY KEY CHECK(singleton=1),revision INTEGER NOT NULL CHECK(revision>=0),last_model_id TEXT)",
    "CREATE TABLE conversation_models(conversation_id TEXT PRIMARY KEY NOT NULL REFERENCES conversations(conversation_id),model_id TEXT NOT NULL)",
    "CREATE TABLE model_commands(request_id TEXT PRIMARY KEY NOT NULL,request_json TEXT NOT NULL,receipt_json TEXT NOT NULL)",
    "CREATE TABLE turn_models(turn_id TEXT PRIMARY KEY NOT NULL REFERENCES turns(turn_id),route_json TEXT NOT NULL,route_sha256 TEXT NOT NULL,receipt_json TEXT NOT NULL)",
)

SCHEMA_V7 = (*SCHEMA_V6, *MODEL_TABLES)
