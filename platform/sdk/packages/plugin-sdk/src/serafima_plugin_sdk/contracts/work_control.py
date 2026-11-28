from __future__ import annotations

import hashlib
import re
from collections.abc import Callable
from typing import TypedDict, cast

from serafima_plugin_api import ConfigError
from serafima_plugin_api.context import JsonObject, canonical_json

from .assistant_ar import validate_event_receipt
from .assistant_sc import _id
from .delivery import validate_intent_sha256
from .execution import (
    _boolean,
    _choice,
    _integer,
    _json,
    _object,
    _text,
    execution_sha256,
    job_sha256,
    spec_sha256,
    validate_execution_release_output,
    validate_execution_report,
    validate_execution_snapshot,
    validate_job_ref,
    validate_job_spec,
)
from .verification import (
    _nonempty,
    plan_sha256,
    validate_candidate_pair,
    validate_candidate_ref,
    validate_repo_report_plan,
    validate_verification,
)
from .work import (
    validate_accepted_result_ref,
    validate_assistant_return,
    validate_publication_receipt,
    validate_work_accept_input,
    validate_work_admission,
    validate_work_ref,
)

WORK_PHASES = (
    "queued",
    "active",
    "checking",
    "blocked",
    "accepted",
    "failed",
    "cancelled",
)
WORK_RESUME_PHASES = ("queued", "active", "checking")
WORK_EXECUTION_STATES = ("pending", "admitted", "running", "terminal", "unknown")
WORK_REVIEW_STATUSES = ("running", "completed", "interrupted")
WORK_CLEANUP_STATUSES = ("none", "pending", "done", "unknown")


class AttemptView(TypedDict):
    attempt_id: str
    attempt_no: int
    spec: JsonObject
    spec_sha256: str
    previous_candidate_ref: JsonObject | None
    execution_state: str
    job_ref: JsonObject | None
    snapshot: JsonObject | None
    candidate_ref: JsonObject | None


class ReviewView(TypedDict):
    review_id: str
    candidate_ref: JsonObject
    status: str
    verification: JsonObject | None


class CleanupView(TypedDict):
    attempt_id: str
    status: str
    job_ref: JsonObject | None
    report_sha256: str | None
    receipt: JsonObject | None
    error: JsonObject | None


class WorkView(TypedDict):
    work_ref: JsonObject
    admission: JsonObject
    phase: str
    resource_revision: str
    cancel_requested: bool
    reason: JsonObject | None
    resume_phase: str | None
    plan: JsonObject | None
    plan_sha256: str | None
    attempts: list[AttemptView]
    reviews: list[ReviewView]
    accepted_result_ref: JsonObject | None
    workspace_return: JsonObject
    cleanup: list[CleanupView]


class ActionReceipt(TypedDict):
    action_id: str
    before_revision: str
    resource_revision: str
    changed: bool
    result: WorkView


def validate_work_revision(value: object, where: str) -> str:
    if not isinstance(value, str) or re.fullmatch(r"w[1-9][0-9]*", value) is None:
        raise ConfigError(f"{where} должен быть revision wN, N>=1")
    return value


def validate_work_error(value: object, where: str) -> JsonObject:
    error = _object(value, {"code", "message", "details"}, where)
    _nonempty(error["code"], f"{where}.code")
    _nonempty(error["message"], f"{where}.message")
    if error["details"] is not None:
        if not isinstance(error["details"], dict):
            raise ConfigError(f"{where}.details должен быть объектом либо null")
        _json(error["details"], f"{where}.details")
    return error


def validate_work_lane(
    value: object, where: str, receipt_validator: Callable[[object, str], JsonObject]
) -> JsonObject:
    lane = _object(value, {"status", "receipt", "error"}, where)
    status = _choice(
        lane["status"], ("none", "pending", "blocked", "accepted"), f"{where}.status"
    )
    if lane["error"] is not None:
        validate_work_error(lane["error"], f"{where}.error")
    if status == "accepted":
        receipt_validator(lane["receipt"], f"{where}.receipt")
        if lane["error"] is not None:
            raise ConfigError(f"{where}: accepted требует error=null")
    elif lane["receipt"] is not None:
        raise ConfigError(f"{where}: receipt допустим только при accepted")
    if status == "none" and lane["error"] is not None:
        raise ConfigError(f"{where}: none требует error=null")
    if status == "blocked" and lane["error"] is None:
        raise ConfigError(f"{where}: blocked требует error")
    return lane


