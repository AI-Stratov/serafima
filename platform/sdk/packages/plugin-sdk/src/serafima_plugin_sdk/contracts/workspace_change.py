"""Tagged Workspace views and commands for report and code-change work."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import cast

from serafima_plugin_api import JsonObject

from . import change as c
from .change_progress import validate_change_progress_view
from . import workspace as w
from .assistant_ar import validate_conversation_origin
from .assistant_sc import _id, validate_conversation_ref
from .change_ingress import (
    _bounded,
    _key,
    _require,
    _sha,
    validate_change_ingress_receipt,
    validate_change_proposal_ref,
    validate_change_route_ref,
    validate_change_source_ref,
)
from .change_outcome import (
    validate_change_outcome_read_output,
    validate_change_outcome_ref,
)
from .work import validate_accepted_result_ref, validate_work_result_read_output


def validate_workspace_typed_result_ref(
    value: object, where: str = "value"
) -> JsonObject:
    row = w._object(value, {"protocol", "ref"}, where)
    if row["protocol"] == "report.v1":
        validate_accepted_result_ref(row["ref"], where + ".ref")
    else:
        _require(row["protocol"] == "change.v2", where, "unknown Work protocol")
        validate_change_outcome_ref(row["ref"], where + ".ref")
    return _bounded(row, where)


def validate_workspace_task_v2(value: object, where: str = "value") -> JsonObject:
    row = w._object(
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
    w.validate_workspace_task({**row, "seen_result_ref": None}, where)
    if row["seen_result_ref"] is not None:
        validate_workspace_typed_result_ref(
            row["seen_result_ref"], where + ".seen_result_ref"
        )
    return _bounded(row, where)


def validate_workspace_run_v2(value: object, where: str = "value") -> JsonObject:
    _require(isinstance(value, dict), where, "run object required")
    row = cast(JsonObject, value)
    if row.get("protocol") == "report.v1":
        w.validate_workspace_run(
            {key: value for key, value in row.items() if key != "protocol"}, where
        )
        return _bounded(row, where)
    w._object(
        row,
        {
            "protocol",
            "key",
            "route_ref",
            "source_ref",
            "execution_input_sha256",
            "observed_at",
            "work_ref",
            "status",
            "delivery_state",
            "view",
            "error",
            "outcome_ref",
            "outcome_complete",
        },
        where,
    )
    _require(row["protocol"] == "change.v2", where, "unknown Work protocol")
    _key(row["key"], where + ".key")
    validate_change_route_ref(row["route_ref"], where + ".route_ref")
    validate_change_source_ref(row["source_ref"], where + ".source_ref")
    _sha(row["execution_input_sha256"], where + ".execution_input_sha256")
    stamp = row["observed_at"]
    try:
        valid_stamp = (
            isinstance(stamp, str)
            and stamp.endswith("Z")
            and datetime.fromisoformat(stamp).utcoffset()
            == timezone.utc.utcoffset(None)
        )
    except ValueError:
        valid_stamp = False
    _require(valid_stamp, where, "UTC observation timestamp required")
    _require(
        type(row["outcome_complete"]) is bool, where, "outcome completeness required"
    )
    delivery = row["delivery_state"]
    _require(
        delivery not in ("prepared", "dispatched", "unknown")
        or row["work_ref"] is None,
        where,
        "unconfirmed delivery cannot grant a WorkRef",
    )
    _require(
        delivery in ("prepared", "dispatched", "unknown", "confirmed", "closed"),
        where,
        "known delivery state required",
    )
    _require(
        (
            row["status"] == "pending"
            and delivery in ("prepared", "dispatched", "unknown")
        )
        or (row["status"] == "closed" and delivery == "closed")
        or (row["status"] == "known" and delivery == "confirmed")
        or (row["status"] == "unavailable" and delivery != "closed"),
        where,
        "status/delivery mismatch",
    )
    if row["status"] == "known":
        view = validate_change_progress_view(row["view"], where + ".view")
        _require(
            view["work_ref"] == row["work_ref"] and row["error"] is None,
            where,
            "view/ref/error mismatch",
        )
        if row["outcome_complete"] and view["phase"] in (
            "accepted",
            "failed",
            "cancelled",
            "blocked",
        ):
            _require(
                row["outcome_ref"] is not None,
                where,
                "settled view requires its known outcome",
            )
    elif row["status"] in ("pending", "closed"):
        _require(
            all(
                row[name] is None
                for name in ("work_ref", "view", "error", "outcome_ref")
            ),
            where,
            "unadmitted route has no Work result",
        )
        _require(
            row["outcome_complete"] == (row["status"] == "closed"),
            where,
            "pending/closed outcome completeness mismatch",
        )
    else:
        _require(
            row["status"] == "unavailable"
            and row["view"] is None
            and row["outcome_complete"] is False,
            where,
            "unavailable run cannot claim current view/outcome",
        )
        w._workspace_error(row["error"], where + ".error")
    if row["work_ref"] is not None:
        c.validate_read_input({"work_ref": row["work_ref"]}, where)
    if row["outcome_ref"] is not None:
        ref = validate_change_outcome_ref(row["outcome_ref"], where + ".outcome_ref")
        _require(ref["work_ref"] == row["work_ref"], where, "foreign outcome Work")
    return _bounded(row, where, 262144)


def validate_workspace_proposal_v2(value: object, where: str = "value") -> JsonObject:
    _require(isinstance(value, dict), where, "proposal object required")
    row = cast(JsonObject, value)
    if row.get("protocol") == "report.v1":
        w.validate_workspace_proposal(
            {key: value for key, value in row.items() if key != "protocol"}, where
        )
        return _bounded(row, where)
    w._object(
        row,
        {
            "protocol",
            "proposal_ref",
            "title",
            "goal",
            "project_id",
            "source_ref",
            "task",
            "relation",
            "state",
            "task_id",
            "launch_key",
            "conversation_ref",
        },
        where,
    )
    _require(row["protocol"] == "change.v2", where, "unknown proposal protocol")
    validate_change_proposal_ref(row["proposal_ref"], where + ".proposal_ref")
    w._text(row["title"], where + ".title", 200)
    w._text(row["goal"], where + ".goal", 8000)
    w._nullable_id(row["project_id"], where + ".project_id")
    validate_change_source_ref(row["source_ref"], where + ".source_ref")
    c.validate_task(row["task"], where + ".task")
    _require(
        row["relation"] in ("new", "continue")
        and row["state"] in ("proposed", "dismissed", "started"),
        where,
        "invalid proposal state/relation",
    )
    validate_conversation_ref(row["conversation_ref"], where + ".conversation_ref")
    if row["state"] == "started":
        _id(row["task_id"], where + ".task_id")
        _key(row["launch_key"], where + ".launch_key")
    else:
        _require(
            row["task_id"] is None and row["launch_key"] is None,
            where,
            "unstarted proposal has no launch",
        )
    return _bounded(row, where)


def validate_workspace_summary_v2(value: object, where: str = "value") -> JsonObject:
    row = w._object(value, {"task", "latest_run"}, where)
    validate_workspace_task_v2(row["task"], where + ".task")
    if row["latest_run"] is not None:
        validate_workspace_run_v2(row["latest_run"], where + ".latest_run")
    return _bounded(row, where, 1048576)


def _page_input(value: object, where: str, *, task: bool) -> JsonObject:
    fields = {"cursor", "limit", "task_id"} if task else {"cursor", "limit"}
    row = w._object(value, fields, where)
    if task:
        _id(row["task_id"], where + ".task_id")
    if row["cursor"] is not None:
        w._text(row["cursor"], where + ".cursor", 4096)
    _require(
        type(row["limit"]) is int and 1 <= row["limit"] <= (32 if task else 12),
        where,
        "bounded page limit required",
    )
    return _bounded(row, where)


def validate_workspace_home_input_v2(value: object, where: str = "value") -> JsonObject:
    return _page_input(value, where, task=False)


def validate_workspace_task_input_v2(value: object, where: str = "value") -> JsonObject:
    return _page_input(value, where, task=True)


def _next_cursor(row: JsonObject, count: int, where: str) -> None:
    if row["next_cursor"] is not None:
        w._text(row["next_cursor"], where + ".next_cursor", 4096)
        _require(count > 0, where, "empty page cannot continue")


def validate_workspace_home_v2(value: object, where: str = "value") -> JsonObject:
    row = w._object(
        value,
        {
            "resource_revision",
            "default_conversation_ref",
            "projects",
            "conversations",
            "tasks",
            "proposals",
            "next_cursor",
        },
        where,
    )
    w.validate_workspace_revision(
        row["resource_revision"], where + ".resource_revision"
    )
    validate_conversation_ref(
        row["default_conversation_ref"], where + ".default_conversation_ref"
    )
    for field, validator, maximum in (
        ("projects", w.validate_workspace_project, 256),
        ("conversations", w.validate_workspace_conversation, 8),
        ("tasks", validate_workspace_summary_v2, 12),
        ("proposals", validate_workspace_proposal_v2, 12),
    ):
        for index, item in enumerate(
            w._array(row[field], where + "." + field, maximum)
        ):
            validator(item, f"{where}.{field}[{index}]")
    count = len(cast(list, row["tasks"])) + len(cast(list, row["proposals"]))
    _require(count <= 12, where, "home page item limit")
    _next_cursor(row, count, where)
    return _bounded(row, where, 1048576)


def validate_workspace_task_output_v2(
    value: object, where: str = "value"
) -> JsonObject:
    row = w._object(
        value,
        {"resource_revision", "task", "conversations", "runs", "next_cursor"},
        where,
    )
    w.validate_workspace_revision(
        row["resource_revision"], where + ".resource_revision"
    )
    validate_workspace_task_v2(row["task"], where + ".task")
    for index, item in enumerate(
        w._array(row["conversations"], where + ".conversations", 512)
    ):
        w.validate_workspace_conversation(item, f"{where}.conversations[{index}]")
    for index, item in enumerate(w._array(row["runs"], where + ".runs", 32)):
        validate_workspace_run_v2(item, f"{where}.runs[{index}]")
    _next_cursor(row, len(cast(list, row["runs"])), where)
    return _bounded(row, where, 1048576)


def validate_workspace_history_output_v2(
    value: object, where: str = "value"
) -> JsonObject:
    row = w._object(value, {"resource_revision", "items", "next_cursor"}, where)
    w.validate_workspace_revision(
        row["resource_revision"], where + ".resource_revision"
    )
    for index, item in enumerate(w._array(row["items"], where + ".items", 50)):
        validate_workspace_summary_v2(item, f"{where}.items[{index}]")
    if row["next_cursor"] is not None:
        w._text(row["next_cursor"], where + ".next_cursor", 4096)
    return _bounded(row, where, 1048576)


def validate_workspace_result_input_v2(
    value: object, where: str = "value"
) -> JsonObject:
    row = w._object(value, {"task_id", "result_ref"}, where)
    _id(row["task_id"], where + ".task_id")
    validate_workspace_typed_result_ref(row["result_ref"], where + ".result_ref")
    return _bounded(row, where)


def validate_workspace_result_output_v2(
    value: object, where: str = "value"
) -> JsonObject:
    row = w._object(value, {"result_ref", "value"}, where)
    ref = validate_workspace_typed_result_ref(row["result_ref"], where + ".result_ref")
    if ref["protocol"] == "report.v1":
        result = validate_work_result_read_output(row["value"], where + ".value")
        _require(
            result["accepted_result_ref"] == ref["ref"],
            where,
            "report result ref mismatch",
        )
    else:
        result = validate_change_outcome_read_output(row["value"], where + ".value")
        _require(
            result["outcome_ref"] == ref["ref"], where, "change outcome ref mismatch"
        )
    return _bounded(row, where, 2097152)


def validate_workspace_change_launch_input(
    value: object, where: str = "value"
) -> JsonObject:
    row = w._object(
        value,
        {"source_ref", "goal", "task", "relation", "origin", "tool_call_id"},
        where,
    )
    validate_change_source_ref(row["source_ref"], where + ".source_ref")
    w._text(row["goal"], where + ".goal", 8000)
    c.validate_task(row["task"], where + ".task")
    _require(
        row["relation"] in ("new", "continue"), where, "new/continue relation required"
    )
    validate_conversation_origin(row["origin"], where + ".origin")
    w._text(row["tool_call_id"], where + ".tool_call_id", 256)
    return _bounded(row, where)


def validate_workspace_change_launch_output(
    value: object, where: str = "value"
) -> JsonObject:
    if isinstance(value, dict) and value.get("status") == "pending":
        row = w._object(value, {"status", "task_id", "key", "route_ref"}, where)
        _id(row["task_id"], where + ".task_id")
        _key(row["key"], where + ".key")
        validate_change_route_ref(row["route_ref"], where + ".route_ref")
    else:
        row = w._object(value, {"task_id", "receipt"}, where)
        _id(row["task_id"], where + ".task_id")
        validate_change_ingress_receipt(row["receipt"], where + ".receipt")
    return _bounded(row, where)


def validate_workspace_change_propose_output(
    value: object, where: str = "value"
) -> JsonObject:
    row = w._object(value, {"proposal_ref"}, where)
    validate_change_proposal_ref(row["proposal_ref"], where + ".proposal_ref")
    return _bounded(row, where)


def validate_workspace_action_v2(value: object, where: str = "value") -> JsonObject:
    if (
        not isinstance(value, dict)
        or not isinstance(value.get("kind"), str)
        or not value["kind"].startswith("change_")
    ):
        return w.validate_workspace_action(value, where)
    kind = value["kind"]
    if kind in ("change_proposal_start", "change_proposal_dismiss"):
        row = w._object(value, {"kind", "proposal_ref"}, where)
        validate_change_proposal_ref(row["proposal_ref"], where + ".proposal_ref")
    elif kind == "change_task_cancel":
        row = w._object(value, {"kind", "task_id", "key"}, where)
        _id(row["task_id"], where + ".task_id")
        _key(row["key"], where + ".key")
    else:
        _require(kind == "change_task_seen", where, "unknown code-change action")
        row = w._object(value, {"kind", "task_id", "outcome_ref"}, where)
        _id(row["task_id"], where + ".task_id")
        validate_change_outcome_ref(row["outcome_ref"], where + ".outcome_ref")
    return _bounded(row, where)


def validate_workspace_apply_input_v2(
    value: object, where: str = "value"
) -> JsonObject:
    row = w._object(
        value, {"request_id", "expected_resource_revision", "action"}, where
    )
    w._text(row["request_id"], where + ".request_id", 128)
    w.validate_workspace_revision(
        row["expected_resource_revision"], where + ".expected_resource_revision"
    )
    validate_workspace_action_v2(row["action"], where + ".action")
    return _bounded(row, where)


def validate_workspace_receipt_v2(value: object, where: str = "value") -> JsonObject:
    row = w._object(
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
    _require(row["command_id"] == "apply_v2", where, "apply_v2 command required")
    body = w._object(row["input"], {"action"}, where + ".input")
    action = validate_workspace_action_v2(body["action"], where + ".input.action")
    w._text(row["request_id"], where + ".request_id", 128)
    before = w.validate_workspace_revision(
        row["before_revision"], where + ".before_revision"
    )
    after = w.validate_workspace_revision(
        row["resource_revision"], where + ".resource_revision"
    )
    _require(
        type(row["changed"]) is bool
        and (int(after[2:]) > int(before[2:]) if row["changed"] else before == after),
        where,
        "revision/changed mismatch",
    )
    result = row["result"]
    if isinstance(result, dict) and result.get("status") == "rejected":
        rejected = w._object(result, {"status", "error"}, where + ".result")
        w._workspace_error(rejected["error"], where + ".result.error")
        _require(row["changed"] is False, where, "rejected command must be no-op")
    elif action["kind"] == "change_proposal_start":
        validate_workspace_change_launch_output(result, where + ".result")
    elif action["kind"] == "change_task_cancel":
        fields = {"task_id", "status"}
        if isinstance(result, dict) and result.get("status") == "already_finished":
            fields |= {"work_ref", "work_revision"}
        cancelled = w._object(result, fields, where + ".result")
        if cancelled["status"] == "already_finished":
            c.validate_control_input(
                {
                    "work_ref": cancelled["work_ref"],
                    "expected_revision": cancelled["work_revision"],
                    "request_id": "validate",
                },
                where + ".result",
            )
        _require(
            cancelled["task_id"] == action["task_id"]
            and cancelled["status"]
            in ("requested", "cancelled", "unknown", "already_finished"),
            where,
            "cancel result mismatch",
        )
    elif action["kind"] in ("change_proposal_dismiss", "change_task_seen"):
        w._object(result, set(), where + ".result")
    else:
        w.validate_workspace_receipt({**row, "command_id": "apply"}, where)
    return _bounded(row, where)


def validate_workspace_requests_output_v2(
    value: object, where: str = "value"
) -> JsonObject:
    if isinstance(value, dict) and value.get("status") == "not_recorded":
        return w._object(value, {"status"}, where)
    row = w._object(value, {"status", "receipt"}, where)
    _require(row["status"] == "done", where, "unknown request status")
    validate_workspace_receipt_v2(row["receipt"], where + ".receipt")
    return _bounded(row, where)
