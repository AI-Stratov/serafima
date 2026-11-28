from __future__ import annotations

import hashlib
from typing import cast

from serafima_plugin_api import (
    ConfigError,
    ServiceError,
)
from serafima_plugin_api.context import JsonObject, canonical_json, json_copy
from serafima_plugin_sdk import (
    WorkClient,
    build_model_payload,
    validate_event_payload,
    validate_event_receipt,
    validate_result_get_input,
    validate_result_get_output,
)

from .history import entry_view
from .store import ConversationStore, StoreError


def _bad_request(exc: ConfigError) -> ServiceError:
    return ServiceError("bad_request", str(exc), {})


async def accept_event(
    store: ConversationStore,
    work: WorkClient,
    payload: JsonObject,
) -> JsonObject:
    try:
        event = validate_event_payload(json_copy(payload), "input")
    except ConfigError as exc:
        raise _bad_request(exc) from exc
    if event["conversation_ref"]["provider_instance_id"] != store.provider_instance_id:
        raise ServiceError(
            "result_target_mismatch",
            "conversation_ref события указывает на другой экземпляр",
            {},
        )
    event_id = cast(str, event["event_id"])
    request_sha256 = hashlib.sha256(canonical_json(event).encode("utf-8")).hexdigest()
    existing = store.get_event(event_id)
    if existing is not None:
        if existing.request_sha256 != request_sha256:
            raise ServiceError(
                "result_event_conflict",
                f"event {event_id} уже принят с другим payload",
                {},
            )
        return dict(existing.receipt)
    conversation_id = cast(str, event["conversation_ref"]["conversation_id"])
    if not store.conversation_exists(conversation_id):
        raise ServiceError(
            "conversation_not_found",
            f"разговор {conversation_id} не найден",
            {},
        )
    read = await work.result_read({"accepted_result_ref": event["accepted_result_ref"]})
    assistant_return = read["assistant_return"]
    if (
        assistant_return is None
        or assistant_return["conversation_ref"] != event["conversation_ref"]
        or assistant_return["reply_to"] != event["reply_to"]
    ):
        raise ServiceError(
            "result_target_mismatch",
            f"assistant_return результата не совпадает с event {event_id}",
            {},
        )
    model_payload = build_model_payload(
        read["text"], read["goal"], event["accepted_result_ref"]
    )
    receipt = store.accept_event(
        event,
        goal=read["goal"],
        result_text=read["text"],
        model_payload=model_payload,
    )
    try:
        return validate_event_receipt(receipt, "output")
    except ConfigError as exc:
        raise ServiceError("assistant_store_error", str(exc), {}) from exc


def get_result(store: ConversationStore, payload: JsonObject) -> JsonObject:
    try:
        query = validate_result_get_input(json_copy(payload), "input")
    except ConfigError as exc:
        raise _bad_request(exc) from exc
    event = store.get_event(cast(str, query["event_id"]))
    if event is None:
        raise ServiceError("not_found", f"event {query['event_id']} не найден", {})
    turn = store.get_turn_by_event(event.event_id)
    if turn is None:
        raise StoreError(f"event {event.event_id} без хода")
    if turn.conversation_id != query["conversation_id"]:
        raise ServiceError(
            "event_mismatch",
            f"event {event.event_id} принадлежит другому разговору",
            {},
        )
    output: JsonObject = {
        "receipt": dict(event.receipt),
        "entry": entry_view(turn),
        "source": {"goal": event.goal, "text": event.result_text},
        "model_payload": dict(event.model_payload),
    }
    try:
        return validate_result_get_output(output, "output")
    except ConfigError as exc:
        raise ServiceError("assistant_store_error", str(exc), {}) from exc
