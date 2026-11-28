"""Typed optional workspace metadata and launch boundaries."""

from __future__ import annotations

import re
from datetime import date, datetime, timezone
from typing import cast

from serafima_plugin_api import ConfigError
from serafima_plugin_api.context import JsonObject

from .assistant_ar import validate_conversation_origin
from .assistant_sc import _id, validate_conversation_ref
from .work import (
    validate_accepted_result_ref,
    validate_admission_key,
    validate_context_snapshot,
    validate_work_accept_input,
    validate_work_admission,
    validate_work_ref,
)
from .work_control import WORK_PHASES, validate_work_revision


from ._primitives import (  # noqa: F401
    bounded_array as _array,
    bounded_nonblank_text as _text,
    empty_object_input as validate_workspace_empty_input,
    strict_object as _object,
)


def _boolean(value: object, where: str) -> bool:
    if not isinstance(value, bool):
        raise ConfigError(f"{where}: требуется boolean")
    return value


def _nullable_id(value: object, where: str) -> None:
    if value is not None:
        _id(value, where)


def validate_workspace_revision(value: object, where: str) -> str:
    if not isinstance(value, str) or re.fullmatch(r"ws[1-9][0-9]*", value) is None:
        raise ConfigError(f"{where}: требуется revision wsN")
    return value


def validate_workspace_project(value: object, where: str) -> JsonObject:
    item = _object(value, {"project_id", "title", "archived"}, where)
    _id(item["project_id"], f"{where}.project_id")
    _text(item["title"], f"{where}.title")
    _boolean(item["archived"], f"{where}.archived")
    return item


def validate_workspace_conversation(value: object, where: str) -> JsonObject:
    item = _object(
        value, {"conversation_ref", "title", "project_id", "task_id", "archived"}, where
    )
    validate_conversation_ref(item["conversation_ref"], f"{where}.conversation_ref")
    _text(item["title"], f"{where}.title")
    _nullable_id(item["project_id"], f"{where}.project_id")
    _nullable_id(item["task_id"], f"{where}.task_id")
    _boolean(item["archived"], f"{where}.archived")
    return item


def validate_workspace_task(value: object, where: str) -> JsonObject:
    item = _object(
        value,
        {
            "task_id",
            "title",
            "goal",
            "project_id",
            "state",
            "archived",
            "deferred_until",
            "seen_result_ref",
        },
        where,
    )
    _id(item["task_id"], f"{where}.task_id")
    _text(item["title"], f"{where}.title")
    _text(item["goal"], f"{where}.goal", 8000)
    _nullable_id(item["project_id"], f"{where}.project_id")
    if item["state"] not in ("open", "done", "cancelled"):
        raise ConfigError(f"{where}.state: неизвестное состояние")
    _boolean(item["archived"], f"{where}.archived")
    _date(item["deferred_until"], f"{where}.deferred_until")
    if item["seen_result_ref"] is not None:
        validate_accepted_result_ref(
            item["seen_result_ref"], f"{where}.seen_result_ref"
        )
    return item


def _date(value: object, where: str) -> None:
    if value is None:
        return
    if (
        not isinstance(value, str)
        or re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value) is None
    ):
        raise ConfigError(f"{where}: требуется дата YYYY-MM-DD либо null")
    try:
        date.fromisoformat(value)
    except ValueError as exc:
        raise ConfigError(f"{where}: неверная дата") from exc


def _repo_fields(item: JsonObject, where: str) -> None:
    repository = _text(item["repository_id"], f"{where}.repository_id", 64)
    if re.fullmatch(r"[a-z0-9][a-z0-9_-]*", repository) is None:
        raise ConfigError(f"{where}.repository_id: неверный идентификатор")
    sha = item["commit_sha"]
    if not isinstance(sha, str) or re.fullmatch(r"[0-9a-f]{40}", sha) is None:
        raise ConfigError(f"{where}.commit_sha: требуется полный commit SHA")


