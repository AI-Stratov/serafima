from __future__ import annotations

from typing import TYPE_CHECKING, cast

from serafima_plugin_api import ConfigError, ServiceError
from serafima_plugin_api.context import CallContext, JsonObject, canonical_json
from serafima_plugin_sdk import (
    AssistantOutcomesClient,
    validate_text_entry,
    validate_text_entry_v2,
)
from serafima_plugin_sdk.contracts.text import TEXT_ERROR_CODES
from serafima_plugin_sdk.clients.assistant_change import AssistantChangeClient

if TYPE_CHECKING:
    from serafima_plugin_sdk.clients.assistant_ar import ARAssistantClient

MAX_ENTRY_CHARS = 64000

_SCOPED_NOT_FOUND = frozenset(
    {"not_found", "conversation_not_found", "turn_mismatch", "target_mismatch"}
)
_SC_PASSTHROUGH = frozenset(
    {"bad_request", "input_id_conflict", "not_ready", "unavailable", "timeout"}
)


def map_service_error(exc: ServiceError) -> ServiceError:
    if exc.code in _SC_PASSTHROUGH:
        return ServiceError(exc.code, exc.message, {})
    if exc.code == "runtime_stopping":
        return ServiceError("stopping", "gateway останавливается", {})
    if exc.code in _SCOPED_NOT_FOUND:
        return ServiceError("not_found", "разговор или ход не найдены", {})
    return ServiceError("failed", "assistant недоступен", {})


async def get_entry(
    turns: ARAssistantClient | AssistantOutcomesClient | AssistantChangeClient,
    conversation_id: str,
    turn_id: str,
    context: CallContext | None,
) -> JsonObject:
    payload = {"conversation_id": conversation_id, "turn_id": turn_id}
    if isinstance(turns, AssistantChangeClient):
        return _project_entry(await turns.get_v4(payload, context), outcomes=True)
    if isinstance(turns, AssistantOutcomesClient):
        return _project_entry(await turns.get_v3(payload, context), outcomes=True)
    return _project_entry(await turns.get_v2(payload, context))


def history_entries(
    page: JsonObject, *, before_seq: int | None, limit: int, outcomes: bool = False
) -> tuple[list[JsonObject], int | None]:
    turns = cast("list[JsonObject]", page["entries"])
    if len(turns) > limit:
        raise ServiceError("failed", "страница history assistant длиннее лимита", {})
    entries: list[JsonObject] = []
    seen: set[str] = set()
    previous_seq = 0
    for turn in turns:
        accepted_seq = cast(int, turn["accepted_seq"])
        turn_id = cast(str, turn["turn_id"])
        if (
            turn["conversation_id"] != page["conversation_id"]
            or accepted_seq <= previous_seq
            or (before_seq is not None and accepted_seq >= before_seq)
            or turn_id in seen
        ):
            raise ServiceError(
                "failed", "страница history assistant не согласована", {}
            )
        previous_seq = accepted_seq
        seen.add(turn_id)
        entries.append(_project_entry(turn, outcomes=outcomes))
    next_before_seq = cast("int | None", page["next_before_entry_seq"])
    if next_before_seq is not None and (
        not entries or next_before_seq != entries[0]["accepted_seq"]
    ):
        raise ServiceError("failed", "курсор history assistant не согласован", {})
    return entries, next_before_seq


def _project_entry(turn: JsonObject, *, outcomes: bool = False) -> JsonObject:
    source = cast(JsonObject, turn["trigger"])
    if source["source_kind"] == "user_input":
        trigger: JsonObject = {
            "kind": "user_input",
            "input_id": source["input_id"],
            "text": source["text"],
        }
    elif outcomes:
        ref_name = {
            "work_result": "accepted_result_ref",
            "work_failure": "failure_ref",
            "change_outcome": "outcome_ref",
        }.get(str(source["source_kind"]))
        if ref_name is None:
            raise ServiceError("failed", "Неизвестный источник события ассистента", {})
        trigger = {
            "kind": "programmatic",
            "event_id": source["event_id"],
            "source_ref": canonical_json(source[ref_name]),
            "event_kind": source["source_kind"],
            "payload": {"goal": source["goal"]},
        }
    else:
        trigger = {
            "kind": "work_result",
            "event_id": source["event_id"],
            "accepted_result_ref": canonical_json(source["accepted_result_ref"]),
            "goal": source["goal"],
        }
    entry: JsonObject = {
        "conversation_id": turn["conversation_id"],
        "turn_id": turn["turn_id"],
        "accepted_seq": turn["accepted_seq"],
        "execution_seq": turn["execution_seq"],
        "state": turn["state"],
        "cancel_requested": turn["cancel_requested"],
        "trigger": trigger,
        "reply": None,
        "error": None,
    }
    _apply_reply_and_error(entry, turn)
    try:
        return (validate_text_entry_v2 if outcomes else validate_text_entry)(
            entry, "entry"
        )
    except (ConfigError, ValueError) as exc:
        raise ServiceError("failed", "entry assistant не прошёл валидацию", {}) from exc


def _apply_reply_and_error(entry: JsonObject, turn: JsonObject) -> None:
    error = cast("JsonObject | None", turn["error"])
    if error is not None:
        code = error.get("code")
        entry["error"] = {
            "code": (
                code if isinstance(code, str) and code in TEXT_ERROR_CODES else "failed"
            ),
            "message": "ход завершился с ошибкой",
        }
        return
    reply_id = turn["reply_id"]
    if reply_id is None:
        return
    text = turn["text"]
    if not isinstance(text, str):
        raise ServiceError("failed", "ответ assistant не содержит текст", {})
    if len(text) > MAX_ENTRY_CHARS:
        entry["error"] = {
            "code": "entry_too_large",
            "message": "сохранённый ответ длиннее предела представления",
        }
        return
    entry["reply"] = {
        "reply_id": reply_id,
        "text": text,
        "handoff": turn["handoff"],
    }
