from __future__ import annotations

import hashlib
from collections.abc import Callable
from typing import cast

from serafima_plugin_api import ConfigError
from serafima_plugin_api.context import JsonObject

from . import _exact_keys
from .assistant import _positive_int
from .assistant_sc import _id, validate_conversation_ref
from .delivery import validate_intent_sha256, validate_target
from .tools import _nonempty

from ._primitives import (  # noqa: F401
    EXCERPT_HEAD_CHARS,
    EXCERPT_TAIL_CHARS,
    EXCERPT_WHOLE_MAX_CHARS,
    GOAL_MAX_CHARS,
    ISSUER_MAX_CHARS,
    TEXT_MAX_CHARS,
    goal_text as _goal,
    instance_id_text as _instance_id,
    result_text as _result_text,
)

CONTEXT_TEXT_MAX_CHARS = 16000
RESOURCE_REFS_MAX = 32
RESOURCE_REF_MAX_CHARS = 2048
LOOKUP_RESULTS = ("found", "not_found")
LANE_STATUSES = ("none", "pending", "blocked", "accepted")
FAULT_MODES = (
    "none",
    "accept_ack_loss",
    "result_read_unavailable",
    "result_read_bad_hash",
    "assistant_ack_loss",
    "workspace_ack_loss",
    "assistant_before_call_hold",
    "workspace_before_call_hold",
    "assistant_ack_hold_then_loss",
    "assistant_bad_receipt",
)


def _nullable_object(value: object, where: str) -> None:
    if value is not None and not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом или null")


def _nullable_string(value: object, where: str) -> None:
    if value is not None and not isinstance(value, str):
        raise ConfigError(f"{where} должен быть строкой или null")


def _text_sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def validate_session_ref(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"provider_instance_id", "session_id"}, where)
    _instance_id(value["provider_instance_id"], f"{where}.provider_instance_id")
    _id(value["session_id"], f"{where}.session_id")
    return cast(JsonObject, value)


def validate_result_target(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"session_ref", "conversation_ref"}, where)
    validate_session_ref(value["session_ref"], f"{where}.session_ref")
    validate_conversation_ref(value["conversation_ref"], f"{where}.conversation_ref")
    return cast(JsonObject, value)


def validate_admission_key(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"issuer_instance_id", "launch_id"}, where)
    _instance_id(value["issuer_instance_id"], f"{where}.issuer_instance_id")
    validate_intent_sha256(value["launch_id"], f"{where}.launch_id")
    return cast(JsonObject, value)


def validate_resource_ref(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"uri", "revision"}, where)
    for name in ("uri", "revision"):
        item = value[name]
        if not isinstance(item, str) or not item or len(item) > RESOURCE_REF_MAX_CHARS:
            raise ConfigError(
                f"{where}.{name} должен быть от 1 до {RESOURCE_REF_MAX_CHARS} символов"
            )
    return cast(JsonObject, value)


