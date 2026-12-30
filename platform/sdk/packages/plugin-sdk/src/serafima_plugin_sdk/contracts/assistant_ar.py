from __future__ import annotations

import hashlib
from typing import cast

from serafima_plugin_api import ConfigError
from serafima_plugin_api.context import JsonObject, canonical_json

from . import _exact_keys
from ._primitives import (
    EXCERPT_HEAD_CHARS,
    EXCERPT_TAIL_CHARS,
    EXCERPT_WHOLE_MAX_CHARS,
    TEXT_MAX_CHARS,
    goal_text as _goal,
    instance_id_text as _instance_id,
    result_text as _result_text,
)
from .assistant import _positive_int, validate_turn_state
from .assistant_sc import (
    SC_TURN_VIEW_KEYS,
    _id,
    _nonnegative_int,
    _turn_view_fields,
    validate_conversation_ref,
)
from .delivery import validate_intent_sha256, validate_target
from .tools import _nonempty


def _validate_work_ref(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"provider_instance_id", "work_id"}, where)
    _instance_id(value["provider_instance_id"], f"{where}.provider_instance_id")
    _id(value["work_id"], f"{where}.work_id")
    return cast(JsonObject, value)


def validate_accepted_result_ref(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"work_ref", "result_id", "sha256"}, where)
    _validate_work_ref(value["work_ref"], f"{where}.work_ref")
    _id(value["result_id"], f"{where}.result_id")
    validate_intent_sha256(value["sha256"], f"{where}.sha256")
    return cast(JsonObject, value)


EXCERPT_POLICY = "head4000_tail2000.v0"
EVENT_ID_MAX_CHARS = 194


def validate_conversation_origin(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"kind", "conversation_ref", "turn_id", "reply_to"}, where)
    if value["kind"] != "conversation":
        raise ConfigError(f'{where}.kind должен быть "conversation"')
    validate_conversation_ref(value["conversation_ref"], f"{where}.conversation_ref")
    _nonempty(value["turn_id"], f"{where}.turn_id")
    validate_target(value["reply_to"], f"{where}.reply_to")
    return cast(JsonObject, value)


def validate_origin_read_input(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"conversation_id", "turn_id"}, where)
    _id(value["conversation_id"], f"{where}.conversation_id")
    _nonempty(value["turn_id"], f"{where}.turn_id")
    return cast(JsonObject, value)


def validate_origin_read_output(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"origin", "state", "cancel_requested"}, where)
    validate_conversation_origin(value["origin"], f"{where}.origin")
    validate_turn_state(value["state"], f"{where}.state")
    if not isinstance(value["cancel_requested"], bool):
        raise ConfigError(f"{where}.cancel_requested должен быть булевым")
    return cast(JsonObject, value)


def validate_event_id(value: object, where: str) -> str:
    if not isinstance(value, str):
        raise ConfigError(f"{where} должен быть строкой")
    if len(value) > EVENT_ID_MAX_CHARS:
        raise ConfigError(
            f"{where} должен быть не длиннее {EVENT_ID_MAX_CHARS} символов"
        )
    parts = value.split(":")
    if len(parts) != 3:
        raise ConfigError(f"{where} должен быть <work_provider>:<work_id>:<result_id>")
    _instance_id(parts[0], f"{where}.work_provider")
    _id(parts[1], f"{where}.work_id")
    _id(parts[2], f"{where}.result_id")
    return value


def event_id_from_ref(ref: JsonObject) -> str:
    work_ref = cast(JsonObject, ref["work_ref"])
    return (
        f"{work_ref['provider_instance_id']}:{work_ref['work_id']}:{ref['result_id']}"
    )


def _check_event_id_matches_ref(value: JsonObject, where: str) -> None:
    ref = cast(JsonObject, value["accepted_result_ref"])
    if value["event_id"] != event_id_from_ref(ref):
        raise ConfigError(
            f"{where}.event_id должен быть <work_provider>:<work_id>:<result_id>"
            " из AcceptedResultRef"
        )