def validate_attempt_view(value: object, where: str) -> JsonObject:
    attempt = _object(
        value,
        {
            "attempt_id",
            "attempt_no",
            "spec",
            "spec_sha256",
            "previous_candidate_ref",
            "execution_state",
            "job_ref",
            "snapshot",
            "candidate_ref",
        },
        where,
    )
    _id(attempt["attempt_id"], f"{where}.attempt_id")
    _integer(attempt["attempt_no"], f"{where}.attempt_no", 1, 2)
    spec = validate_job_spec(attempt["spec"], f"{where}.spec")
    if attempt["attempt_id"] != spec["attempt_id"] or attempt[
        "spec_sha256"
    ] != spec_sha256(spec):
        raise ConfigError(f"{where}: spec/hash/attempt_id не совпадают")
    _choice(
        attempt["execution_state"], WORK_EXECUTION_STATES, f"{where}.execution_state"
    )
    if attempt["previous_candidate_ref"] is not None:
        validate_candidate_ref(
            attempt["previous_candidate_ref"], f"{where}.previous_candidate_ref"
        )
    if attempt["candidate_ref"] is not None:
        ref = validate_candidate_ref(attempt["candidate_ref"], f"{where}.candidate_ref")
        if ref["attempt_id"] != attempt["attempt_id"]:
            raise ConfigError(f"{where}.candidate_ref другого attempt")
    if attempt["job_ref"] is not None:
        job = validate_job_ref(attempt["job_ref"], f"{where}.job_ref")
        key = cast(JsonObject, job["key"])
        if key["job_id"] != attempt["attempt_id"] or job["job_sha256"] != job_sha256(
            key, spec
        ):
            raise ConfigError(f"{where}.job_ref не соответствует spec")
    if attempt["snapshot"] is not None:
        snapshot = validate_execution_snapshot(attempt["snapshot"], f"{where}.snapshot")
        if snapshot["job_ref"] != attempt["job_ref"]:
            raise ConfigError(f"{where}.snapshot другого job")
    return attempt


def validate_review_view(value: object, where: str) -> JsonObject:
    review = _object(
        value, {"review_id", "candidate_ref", "status", "verification"}, where
    )
    _id(review["review_id"], f"{where}.review_id")
    validate_candidate_ref(review["candidate_ref"], f"{where}.candidate_ref")
    status = _choice(review["status"], WORK_REVIEW_STATUSES, f"{where}.status")
    if review["verification"] is not None:
        verification = validate_verification(
            review["verification"], f"{where}.verification"
        )
        if verification["candidate_ref"] != review["candidate_ref"]:
            raise ConfigError(f"{where}.verification другого candidate")
    elif status == "completed":
        raise ConfigError(f"{where}: completed требует Verification")
    return review


def validate_cleanup_view(value: object, where: str) -> JsonObject:
    cleanup = _object(
        value,
        {"attempt_id", "status", "job_ref", "report_sha256", "receipt", "error"},
        where,
    )
    _id(cleanup["attempt_id"], f"{where}.attempt_id")
    _choice(cleanup["status"], WORK_CLEANUP_STATUSES, f"{where}.status")
    if cleanup["job_ref"] is not None:
        job = validate_job_ref(cleanup["job_ref"], f"{where}.job_ref")
        if cast(JsonObject, job["key"])["job_id"] != cleanup["attempt_id"]:
            raise ConfigError(f"{where}.job_ref другого attempt")
    if cleanup["report_sha256"] is not None:
        validate_intent_sha256(cleanup["report_sha256"], f"{where}.report_sha256")
    if cleanup["receipt"] is not None:
        receipt = validate_execution_release_output(
            cleanup["receipt"], f"{where}.receipt"
        )
        if receipt["job_ref"] != cleanup["job_ref"]:
            raise ConfigError(f"{where}.receipt другого job")
    if cleanup["error"] is not None:
        validate_work_error(cleanup["error"], f"{where}.error")
    return cleanup


