from __future__ import annotations

from typing import cast

from serafima_plugin_api import ConfigError
from serafima_plugin_api.context import JsonObject

from .assistant import _positive_int
from .assistant_ar import (
    event_sha256,
    validate_entry_trigger,
    validate_history_v2_input,
)
from .assistant_sc import (
    SC_TURN_VIEW_KEYS,
    _id,
    _turn_view_fields,
    validate_conversation_ref,
)
from .delivery import validate_intent_sha256, validate_target
from .execution import _object
from .tools import _nonempty
from .work import _goal
from .work_failure import validate_work_failure_ref


def failure_event_id_from_ref(ref: JsonObject) -> str:
    validate_work_failure_ref(ref, "failure_ref")
    work = cast(JsonObject, ref["work_ref"])
    return f"work-failure:{work['provider_instance_id']}:{work['work_id']}:{ref['failure_id']}"


def failure_event_sha256(payload: JsonObject) -> str:
    return event_sha256(payload)


def _event_ref(value: JsonObject, where: str) -> None:
    ref = validate_work_failure_ref(value["failure_ref"], f"{where}.failure_ref")
    if value["event_id"] != failure_event_id_from_ref(ref):
        raise ConfigError(f"{where}.event_id не соответствует WorkFailureRef")


def validate_failure_event_payload(value: object, where: str) -> JsonObject:
    payload = _object(
        value, {"event_id", "conversation_ref", "failure_ref", "reply_to"}, where
    )
    validate_conversation_ref(payload["conversation_ref"], f"{where}.conversation_ref")
    validate_target(payload["reply_to"], f"{where}.reply_to")
    _event_ref(payload, where)
    return payload


def validate_failure_event_receipt(value: object, where: str) -> JsonObject:
    receipt = _object(
        value,
        {
            "event_id",
            "event_sha256",
            "conversation_ref",
            "failure_ref",
            "turn_id",
            "accepted_seq",
        },
        where,
    )
    _event_ref(receipt, where)
    validate_intent_sha256(receipt["event_sha256"], f"{where}.event_sha256")
    validate_conversation_ref(receipt["conversation_ref"], f"{where}.conversation_ref")
    _nonempty(receipt["turn_id"], f"{where}.turn_id")
    _positive_int(receipt["accepted_seq"], f"{where}.accepted_seq")
    return receipt


def validate_entry_trigger_v3(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict) or value.get("source_kind") != "work_failure":
        return validate_entry_trigger(value, where)
    trigger = _object(
        value, {"source_kind", "event_id", "failure_ref", "goal", "reply_to"}, where
    )
    _event_ref(trigger, where)
    _goal(trigger["goal"], f"{where}.goal")
    validate_target(trigger["reply_to"], f"{where}.reply_to")
    return trigger


def validate_entry_view_v3(value: object, where: str) -> JsonObject:
    entry = _object(value, SC_TURN_VIEW_KEYS - {"input_id"} | {"trigger"}, where)
    _nonempty(entry["turn_id"], f"{where}.turn_id")
    _turn_view_fields(entry, where)
    validate_entry_trigger_v3(entry["trigger"], f"{where}.trigger")
    return entry


def validate_history_v3_input(value: object, where: str) -> JsonObject:
    return validate_history_v2_input(value, where)


def validate_history_v3_output(value: object, where: str) -> JsonObject:
    output = _object(
        value, {"conversation_id", "entries", "next_before_entry_seq"}, where
    )
    _id(output["conversation_id"], f"{where}.conversation_id")
    if not isinstance(output["entries"], list):
        raise ConfigError(f"{where}.entries должен быть массивом")
    for index, entry in enumerate(output["entries"]):
        validate_entry_view_v3(entry, f"{where}.entries[{index}]")
    if output["next_before_entry_seq"] is not None:
        _positive_int(output["next_before_entry_seq"], f"{where}.next_before_entry_seq")
    return output