def validate_workspace_proposal(value: object, where: str) -> JsonObject:
    item = _object(
        value,
        {
            "proposal_id",
            "title",
            "goal",
            "project_id",
            "repository_id",
            "commit_sha",
            "state",
            "task_id",
            "launch_key",
        },
        where,
    )
    _id(item["proposal_id"], f"{where}.proposal_id")
    _text(item["title"], f"{where}.title")
    _text(item["goal"], f"{where}.goal", 8000)
    _nullable_id(item["project_id"], f"{where}.project_id")
    _repo_fields(item, where)
    if item["state"] not in ("proposed", "dismissed", "started"):
        raise ConfigError(f"{where}.state: неизвестное состояние")
    if item["state"] == "started":
        _id(item["task_id"], f"{where}.task_id")
        validate_admission_key(item["launch_key"], f"{where}.launch_key")
    elif item["task_id"] is not None or item["launch_key"] is not None:
        raise ConfigError(f"{where}: запуск допустим только для started")
    return item


def _workspace_error(value: object, where: str) -> JsonObject:
    error = _object(value, {"code", "message"}, where)
    _text(error["code"], f"{where}.code", 128)
    _text(error["message"], f"{where}.message", 1000)
    return error


def validate_workspace_work_view(value: object, where: str) -> JsonObject:
    view = _object(
        value,
        {
            "work_ref",
            "admission",
            "phase",
            "resource_revision",
            "cancel_requested",
            "reason",
            "accepted_result_ref",
            "uncertain",
        },
        where,
    )
    ref = validate_work_ref(view["work_ref"], f"{where}.work_ref")
    admission = validate_work_admission(view["admission"], f"{where}.admission")
    if admission["work_ref"] != ref:
        raise ConfigError(f"{where}: admission другого Work")
    if view["phase"] not in WORK_PHASES:
        raise ConfigError(f"{where}.phase: неизвестное состояние")
    validate_work_revision(view["resource_revision"], f"{where}.resource_revision")
    _boolean(view["cancel_requested"], f"{where}.cancel_requested")
    _boolean(view["uncertain"], f"{where}.uncertain")
    if view["reason"] is not None:
        _workspace_error(view["reason"], f"{where}.reason")
    if view["accepted_result_ref"] is not None:
        accepted = validate_accepted_result_ref(
            view["accepted_result_ref"], f"{where}.accepted_result_ref"
        )
        if accepted["work_ref"] != ref:
            raise ConfigError(f"{where}: результат другого Work")
    elif view["phase"] == "accepted":
        raise ConfigError(f"{where}: accepted требует exact result ref")
    return view


def validate_workspace_run(value: object, where: str) -> JsonObject:
    item = _object(
        value,
        {
            "key",
            "context_snapshot",
            "observed_at",
            "work_ref",
            "status",
            "view",
            "error",
        },
        where,
    )
    validate_admission_key(item["key"], f"{where}.key")
    validate_context_snapshot(item["context_snapshot"], f"{where}.context_snapshot")
    stamp = item["observed_at"]
    try:
        if (
            not isinstance(stamp, str)
            or not stamp.endswith("Z")
            or datetime.fromisoformat(stamp).utcoffset() != timezone.utc.utcoffset(None)
        ):
            raise ValueError("UTC timestamp required")
    except ValueError as exc:
        raise ConfigError(f"{where}.observed_at: требуется дата UTC ISO") from exc
    if item["status"] == "known":
        view = validate_workspace_work_view(item["view"], f"{where}.view")
        if (
            item["work_ref"] != view["work_ref"]
            or cast(JsonObject, view["admission"])["key"] != item["key"]
            or item["error"] is not None
        ):
            raise ConfigError(f"{where}: refs/key/view не совпадают")
    elif item["status"] == "pending":
        if any(item[field] is not None for field in ("work_ref", "view", "error")):
            raise ConfigError(f"{where}: pending не имеет результата")
    elif item["status"] == "unavailable":
        if item["view"] is not None:
            raise ConfigError(f"{where}: unavailable не имеет view")
        _workspace_error(item["error"], f"{where}.error")
        if item["work_ref"] is not None:
            validate_work_ref(item["work_ref"], f"{where}.work_ref")
    else:
        raise ConfigError(f"{where}.status: неизвестное состояние")
    return item


def validate_workspace_summary(value: object, where: str) -> JsonObject:
    item = _object(value, {"task", "latest_run"}, where)
    validate_workspace_task(item["task"], f"{where}.task")
    if item["latest_run"] is not None:
        validate_workspace_run(item["latest_run"], f"{where}.latest_run")
    return item


