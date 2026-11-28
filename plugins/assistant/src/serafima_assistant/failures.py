from __future__ import annotations

from typing import cast

from serafima_plugin_api import ConfigError, ServiceError
from serafima_plugin_api.context import JsonObject, json_copy
from serafima_plugin_sdk import (
    WorkFailureClient,
    failure_event_sha256,
    validate_failure_event_payload,
    validate_failure_event_receipt,
)

from .store import ConversationStore


async def accept_failure(
    store: ConversationStore, work: WorkFailureClient, payload: JsonObject
) -> JsonObject:
    try:
        event = validate_failure_event_payload(json_copy(payload), "input")
    except ConfigError as exc:
        raise ServiceError("bad_request", str(exc), {}) from exc
    if event["conversation_ref"]["provider_instance_id"] != store.provider_instance_id:
        raise ServiceError(
            "failure_target_mismatch", "Событие адресовано другому экземпляру", {}
        )
    event_id = cast(str, event["event_id"])
    existing = store.get_failure_event(event_id)
    if existing is not None:
        if existing["request_sha256"] != failure_event_sha256(event):
            raise ServiceError(
                "failure_event_conflict", "Событие уже принято с другим содержимым", {}
            )
        return cast(JsonObject, existing["receipt"])
    if not store.conversation_exists(
        cast(str, event["conversation_ref"]["conversation_id"])
    ):
        raise ServiceError(
            "conversation_not_found", "Разговор для события не найден", {}
        )
    source = await work.failure_read({"failure_ref": event["failure_ref"]})
    target = source["assistant_return"]
    if (
        source["failure_ref"] != event["failure_ref"]
        or target["conversation_ref"] != event["conversation_ref"]
        or target["reply_to"] != event["reply_to"]
    ):
        raise ServiceError(
            "failure_target_mismatch",
            "Источник события не соответствует получателю",
            {},
        )
    receipt = store.accept_failure(event, source)
    try:
        return validate_failure_event_receipt(receipt, "output")
    except ConfigError as exc:
        raise ServiceError("assistant_store_error", str(exc), {}) from exc