def validate_work_view(value: object, where: str) -> JsonObject:
    view = _object(
        value,
        {
            "work_ref",
            "admission",
            "phase",
            "resource_revision",
            "cancel_requested",
            "reason",
            "resume_phase",
            "plan",
            "plan_sha256",
            "attempts",
            "reviews",
            "accepted_result_ref",
            "workspace_return",
            "cleanup",
        },
        where,
    )
    ref = validate_work_ref(view["work_ref"], f"{where}.work_ref")
    admission = validate_work_admission(view["admission"], f"{where}.admission")
    if admission["work_ref"] != ref:
        raise ConfigError(f"{where}.admission другого work")
    phase = _choice(view["phase"], WORK_PHASES, f"{where}.phase")
    validate_work_revision(view["resource_revision"], f"{where}.resource_revision")
    _boolean(view["cancel_requested"], f"{where}.cancel_requested")
    if view["reason"] is not None:
        validate_work_error(view["reason"], f"{where}.reason")
    if view["resume_phase"] is not None:
        _choice(view["resume_phase"], WORK_RESUME_PHASES, f"{where}.resume_phase")
    if phase == "blocked" and (view["reason"] is None or view["resume_phase"] is None):
        raise ConfigError(f"{where}: blocked требует reason и resume_phase")
    if view["plan"] is not None:
        plan = validate_repo_report_plan(view["plan"], f"{where}.plan")
        if view["plan_sha256"] != plan_sha256(plan):
            raise ConfigError(f"{where}.plan_sha256 не соответствует Plan")
    elif view["plan_sha256"] is not None:
        raise ConfigError(f"{where}: plan_sha256 без Plan")
    for field, validator in (
        ("attempts", validate_attempt_view),
        ("reviews", validate_review_view),
        ("cleanup", validate_cleanup_view),
    ):
        items = view[field]
        if not isinstance(items, list):
            raise ConfigError(f"{where}.{field} должен быть массивом")
        for index, item in enumerate(items):
            validator(item, f"{where}.{field}[{index}]")
    attempts = cast(list[JsonObject], view["attempts"])
    if (
        len(attempts) > 2
        or [item["attempt_no"] for item in attempts]
        != list(range(1, len(attempts) + 1))
        or len({item["attempt_id"] for item in attempts}) != len(attempts)
    ):
        raise ConfigError(f"{where}.attempts должны идти в порядке attempt_no=1,2")
    for attempt in attempts:
        if cast(JsonObject, attempt["spec"])["plan_sha256"] != view["plan_sha256"]:
            raise ConfigError(f"{where}.attempts содержит другой plan_sha256")
        for field in ("candidate_ref", "previous_candidate_ref"):
            candidate_ref = attempt[field]
            if (
                candidate_ref is not None
                and cast(JsonObject, candidate_ref)["work_ref"] != ref
            ):
                raise ConfigError(f"{where}.attempts содержит ref другого work")
    for review in cast(list[JsonObject], view["reviews"]):
        if cast(JsonObject, review["candidate_ref"])["work_ref"] != ref:
            raise ConfigError(f"{where}.reviews содержит ref другого work")
    if view["accepted_result_ref"] is not None:
        accepted = validate_accepted_result_ref(
            view["accepted_result_ref"], f"{where}.accepted_result_ref"
        )
        if accepted["work_ref"] != ref:
            raise ConfigError(f"{where}.accepted_result_ref другого work")
    elif phase == "accepted":
        raise ConfigError(f"{where}: accepted требует AcceptedResultRef")
    validate_work_lane(
        view["workspace_return"],
        f"{where}.workspace_return",
        validate_publication_receipt,
    )
    return view


def validate_work_read_input(value: object, where: str) -> JsonObject:
    payload = _object(value, {"work_ref"}, where)
    validate_work_ref(payload["work_ref"], f"{where}.work_ref")
    return payload


def validate_work_admission_read_output(value: object, where: str) -> JsonObject:
    output = _object(value, {"admission", "input"}, where)
    admission = validate_work_admission(output["admission"], f"{where}.admission")
    payload = validate_work_accept_input(output["input"], f"{where}.input")
    if (
        admission["key"] != payload["key"]
        or admission["intent_sha256"]
        != hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()
    ):
        raise ConfigError(f"{where}.admission не соответствует immutable input")
    return output