def validate_context_snapshot(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(
        value,
        {"project_ref", "project_resource_revision", "context_text", "resource_refs"},
        where,
    )
    _nullable_object(value["project_ref"], f"{where}.project_ref")
    _nullable_string(
        value["project_resource_revision"], f"{where}.project_resource_revision"
    )
    context_text = value["context_text"]
    if not isinstance(context_text, str) or len(context_text) > CONTEXT_TEXT_MAX_CHARS:
        raise ConfigError(
            f"{where}.context_text должен быть от 0 до {CONTEXT_TEXT_MAX_CHARS} символов"
        )
    refs = value["resource_refs"]
    if not isinstance(refs, list):
        raise ConfigError(f"{where}.resource_refs должен быть массивом")
    if len(refs) > RESOURCE_REFS_MAX:
        raise ConfigError(
            f"{where}.resource_refs должен быть не длиннее {RESOURCE_REFS_MAX} элементов"
        )
    for index, item in enumerate(refs):
        validate_resource_ref(item, f"{where}.resource_refs[{index}]")
    return cast(JsonObject, value)


def validate_ws_proposal_origin(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(
        value, {"workspace_instance_id", "proposal_id", "content_revision"}, where
    )
    _instance_id(value["workspace_instance_id"], f"{where}.workspace_instance_id")
    _id(value["proposal_id"], f"{where}.proposal_id")
    _positive_int(value["content_revision"], f"{where}.content_revision")
    return cast(JsonObject, value)


def validate_launch_snapshot(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(
        value,
        {"launch_id", "origin", "goal", "context_snapshot", "result_target"},
        where,
    )
    validate_intent_sha256(value["launch_id"], f"{where}.launch_id")
    if value["origin"] is not None:
        validate_ws_proposal_origin(value["origin"], f"{where}.origin")
    _goal(value["goal"], f"{where}.goal")
    validate_context_snapshot(value["context_snapshot"], f"{where}.context_snapshot")
    if value["result_target"] is not None:
        validate_result_target(value["result_target"], f"{where}.result_target")
    return cast(JsonObject, value)


def validate_assistant_return(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"conversation_ref", "reply_to"}, where)
    validate_conversation_ref(value["conversation_ref"], f"{where}.conversation_ref")
    validate_target(value["reply_to"], f"{where}.reply_to")
    return cast(JsonObject, value)


def validate_work_ref(value: object, where: str) -> JsonObject:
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
    validate_work_ref(value["work_ref"], f"{where}.work_ref")
    _id(value["result_id"], f"{where}.result_id")
    validate_intent_sha256(value["sha256"], f"{where}.sha256")
    return cast(JsonObject, value)


def validate_work_accept_input(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"key", "snapshot", "assistant_return"}, where)
    validate_admission_key(value["key"], f"{where}.key")
    validate_launch_snapshot(value["snapshot"], f"{where}.snapshot")
    if value["assistant_return"] is not None:
        validate_assistant_return(
            value["assistant_return"], f"{where}.assistant_return"
        )
    return cast(JsonObject, value)


def validate_work_admission(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"key", "work_ref", "intent_sha256"}, where)
    validate_admission_key(value["key"], f"{where}.key")
    validate_work_ref(value["work_ref"], f"{where}.work_ref")
    validate_intent_sha256(value["intent_sha256"], f"{where}.intent_sha256")
    return cast(JsonObject, value)


def validate_work_lookup_input(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"key"}, where)
    validate_admission_key(value["key"], f"{where}.key")
    return cast(JsonObject, value)


def validate_work_lookup_output(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    status = value.get("status")
    if status == "found":
        _exact_keys(value, {"status", "admission"}, where)
        validate_work_admission(value["admission"], f"{where}.admission")
    elif status == "not_found":
        _exact_keys(value, {"status"}, where)
    else:
        raise ConfigError(
            f"{where}.status должен быть одним из: {', '.join(LOOKUP_RESULTS)}"
        )
    return cast(JsonObject, value)


def validate_work_result_read_input(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"accepted_result_ref"}, where)
    validate_accepted_result_ref(
        value["accepted_result_ref"], f"{where}.accepted_result_ref"
    )
    return cast(JsonObject, value)


def _check_text_hash(value: JsonObject, where: str) -> None:
    text = cast(str, value["text"])
    ref = cast(JsonObject, value["accepted_result_ref"])
    if _text_sha256(text) != ref["sha256"]:
        raise ConfigError(
            f"{where}: sha256 текста должен совпадать с accepted_result_ref.sha256"
        )


def validate_work_result_read_output(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(
        value, {"accepted_result_ref", "text", "goal", "assistant_return"}, where
    )
    validate_accepted_result_ref(
        value["accepted_result_ref"], f"{where}.accepted_result_ref"
    )
    _result_text(value["text"], f"{where}.text")
    _goal(value["goal"], f"{where}.goal")
    if value["assistant_return"] is not None:
        validate_assistant_return(
            value["assistant_return"], f"{where}.assistant_return"
        )
    _check_text_hash(cast(JsonObject, value), where)
    return cast(JsonObject, value)


def validate_work_result_read_output_v0(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"accepted_result_ref", "text"}, where)
    validate_accepted_result_ref(
        value["accepted_result_ref"], f"{where}.accepted_result_ref"
    )
    _result_text(value["text"], f"{where}.text")
    _check_text_hash(cast(JsonObject, value), where)
    return cast(JsonObject, value)


def validate_lane_error(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"code", "message", "details"}, where)
    _nonempty(value["code"], f"{where}.code")
    _nonempty(value["message"], f"{where}.message")
    if not isinstance(value["details"], dict):
        raise ConfigError(f"{where}.details должен быть объектом")
    return cast(JsonObject, value)


