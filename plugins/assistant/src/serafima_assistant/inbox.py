from __future__ import annotations

from collections.abc import Callable
from typing import TypeVar, cast

from serafima_plugin_api import ConfigError, ServiceError
from serafima_plugin_api.context import JsonObject, json_copy
from serafima_plugin_sdk import (
    validate_admission_receipt,
    validate_ensure_input,
    validate_ensure_output,
    validate_sc_submit_input,
)

from .store import ConversationStore, StoreError

_T = TypeVar("_T")


def store_call(fn: Callable[[], _T]) -> _T:
    try:
        return fn()
    except StoreError as exc:
        raise ServiceError("assistant_store_error", str(exc), {}) from exc


def ensure_v1(store: ConversationStore, payload: JsonObject) -> JsonObject:
    try:
        validated = validate_ensure_input(payload, "input")
    except (ConfigError, ValueError) as exc:
        raise ServiceError("bad_request", str(exc), {}) from exc
    conversation_id = cast(str, validated["conversation_id"])
    store_call(lambda: store.ensure(conversation_id))
    result: JsonObject = {
        "conversation_ref": {
            "provider_instance_id": store.provider_instance_id,
            "conversation_id": conversation_id,
        }
    }
    try:
        validate_ensure_output(result, "output")
    except (ConfigError, ValueError) as exc:
        raise ServiceError("assistant_store_error", str(exc), {}) from exc
    return result


def submit_v1(store: ConversationStore, payload: JsonObject) -> JsonObject:
    try:
        validated = validate_sc_submit_input(json_copy(payload), "input")
    except (ConfigError, ValueError) as exc:
        raise ServiceError("bad_request", str(exc), {}) from exc
    receipt = store_call(lambda: store.admit(validated))
    try:
        validate_admission_receipt(receipt, "output")
    except (ConfigError, ValueError) as exc:
        raise ServiceError("assistant_store_error", str(exc), {}) from exc
    return receipt