def validate_work_ready_input(value: object, where: str) -> JsonObject:
    payload = _object(value, {"after_id", "limit"}, where)
    if payload["after_id"] is not None:
        _id(payload["after_id"], f"{where}.after_id")
    _integer(payload["limit"], f"{where}.limit", 1, 100)
    return payload


def validate_work_ready_output(value: object, where: str) -> JsonObject:
    output = _object(value, {"items", "next_after_id"}, where)
    if not isinstance(output["items"], list) or len(output["items"]) > 100:
        raise ConfigError(f"{where}.items должен быть массивом до 100 WorkRef")
    previous: str | None = None
    for index, item in enumerate(output["items"]):
        ref = validate_work_ref(item, f"{where}.items[{index}]")
        current = cast(str, ref["work_id"])
        if previous is not None and current <= previous:
            raise ConfigError(f"{where}.items не упорядочены по work_id")
        previous = current
    if output["next_after_id"] is not None:
        _id(output["next_after_id"], f"{where}.next_after_id")
        if output["next_after_id"] != previous:
            raise ConfigError(
                f"{where}.next_after_id не соответствует последнему WorkRef"
            )
    return output


_CHANGE_FIELDS = {
    "prepare": {"plan"},
    "allocate": {"attempt_id", "attempt_no", "spec"},
    "observe": {"attempt_id", "job_ref", "snapshot"},
    "candidate": {"attempt_id", "report"},
    "begin_review": {"attempt_id", "review_id"},
    "finish_review": {"review_id", "verification"},
    "abandon_review": {"review_id", "reason"},
    "finish_cancel": set(),
    "block": {"reason", "resume_phase"},
    "fail": {"reason"},
}