def validate_workspace_directory_output(value: object, where: str) -> JsonObject:
    output = _object(
        value,
        {
            "provider_instance_id",
            "resource_revision",
            "default_conversation_id",
            "conversations",
        },
        where,
    )
    provider = _text(
        output["provider_instance_id"], f"{where}.provider_instance_id", 64
    )
    validate_workspace_revision(
        output["resource_revision"], f"{where}.resource_revision"
    )
    _id(output["default_conversation_id"], f"{where}.default_conversation_id")
    ids: set[str] = set()
    for index, value in enumerate(
        _array(output["conversations"], f"{where}.conversations", 512)
    ):
        item = _object(
            value,
            {"conversation_ref", "title", "archived"},
            f"{where}.conversations[{index}]",
        )
        ref = validate_conversation_ref(
            item["conversation_ref"], f"{where}.conversations[{index}].conversation_ref"
        )
        if ref["provider_instance_id"] != provider or ref["conversation_id"] in ids:
            raise ConfigError(f"{where}: другой provider или повтор разговора")
        ids.add(cast(str, ref["conversation_id"]))
        _text(item["title"], f"{where}.title")
        _boolean(item["archived"], f"{where}.archived")
    if output["default_conversation_id"] not in ids:
        raise ConfigError(f"{where}: основной разговор отсутствует")
    return output


def validate_workspace_home_output(value: object, where: str) -> JsonObject:
    output = _object(
        value,
        {
            "resource_revision",
            "default_conversation_ref",
            "projects",
            "conversations",
            "tasks",
            "proposals",
        },
        where,
    )
    validate_workspace_revision(
        output["resource_revision"], f"{where}.resource_revision"
    )
    validate_conversation_ref(
        output["default_conversation_ref"], f"{where}.default_conversation_ref"
    )
    for field, validator, maximum in (
        ("projects", validate_workspace_project, 256),
        ("conversations", validate_workspace_conversation, 8),
        ("tasks", validate_workspace_summary, 12),
        ("proposals", validate_workspace_proposal, 32),
    ):
        for index, item in enumerate(
            _array(output[field], f"{where}.{field}", maximum)
        ):
            validator(item, f"{where}.{field}[{index}]")
    return output


def validate_workspace_history_input(value: object, where: str) -> JsonObject:
    payload = _object(
        value, {"query", "project_id", "include_archived", "cursor", "limit"}, where
    )
    if not isinstance(payload["query"], str) or len(payload["query"]) > 200:
        raise ConfigError(f"{where}.query: требуется строка до 200 символов")
    _nullable_id(payload["project_id"], f"{where}.project_id")
    _boolean(payload["include_archived"], f"{where}.include_archived")
    if payload["cursor"] is not None:
        _text(payload["cursor"], f"{where}.cursor", 4096)
    limit = payload["limit"]
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 50:
        raise ConfigError(f"{where}.limit: требуется целое 1..50")
    return payload


def validate_workspace_history_output(value: object, where: str) -> JsonObject:
    output = _object(value, {"resource_revision", "items", "next_cursor"}, where)
    validate_workspace_revision(
        output["resource_revision"], f"{where}.resource_revision"
    )
    for index, item in enumerate(_array(output["items"], f"{where}.items", 50)):
        validate_workspace_summary(item, f"{where}.items[{index}]")
    if output["next_cursor"] is not None:
        _text(output["next_cursor"], f"{where}.next_cursor", 4096)
    return output


def validate_workspace_discussions_output(value: object, where: str) -> JsonObject:
    output = _object(value, {"resource_revision", "items", "next_cursor"}, where)
    validate_workspace_revision(
        output["resource_revision"], f"{where}.resource_revision"
    )
    for index, item in enumerate(_array(output["items"], f"{where}.items", 50)):
        validate_workspace_conversation(item, f"{where}.items[{index}]")
    if output["next_cursor"] is not None:
        _text(output["next_cursor"], f"{where}.next_cursor", 4096)
    return output


def validate_workspace_task_input(value: object, where: str) -> JsonObject:
    payload = _object(value, {"task_id"}, where)
    _id(payload["task_id"], f"{where}.task_id")
    return payload