def validate_lane_view(
    value: object,
    where: str,
    validate_receipt: Callable[[object, str], JsonObject],
) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"status", "receipt", "error"}, where)
    status = value["status"]
    if status not in LANE_STATUSES:
        raise ConfigError(
            f"{where}.status должен быть одним из: {', '.join(LANE_STATUSES)}"
        )
    receipt = value["receipt"]
    error = value["error"]
    if status == "none" and (receipt is not None or error is not None):
        raise ConfigError(f"{where}: status none требует receipt=null и error=null")
    if status == "pending":
        if receipt is not None:
            raise ConfigError(f"{where}: status pending требует receipt=null")
        if error is not None:
            validate_lane_error(error, f"{where}.error")
    if status == "blocked":
        if receipt is not None:
            raise ConfigError(f"{where}: status blocked требует receipt=null")
        if error is None:
            raise ConfigError(f"{where}: status blocked требует error")
        validate_lane_error(error, f"{where}.error")
    if status == "accepted":
        if receipt is None:
            raise ConfigError(f"{where}: status accepted требует receipt")
        validate_receipt(receipt, f"{where}.receipt")
        if error is not None:
            raise ConfigError(f"{where}: status accepted требует error=null")
    return cast(JsonObject, value)


def validate_fixture_accept_result_input(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"work_ref", "text"}, where)
    validate_work_ref(value["work_ref"], f"{where}.work_ref")
    _result_text(value["text"], f"{where}.text")
    return cast(JsonObject, value)


def validate_fixture_accept_result_output(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"accepted_result_ref"}, where)
    validate_accepted_result_ref(
        value["accepted_result_ref"], f"{where}.accepted_result_ref"
    )
    return cast(JsonObject, value)


def validate_fixture_flush_input(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"work_ref"}, where)
    validate_work_ref(value["work_ref"], f"{where}.work_ref")
    return cast(JsonObject, value)


def validate_fixture_status_output(value: object, where: str) -> JsonObject:
    from .assistant_ar import validate_event_receipt

    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(
        value,
        {"work_ref", "admission", "accepted_result_ref", "assistant", "workspace"},
        where,
    )
    validate_work_ref(value["work_ref"], f"{where}.work_ref")
    if value["admission"] is not None:
        validate_work_admission(value["admission"], f"{where}.admission")
    if value["accepted_result_ref"] is not None:
        validate_accepted_result_ref(
            value["accepted_result_ref"], f"{where}.accepted_result_ref"
        )
    validate_lane_view(value["assistant"], f"{where}.assistant", validate_event_receipt)
    validate_lane_view(
        value["workspace"], f"{where}.workspace", validate_publication_receipt
    )
    return cast(JsonObject, value)


def validate_fixture_fault_input(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"mode"}, where)
    if value["mode"] not in FAULT_MODES:
        raise ConfigError(
            f"{where}.mode должен быть одним из: {', '.join(FAULT_MODES)}"
        )
    return cast(JsonObject, value)


def validate_fixture_fault_output(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"armed"}, where)
    if value["armed"] not in FAULT_MODES:
        raise ConfigError(
            f"{where}.armed должен быть одним из: {', '.join(FAULT_MODES)}"
        )
    return cast(JsonObject, value)


def validate_fixture_release_fault_input(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, set(), where)
    return cast(JsonObject, value)


def validate_fixture_release_fault_output(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"released"}, where)
    if not isinstance(value["released"], bool):
        raise ConfigError(f"{where}.released должен быть булевым")
    return cast(JsonObject, value)


def validate_publication(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(
        value,
        {"publication_id", "key", "work_ref", "accepted_result_ref", "result_target"},
        where,
    )
    _id(value["publication_id"], f"{where}.publication_id")
    validate_admission_key(value["key"], f"{where}.key")
    validate_work_ref(value["work_ref"], f"{where}.work_ref")
    validate_accepted_result_ref(
        value["accepted_result_ref"], f"{where}.accepted_result_ref"
    )
    validate_result_target(value["result_target"], f"{where}.result_target")
    return cast(JsonObject, value)


def validate_publication_receipt(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(
        value,
        {"publication_id", "publication_sha256", "session_ref", "accepted_result_ref"},
        where,
    )
    _id(value["publication_id"], f"{where}.publication_id")
    validate_intent_sha256(value["publication_sha256"], f"{where}.publication_sha256")
    validate_session_ref(value["session_ref"], f"{where}.session_ref")
    validate_accepted_result_ref(
        value["accepted_result_ref"], f"{where}.accepted_result_ref"
    )
    return cast(JsonObject, value)