def validate_event_payload(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(
        value,
        {"event_id", "conversation_ref", "accepted_result_ref", "reply_to"},
        where,
    )
    validate_event_id(value["event_id"], f"{where}.event_id")
    validate_conversation_ref(value["conversation_ref"], f"{where}.conversation_ref")
    validate_accepted_result_ref(
        value["accepted_result_ref"], f"{where}.accepted_result_ref"
    )
    validate_target(value["reply_to"], f"{where}.reply_to")
    _check_event_id_matches_ref(cast(JsonObject, value), where)
    return cast(JsonObject, value)


def event_sha256(payload: JsonObject) -> str:
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


def validate_event_receipt(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(
        value,
        {
            "event_id",
            "event_sha256",
            "conversation_ref",
            "accepted_result_ref",
            "turn_id",
            "accepted_seq",
        },
        where,
    )
    validate_event_id(value["event_id"], f"{where}.event_id")
    validate_intent_sha256(value["event_sha256"], f"{where}.event_sha256")
    validate_conversation_ref(value["conversation_ref"], f"{where}.conversation_ref")
    validate_accepted_result_ref(
        value["accepted_result_ref"], f"{where}.accepted_result_ref"
    )
    _nonempty(value["turn_id"], f"{where}.turn_id")
    _positive_int(value["accepted_seq"], f"{where}.accepted_seq")
    _check_event_id_matches_ref(cast(JsonObject, value), where)
    return cast(JsonObject, value)


def build_model_payload(
    text: str, goal: str, accepted_result_ref: JsonObject
) -> JsonObject:
    _result_text(text, "text")
    goal = _goal(goal, "goal")
    ref = validate_accepted_result_ref(accepted_result_ref, "accepted_result_ref")
    total = len(text)
    if total <= EXCERPT_WHOLE_MAX_CHARS:
        head, tail, omitted = text, "", 0
    else:
        head, tail, omitted = (
            text[:EXCERPT_HEAD_CHARS],
            text[-EXCERPT_TAIL_CHARS:],
            total - EXCERPT_WHOLE_MAX_CHARS,
        )
    return {
        "kind": "work_result",
        "accepted_result_ref": ref,
        "goal": goal,
        "excerpt_policy": EXCERPT_POLICY,
        "text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        "total_chars": total,
        "head": head,
        "tail": tail,
        "omitted_chars": omitted,
    }


def validate_model_payload(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(
        value,
        {
            "kind",
            "accepted_result_ref",
            "goal",
            "excerpt_policy",
            "text_sha256",
            "total_chars",
            "head",
            "tail",
            "omitted_chars",
        },
        where,
    )
    if value["kind"] != "work_result":
        raise ConfigError(f'{where}.kind должен быть "work_result"')
    validate_accepted_result_ref(
        value["accepted_result_ref"], f"{where}.accepted_result_ref"
    )
    _goal(value["goal"], f"{where}.goal")
    if value["excerpt_policy"] != EXCERPT_POLICY:
        raise ConfigError(f'{where}.excerpt_policy должен быть "{EXCERPT_POLICY}"')
    validate_intent_sha256(value["text_sha256"], f"{where}.text_sha256")
    total = _positive_int(value["total_chars"], f"{where}.total_chars")
    if total > TEXT_MAX_CHARS:
        raise ConfigError(
            f"{where}.total_chars должен быть не длиннее {TEXT_MAX_CHARS}"
        )
    for name in ("head", "tail"):
        if not isinstance(value[name], str):
            raise ConfigError(f"{where}.{name} должен быть строкой")
    omitted = _nonnegative_int(value["omitted_chars"], f"{where}.omitted_chars")
    if total <= EXCERPT_WHOLE_MAX_CHARS:
        expected = (total, 0, 0)
    else:
        expected = (
            EXCERPT_HEAD_CHARS,
            EXCERPT_TAIL_CHARS,
            total - EXCERPT_WHOLE_MAX_CHARS,
        )
    actual = (len(cast(str, value["head"])), len(cast(str, value["tail"])), omitted)
    if actual != expected:
        raise ConfigError(
            f"{where}: head, tail и omitted_chars должны соответствовать"
            f" {EXCERPT_POLICY}"
        )
    return cast(JsonObject, value)


def validate_entry_trigger(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    kind = value.get("source_kind")
    if kind == "user_input":
        _exact_keys(
            value,
            {"source_kind", "input_id", "text", "source_ref", "reply_to"},
            where,
        )
        _nonempty(value["input_id"], f"{where}.input_id")
        _nonempty(value["text"], f"{where}.text")
        _nonempty(value["source_ref"], f"{where}.source_ref")
        validate_target(value["reply_to"], f"{where}.reply_to")
    elif kind == "work_result":
        _exact_keys(
            value,
            {
                "source_kind",
                "event_id",
                "accepted_result_ref",
                "goal",
                "reply_to",
                "text_sha256",
                "omitted_chars",
            },
            where,
        )
        validate_event_id(value["event_id"], f"{where}.event_id")
        validate_accepted_result_ref(
            value["accepted_result_ref"], f"{where}.accepted_result_ref"
        )
        _goal(value["goal"], f"{where}.goal")
        validate_target(value["reply_to"], f"{where}.reply_to")
        validate_intent_sha256(value["text_sha256"], f"{where}.text_sha256")
        _nonnegative_int(value["omitted_chars"], f"{where}.omitted_chars")
        _check_event_id_matches_ref(cast(JsonObject, value), where)
    else:
        raise ConfigError(f"{where}.source_kind должен быть user_input или work_result")
    return cast(JsonObject, value)


def validate_entry_view(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, SC_TURN_VIEW_KEYS - {"input_id"} | {"trigger"}, where)
    _nonempty(value["turn_id"], f"{where}.turn_id")
    _turn_view_fields(value, where)
    validate_entry_trigger(value["trigger"], f"{where}.trigger")
    return cast(JsonObject, value)


def validate_history_v2_input(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"conversation_id", "before_entry_seq", "limit"}, where)
    _id(value["conversation_id"], f"{where}.conversation_id")
    if value["before_entry_seq"] is not None:
        _positive_int(value["before_entry_seq"], f"{where}.before_entry_seq")
    limit = _positive_int(value["limit"], f"{where}.limit")
    if limit > 100:
        raise ConfigError(f"{where}.limit должен быть от 1 до 100")
    return cast(JsonObject, value)


def validate_history_v2_output(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"conversation_id", "entries", "next_before_entry_seq"}, where)
    _id(value["conversation_id"], f"{where}.conversation_id")
    entries = value["entries"]
    if not isinstance(entries, list):
        raise ConfigError(f"{where}.entries должен быть массивом")
    for index, item in enumerate(entries):
        validate_entry_view(item, f"{where}.entries[{index}]")
    if value["next_before_entry_seq"] is not None:
        _positive_int(value["next_before_entry_seq"], f"{where}.next_before_entry_seq")
    return cast(JsonObject, value)


def validate_result_get_input(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"conversation_id", "event_id"}, where)
    _id(value["conversation_id"], f"{where}.conversation_id")
    validate_event_id(value["event_id"], f"{where}.event_id")
    return cast(JsonObject, value)


def _check_excerpt(source_text: str, payload: JsonObject, where: str) -> None:
    total = len(source_text)
    if total <= EXCERPT_WHOLE_MAX_CHARS:
        expected = (source_text, "", 0, total)
    else:
        expected = (
            source_text[:EXCERPT_HEAD_CHARS],
            source_text[-EXCERPT_TAIL_CHARS:],
            total - EXCERPT_WHOLE_MAX_CHARS,
            total,
        )
    actual = (
        payload["head"],
        payload["tail"],
        payload["omitted_chars"],
        payload["total_chars"],
    )
    if actual != expected:
        raise ConfigError(
            f"{where}.model_payload должен быть выдержкой head4000_tail2000.v0 из source.text"
        )


def validate_result_get_output(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"receipt", "entry", "source", "model_payload"}, where)
    receipt = validate_event_receipt(value["receipt"], f"{where}.receipt")
    entry = cast(JsonObject, value["entry"])
    validate_entry_view(entry, f"{where}.entry")
    source = value["source"]
    if not isinstance(source, dict):
        raise ConfigError(f"{where}.source должен быть объектом")
    _exact_keys(source, {"goal", "text"}, f"{where}.source")
    source_goal = _goal(source["goal"], f"{where}.source.goal")
    source_text = _result_text(source["text"], f"{where}.source.text")
    payload = validate_model_payload(value["model_payload"], f"{where}.model_payload")
    trigger = cast(JsonObject, entry["trigger"])
    if trigger["source_kind"] != "work_result":
        raise ConfigError(f"{where}.entry.trigger.source_kind должен быть work_result")
    ref = cast(JsonObject, receipt["accepted_result_ref"])
    conversation = cast(JsonObject, receipt["conversation_ref"])
    if receipt["event_id"] != trigger["event_id"]:
        raise ConfigError(f"{where}: event_id в receipt и entry должен совпадать")
    if ref != trigger["accepted_result_ref"] or ref != payload["accepted_result_ref"]:
        raise ConfigError(
            f"{where}: accepted_result_ref в receipt, entry и model_payload должен совпадать"
        )
    if conversation["conversation_id"] != entry["conversation_id"]:
        raise ConfigError(
            f"{where}: conversation_ref в receipt должен совпадать с entry.conversation_id"
        )
    if trigger["goal"] != source_goal or payload["goal"] != source_goal:
        raise ConfigError(
            f"{where}: goal в entry, source и model_payload должен совпадать"
        )
    text_sha256 = hashlib.sha256(source_text.encode("utf-8")).hexdigest()
    if payload["text_sha256"] != text_sha256 or trigger["text_sha256"] != text_sha256:
        raise ConfigError(f"{where}: text_sha256 должен быть sha256 source.text")
    if ref["sha256"] != text_sha256:
        raise ConfigError(
            f"{where}: sha256 в accepted_result_ref должен быть sha256 source.text"
        )
    if payload["total_chars"] != len(source_text):
        raise ConfigError(f"{where}.model_payload должен описывать source.text")
    _check_excerpt(source_text, payload, where)
    return cast(JsonObject, value)
