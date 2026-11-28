from __future__ import annotations

from typing import TYPE_CHECKING, cast

from serafima_plugin_api import ConfigError, ServiceError
from serafima_plugin_api.context import JsonObject, json_copy
from serafima_plugin_sdk import (
    validate_conversation_origin,
    validate_origin_read_input,
    validate_origin_read_output,
)

if TYPE_CHECKING:
    from .store import ConversationStore, SCTurnRow


def turn_origin(store: ConversationStore, row: SCTurnRow) -> JsonObject:
    if row.source_kind != "user_input":
        raise ServiceError(
            "origin_unavailable",
            f"origin хода {row.turn_id} недоступен",
            {},
        )
    origin: JsonObject = {
        "kind": "conversation",
        "conversation_ref": {
            "provider_instance_id": store.provider_instance_id,
            "conversation_id": row.conversation_id,
        },
        "turn_id": row.turn_id,
        "reply_to": row.request["reply_to"],
    }
    try:
        return validate_conversation_origin(origin, "origin")
    except (ConfigError, ValueError) as exc:
        raise ServiceError("assistant_store_error", str(exc), {}) from exc


def read_origin(store: ConversationStore, payload: JsonObject) -> JsonObject:
    try:
        query = validate_origin_read_input(json_copy(payload), "input")
    except ConfigError as exc:
        raise ServiceError("bad_request", str(exc), {}) from exc
    row = store.get_turn(
        cast(str, query["conversation_id"]), cast(str, query["turn_id"])
    )
    if row is None:
        raise ServiceError("not_found", f"ход {query['turn_id']} не найден", {})
    output: JsonObject = {
        "origin": turn_origin(store, row),
        "state": row.state,
        "cancel_requested": cast(bool, row.body["cancel_requested"]),
    }
    try:
        return validate_origin_read_output(output, "output")
    except (ConfigError, ValueError) as exc:
        raise ServiceError("assistant_store_error", str(exc), {}) from exc