def validate_workspace_task_output(value: object, where: str) -> JsonObject:
    output = _object(
        value, {"resource_revision", "task", "conversations", "runs"}, where
    )
    validate_workspace_revision(
        output["resource_revision"], f"{where}.resource_revision"
    )
    validate_workspace_task(output["task"], f"{where}.task")
    for index, item in enumerate(
        _array(output["conversations"], f"{where}.conversations", 512)
    ):
        validate_workspace_conversation(item, f"{where}.conversations[{index}]")
    for index, item in enumerate(_array(output["runs"], f"{where}.runs", 32)):
        validate_workspace_run(item, f"{where}.runs[{index}]")
    return output


def validate_workspace_result_input(value: object, where: str) -> JsonObject:
    payload = _object(value, {"task_id", "accepted_result_ref"}, where)
    _id(payload["task_id"], f"{where}.task_id")
    validate_accepted_result_ref(
        payload["accepted_result_ref"], f"{where}.accepted_result_ref"
    )
    return payload


_ACTIONS = {
    "project_create": {"title"},
    "project_update": {"project_id", "title", "archived"},
    "conversation_create": {"title", "project_id", "task_id"},
    "conversation_update": {"conversation_id", "title", "archived"},
    "task_update": {"task_id", "title", "state", "archived", "deferred_until"},
    "task_seen": {"task_id", "accepted_result_ref"},
    "proposal_save": {
        "proposal_id",
        "title",
        "goal",
        "project_id",
        "repository_id",
        "commit_sha",
    },
    "proposal_dismiss": {"proposal_id"},
    "proposal_start": {"proposal_id"},
    "report_start": {"goal", "project_id", "task_id", "repository_id", "commit_sha"},
    "task_cancel": {"task_id"},
}


def validate_workspace_action(value: object, where: str) -> JsonObject:
    if (
        not isinstance(value, dict)
        or not isinstance(value.get("kind"), str)
        or value["kind"] not in _ACTIONS
    ):
        raise ConfigError(f"{where}.kind: неизвестное действие")
    kind = value["kind"]
    item = _object(value, {"kind", *_ACTIONS[kind]}, where)
    for field in ("project_id", "task_id", "proposal_id"):
        if field in item:
            _nullable_id(item[field], f"{where}.{field}")
            if item[field] is None and not (
                field == "project_id"
                and kind in ("conversation_create", "proposal_save", "report_start")
                or field == "task_id"
                and kind in ("conversation_create", "report_start")
                or field == "proposal_id"
                and kind == "proposal_save"
            ):
                raise ConfigError(f"{where}.{field}: требуется идентификатор")
    if "conversation_id" in item:
        _id(item["conversation_id"], f"{where}.conversation_id")
    if "title" in item:
        _text(item["title"], f"{where}.title")
    if "goal" in item:
        _text(item["goal"], f"{where}.goal", 8000)
    if "archived" in item:
        _boolean(item["archived"], f"{where}.archived")
    if "state" in item and item["state"] not in ("open", "done", "cancelled"):
        raise ConfigError(f"{where}.state: неизвестное состояние")
    if "deferred_until" in item:
        _date(item["deferred_until"], f"{where}.deferred_until")
    if "accepted_result_ref" in item:
        validate_accepted_result_ref(
            item["accepted_result_ref"], f"{where}.accepted_result_ref"
        )
    if "repository_id" in item:
        _repo_fields(item, where)
    return item


def validate_workspace_apply_input(value: object, where: str) -> JsonObject:
    payload = _object(
        value, {"request_id", "expected_resource_revision", "action"}, where
    )
    _text(payload["request_id"], f"{where}.request_id", 128)
    validate_workspace_revision(
        payload["expected_resource_revision"], f"{where}.expected_resource_revision"
    )
    validate_workspace_action(payload["action"], f"{where}.action")
    return payload


def validate_workspace_requests_input(value: object, where: str) -> JsonObject:
    payload = _object(value, {"request_id"}, where)
    _text(payload["request_id"], f"{where}.request_id", 128)
    return payload


