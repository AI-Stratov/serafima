"""Shared leaf constants and row types for assistant store, context, and triggers."""

from __future__ import annotations

from dataclasses import dataclass
from importlib.resources import files

from serafima_plugin_api.context import JsonObject

SOURCE_PROMPT = (
    files("serafima_assistant").joinpath("data", "system.txt").read_text("utf-8")
).rstrip("\n")

MATERIALIZATION_KEYS = frozenset(
    {"blocks", "used_source_turn_ids", "prepared_messages", "prepared_sha256"}
)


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
