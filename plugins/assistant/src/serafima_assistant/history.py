from __future__ import annotations

from typing import cast

from serafima_plugin_api import ConfigError, ServiceError
from serafima_plugin_api.context import JsonObject, json_copy
from serafima_plugin_sdk import (
    validate_entry_view,
    validate_entry_view_v3,
    validate_history_v3_input,
    validate_history_v3_output,
    validate_history_v2_input,
    validate_history_v2_output,
    validate_sc_turn_id_input,
)
from serafima_plugin_sdk.contracts.change_outcome import (
    validate_entry_view_v4,
    validate_history_v4_input,
    validate_history_v4_output,
)
from serafima_plugin_api.context import canonical_json

from .store import ConversationStore, SCTurnRow
from .triggers import reply_target


def _bad_request(exc: ConfigError) -> ServiceError:
    return ServiceError("bad_request", str(exc), {})


def entry_trigger(row: SCTurnRow) -> JsonObject:
    request = row.request
    if row.source_kind == "user_input":
        return {
            "source_kind": "user_input",
            "input_id": request["input_id"],
            "text": request["text"],
            "source_ref": request["source_ref"],
            "reply_to": reply_target(row),
        }
    event = cast(JsonObject, row.event)
    if row.source_kind == "change_outcome":
        return {
            "source_kind": "change_outcome",
            "event_id": request["event_id"],
            "outcome_ref": event["outcome_ref"],
            "route_ref": event["route_ref"],
            "goal": event["goal"],
            "kind": event["kind"],
            "reply_to": reply_target(row),
        }
    if row.source_kind == "work_failure":
        return {
            "source_kind": "work_failure",
            "event_id": request["event_id"],
            "failure_ref": event["failure_ref"],
            "goal": event["goal"],
            "reply_to": reply_target(row),
        }
    payload = cast(JsonObject, event["model_payload"])
    return {
        "source_kind": "work_result",
        "event_id": request["event_id"],
        "accepted_result_ref": event["accepted_result_ref"],
        "goal": event["goal"],
        "reply_to": reply_target(row),
        "text_sha256": payload["text_sha256"],
        "omitted_chars": payload["omitted_chars"],
    }


def entry_view(row: SCTurnRow, version: int = 2) -> JsonObject:
    if row.source_kind == "change_outcome" and version != 4:
        raise ServiceError(
            "unsupported_protocol", "Инженерному исходу требуется история V4", {}
        )
    basis = cast("JsonObject | None", row.body["context_basis"])
    materialization = cast("JsonObject | None", row.body["context_materialization"])
    view: JsonObject = {
        "turn_id": row.turn_id,
        "state": row.state,
        "cancel_requested": cast(bool, row.body["cancel_requested"]),
        "reply_id": (
            None
            if row.body["reply"] is None
            else cast(str, cast(JsonObject, row.body["reply"])["id"])
        ),
        "text": (
            None
            if row.body["reply"] is None
            else cast(str, cast(JsonObject, row.body["reply"])["text"])
        ),
        "handoff": row.handoff,
        "receipt": row.body["receipt"],
        "error": row.body["error"],
        "delivery_error": row.body["delivery_error"],
        "conversation_id": row.conversation_id,
        "accepted_seq": row.accepted_seq,
        "execution_seq": row.execution_seq,
        "requested_mode": row.requested_mode,
        "effective_mode": row.effective_mode,
        "target_turn_id": row.interrupt_target_turn_id,
        "context_revision": (
            None if basis is None else cast(int, basis["context_revision"])
        ),
        "context_basis_sha256": (
            None if basis is None else cast(str, basis["basis_sha256"])
        ),
        "prepared_sha256": (
            None
            if materialization is None
            else cast(str, materialization["prepared_sha256"])
        ),
        "trigger": entry_trigger(row),
    }
    try:
        {2: validate_entry_view, 3: validate_entry_view_v3, 4: validate_entry_view_v4}[
            version
        ](view, "view")
    except ConfigError as exc:
        raise ServiceError("assistant_store_error", str(exc), {}) from exc
    return view


def get_v2(store: ConversationStore, payload: JsonObject) -> JsonObject:
    return _get(store, payload, 2)


def get_v3(store: ConversationStore, payload: JsonObject) -> JsonObject:
    return _get(store, payload, 3)


def get_v4(store: ConversationStore, payload: JsonObject) -> JsonObject:
    return _get(store, payload, 4)


def _get(store: ConversationStore, payload: JsonObject, version: int) -> JsonObject:
    try:
        validated = validate_sc_turn_id_input(json_copy(payload), "input")
    except ConfigError as exc:
        raise _bad_request(exc) from exc
    row = store.get_turn(
        cast(str, validated["conversation_id"]), cast(str, validated["turn_id"])
    )
    if row is None:
        raise ServiceError("not_found", f"ход {validated['turn_id']} не найден", {})
    return entry_view(row, version)


def history_v2(store: ConversationStore, payload: JsonObject) -> JsonObject:
    return _history(store, payload, 2)


def history_v3(store: ConversationStore, payload: JsonObject) -> JsonObject:
    return _history(store, payload, 3)


def history_v4(store: ConversationStore, payload: JsonObject) -> JsonObject:
    return _history(store, payload, 4)


def _history(store: ConversationStore, payload: JsonObject, version: int) -> JsonObject:
    try:
        validator = {
            2: validate_history_v2_input,
            3: validate_history_v3_input,
            4: validate_history_v4_input,
        }[version]
        validated = validator(json_copy(payload), "input")
    except ConfigError as exc:
        raise _bad_request(exc) from exc
    conversation_id = cast(str, validated["conversation_id"])
    size = cast(int, validated["limit"])
    before = cast("int | None", validated["before_entry_seq"])
    rows = store.list_turns(conversation_id, before, size + 1)
    has_earlier = len(rows) > size
    page = rows[len(rows) - size :] if has_earlier else rows
    next_before = page[0].accepted_seq if has_earlier else None
    result: JsonObject = {
        "conversation_id": conversation_id,
        "entries": [entry_view(row, version) for row in page],
        "next_before_entry_seq": next_before,
    }
    if version == 4:
        while len(canonical_json(result).encode()) > 1048576:
            if len(page) <= 1:
                raise ServiceError(
                    "entry_too_large", "Ход не помещается в ограниченную историю", {}
                )
            page = page[1:]
            result["entries"] = [entry_view(row, version) for row in page]
            result["next_before_entry_seq"] = page[0].accepted_seq
    try:
        {
            2: validate_history_v2_output,
            3: validate_history_v3_output,
            4: validate_history_v4_output,
        }[version](result, "output")
    except ConfigError as exc:
        raise ServiceError("assistant_store_error", str(exc), {}) from exc
    return result