def validate_work_change(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    kind = _choice(value.get("kind"), tuple(_CHANGE_FIELDS), f"{where}.kind")
    change = _object(value, {"kind", *_CHANGE_FIELDS[kind]}, where)
    if "attempt_id" in change:
        _id(change["attempt_id"], f"{where}.attempt_id")
    if "review_id" in change:
        _id(change["review_id"], f"{where}.review_id")
    if kind == "prepare":
        validate_repo_report_plan(change["plan"], f"{where}.plan")
    elif kind == "allocate":
        _integer(change["attempt_no"], f"{where}.attempt_no", 1, 2)
        spec = validate_job_spec(change["spec"], f"{where}.spec")
        if spec["attempt_id"] != change["attempt_id"]:
            raise ConfigError(f"{where}: spec другого attempt")
    elif kind == "observe":
        job = validate_job_ref(change["job_ref"], f"{where}.job_ref")
        snapshot = validate_execution_snapshot(change["snapshot"], f"{where}.snapshot")
        if (
            snapshot["job_ref"] != job
            or cast(JsonObject, job["key"])["job_id"] != change["attempt_id"]
        ):
            raise ConfigError(f"{where}: snapshot/job_ref другого attempt")
    elif kind == "candidate":
        report = validate_execution_report(change["report"], f"{where}.report")
        if report["outcome"] != "done":
            raise ConfigError(f"{where}: candidate требует done Report")
    elif kind == "finish_review":
        validate_verification(change["verification"], f"{where}.verification")
    if "reason" in change:
        validate_work_error(change["reason"], f"{where}.reason")
    if kind == "block":
        _choice(change["resume_phase"], WORK_RESUME_PHASES, f"{where}.resume_phase")
    return change


def validate_work_apply_input(value: object, where: str) -> JsonObject:
    payload = _object(
        value, {"work_ref", "action_id", "expected_revision", "change"}, where
    )
    validate_work_ref(payload["work_ref"], f"{where}.work_ref")
    _text(payload["action_id"], f"{where}.action_id", 128, minimum=1)
    validate_work_revision(payload["expected_revision"], f"{where}.expected_revision")
    validate_work_change(payload["change"], f"{where}.change")
    return payload


def validate_work_control_input(value: object, where: str) -> JsonObject:
    payload = _object(value, {"work_ref", "request_id", "expected_revision"}, where)
    validate_work_ref(payload["work_ref"], f"{where}.work_ref")
    _text(payload["request_id"], f"{where}.request_id", 128, minimum=1)
    validate_work_revision(payload["expected_revision"], f"{where}.expected_revision")
    return payload


def validate_work_action_receipt(value: object, where: str) -> JsonObject:
    receipt = _object(
        value,
        {"action_id", "before_revision", "resource_revision", "changed", "result"},
        where,
    )
    _text(receipt["action_id"], f"{where}.action_id", 128, minimum=1)
    before = validate_work_revision(
        receipt["before_revision"], f"{where}.before_revision"
    )
    after = validate_work_revision(
        receipt["resource_revision"], f"{where}.resource_revision"
    )
    changed = _boolean(receipt["changed"], f"{where}.changed")
    result = validate_work_view(receipt["result"], f"{where}.result")
    if result["resource_revision"] != after or changed != (before != after):
        raise ConfigError(f"{where}: changed/revisions/result не согласованы")
    return receipt


def validate_work_candidate_read_input(value: object, where: str) -> JsonObject:
    payload = _object(value, {"candidate_ref"}, where)
    validate_candidate_ref(payload["candidate_ref"], f"{where}.candidate_ref")
    return payload


def validate_work_candidate_read_output(value: object, where: str) -> JsonObject:
    payload = _object(value, {"candidate_ref", "candidate"}, where)
    validate_candidate_pair(payload["candidate_ref"], payload["candidate"], where)
    return payload


def validate_work_review_read_input(value: object, where: str) -> JsonObject:
    payload = _object(value, {"work_ref", "review_id"}, where)
    validate_work_ref(payload["work_ref"], f"{where}.work_ref")
    _id(payload["review_id"], f"{where}.review_id")
    return payload


def validate_work_assistant_return_output(value: object, where: str) -> JsonObject:
    output = _object(value, {"work_ref", "target", "status", "receipt", "error"}, where)
    ref = validate_work_ref(output["work_ref"], f"{where}.work_ref")
    if output["target"] is not None:
        validate_assistant_return(output["target"], f"{where}.target")
    elif output["status"] != "none":
        raise ConfigError(f"{where}: target=null требует status=none")
    validate_work_lane(
        {key: output[key] for key in ("status", "receipt", "error")},
        where,
        validate_event_receipt,
    )
    if output["receipt"] is not None:
        receipt = cast(JsonObject, output["receipt"])
        target = cast(JsonObject, output["target"])
        if (
            cast(JsonObject, receipt["accepted_result_ref"])["work_ref"] != ref
            or receipt["conversation_ref"] != target["conversation_ref"]
        ):
            raise ConfigError(f"{where}: receipt другого work/target")
    return output


def validate_work_flush_cleanup_output(value: object, where: str) -> JsonObject:
    output = _object(value, {"items"}, where)
    if not isinstance(output["items"], list):
        raise ConfigError(f"{where}.items должен быть массивом")
    for index, item in enumerate(output["items"]):
        validate_cleanup_view(item, f"{where}.items[{index}]")
    return output


def validate_work_flush_assistant_output(value: object, where: str) -> JsonObject:
    return validate_work_lane(value, where, validate_event_receipt)


def validate_work_flush_workspace_output(value: object, where: str) -> JsonObject:
    return validate_work_lane(value, where, validate_publication_receipt)


def validate_orchestration_advance_output(value: object, where: str) -> JsonObject:
    output = _object(value, {"work_ref", "resource_revision", "phase"}, where)
    validate_work_ref(output["work_ref"], f"{where}.work_ref")
    validate_work_revision(output["resource_revision"], f"{where}.resource_revision")
    _choice(output["phase"], WORK_PHASES, f"{where}.phase")
    return output


def orchestration_action_id(
    work_ref: JsonObject, step: str, subject_id: str, expected_revision: str
) -> str:
    validate_work_ref(work_ref, "work_ref")
    _nonempty(step, "step")
    _nonempty(subject_id, "subject_id")
    validate_work_revision(expected_revision, "expected_revision")
    return execution_sha256(
        {
            "work_ref": work_ref,
            "step": step,
            "subject_id": subject_id,
            "expected_revision": expected_revision,
        }
    )