def validate_workspace_receipt(value: object, where: str) -> JsonObject:
    receipt = _object(
        value,
        {
            "request_id",
            "command_id",
            "input",
            "before_revision",
            "resource_revision",
            "changed",
            "result",
        },
        where,
    )
    _text(receipt["request_id"], f"{where}.request_id", 128)
    if receipt["command_id"] != "apply":
        raise ConfigError(f"{where}.command_id: требуется apply")
    body = _object(receipt["input"], {"action"}, f"{where}.input")
    validate_workspace_action(body["action"], f"{where}.input.action")
    before = validate_workspace_revision(
        receipt["before_revision"], f"{where}.before_revision"
    )
    after = validate_workspace_revision(
        receipt["resource_revision"], f"{where}.resource_revision"
    )
    if _boolean(receipt["changed"], f"{where}.changed") != (before != after):
        raise ConfigError(f"{where}.changed: revisions не совпадают")
    result = receipt["result"]
    if isinstance(result, dict) and result.get("status") == "rejected":
        rejected = _object(result, {"status", "error"}, f"{where}.result")
        error = _object(rejected["error"], {"code", "message"}, f"{where}.result.error")
        _text(error["code"], f"{where}.result.error.code")
        _text(error["message"], f"{where}.result.error.message", 8000)
        if changed := receipt["changed"]:
            raise ConfigError(f"{where}: rejected должен быть no-op, changed={changed}")
    else:
        action = cast(JsonObject, body["action"])
        kind = action["kind"]
        if kind == "conversation_create":
            fields = _object(result, {"conversation_ref"}, f"{where}.result")
            validate_conversation_ref(
                fields["conversation_ref"], f"{where}.result.conversation_ref"
            )
        elif kind in ("report_start", "proposal_start"):
            validate_workspace_launch_output(result, f"{where}.result")
        elif kind in ("project_create", "proposal_save", "task_cancel"):
            field = (
                "project_id"
                if kind == "project_create"
                else "proposal_id" if kind == "proposal_save" else "task_id"
            )
            fields = _object(result, {field}, f"{where}.result")
            _id(fields[field], f"{where}.result.{field}")
        else:
            _object(result, set(), f"{where}.result")
    return receipt


def validate_workspace_requests_output(value: object, where: str) -> JsonObject:
    if isinstance(value, dict) and value.get("status") == "not_recorded":
        return _object(value, {"status"}, where)
    output = _object(value, {"status", "receipt"}, where)
    if output["status"] != "done":
        raise ConfigError(f"{where}.status: неизвестный статус")
    validate_workspace_receipt(output["receipt"], f"{where}.receipt")
    return output


def validate_workspace_launch_input(value: object, where: str) -> JsonObject:
    payload = _object(
        value,
        {"accept_input", "admission", "relation", "origin", "tool_call_id"},
        where,
    )
    validate_work_accept_input(payload["accept_input"], f"{where}.accept_input")
    if payload["admission"] is not None:
        validate_work_admission(payload["admission"], f"{where}.admission")
    if payload["relation"] not in ("continue", "new"):
        raise ConfigError(f"{where}.relation: неизвестная связь")
    validate_conversation_origin(payload["origin"], f"{where}.origin")
    _text(payload["tool_call_id"], f"{where}.tool_call_id", 256)
    return payload


def validate_workspace_launch_output(value: object, where: str) -> JsonObject:
    output = _object(value, {"admission", "task_id"}, where)
    validate_work_admission(output["admission"], f"{where}.admission")
    _id(output["task_id"], f"{where}.task_id")
    return output


def validate_workspace_propose_input(value: object, where: str) -> JsonObject:
    payload = _object(value, {"origin", "tool_call_id", "proposal"}, where)
    validate_conversation_origin(payload["origin"], f"{where}.origin")
    _text(payload["tool_call_id"], f"{where}.tool_call_id", 256)
    proposal = _object(
        payload["proposal"],
        {"title", "goal", "repository_id", "commit_sha"},
        f"{where}.proposal",
    )
    _text(proposal["title"], f"{where}.proposal.title")
    _text(proposal["goal"], f"{where}.proposal.goal", 8000)
    _repo_fields(proposal, f"{where}.proposal")
    return payload


def validate_workspace_propose_output(value: object, where: str) -> JsonObject:
    output = _object(value, {"proposal_id"}, where)
    _id(output["proposal_id"], f"{where}.proposal_id")
    return output
