"""Immutable code-change outcomes and distinct Assistant return events."""

from __future__ import annotations

from copy import deepcopy
from typing import cast

from serafima_plugin_api import JsonObject

from . import change as c
from . import change_execution as e
from ._change_validation import _format
from .assistant import _positive_int
from .assistant_ar import validate_history_v2_input
from .assistant_outcomes import validate_entry_trigger_v3
from .assistant_sc import (
    SC_TURN_VIEW_KEYS,
    _id,
    _turn_view_fields,
    validate_conversation_ref,
)
from .change_ingress import (
    _bounded,
    _name,
    _require,
    _sha,
    _work_ref,
    parse_change_owned_json,
    validate_change_route_ref,
)
from .delivery import validate_target
from .workspace import _array, _object, _text

OUTCOME_MAX_BYTES = 1048576
OUTCOME_KINDS = ("accepted", "failed", "cancelled", "blocked_unknown")


SUMMARY_MAX_BYTES = 131072
MAX_STAGE_REFS = 68
MAX_CLAIM_REFS = 2


def validate_change_terminal_summary(value: object, where: str = "value") -> JsonObject:
    row = _object(
        value,
        {
            "work_ref",
            "revision",
            "phase",
            "reason",
            "cancel_requested",
            "unfinished_stages",
            "unfinished_claims",
            "unresolved_cleanup",
        },
        where,
    )
    work = _work_ref(row["work_ref"], where + ".work_ref")
    revision = _text(row["revision"], where + ".revision", 21)
    _format(revision, "work-revision", where + ".revision")
    _require(
        row["phase"] in ("blocked", "failed", "cancelled")
        and type(row["cancel_requested"]) is bool,
        where,
        "terminal or blocked phase required",
    )
    if row["reason"] is not None:
        _text(row["reason"], where + ".reason", 4000)
    _require(
        row["phase"] != "blocked" or row["reason"] is not None,
        where,
        "blocked summary needs its exact reason",
    )
    for field in ("unfinished_stages", "unresolved_cleanup"):
        entries = _array(row[field], where + "." + field, MAX_STAGE_REFS)
        seen = set()
        for index, entry in enumerate(entries):
            if field == "unresolved_cleanup":
                item = _object(
                    entry, {"stage_ref", "status"}, f"{where}.{field}[{index}]"
                )
                _require(
                    item["status"] in ("pending", "unknown"),
                    where,
                    "unresolved cleanup status required",
                )
                ref = e.validate_stage_ref(item["stage_ref"])
            else:
                ref = e.validate_stage_ref(entry)
            _require(
                ref["work_ref"] == work and ref["stage_id"] not in seen,
                where,
                "foreign or duplicate stage reference",
            )
            seen.add(str(ref["stage_id"]))
    claims = _array(
        row["unfinished_claims"], where + ".unfinished_claims", MAX_CLAIM_REFS
    )
    seen = set()
    for index, entry in enumerate(claims):
        item = _object(
            entry,
            {"claim_id", "kind", "state", "subject_sha256", "packet_sha256"},
            f"{where}.unfinished_claims[{index}]",
        )
        claim_id = _name(item["claim_id"], where + ".claim_id")
        _require(
            claim_id not in seen
            and item["kind"] in ("review", "closure")
            and item["state"] in ("active", "interrupted"),
            where,
            "foreign or duplicate unfinished claim",
        )
        seen.add(claim_id)
        _sha(item["subject_sha256"], where + ".subject_sha256")
        if item["packet_sha256"] is not None:
            _sha(item["packet_sha256"], where + ".packet_sha256")
    return _bounded(row, where, SUMMARY_MAX_BYTES)


def change_terminal_summary(view: JsonObject) -> JsonObject:
    c.validate_work_view(view)
    work = view["work_ref"]

    def stage_ref(stage_id):
        return {"work_ref": work, "stage_id": stage_id}

    value = {
        "work_ref": work,
        "revision": view["revision"],
        "phase": view["phase"],
        "reason": view["reason"],
        "cancel_requested": view["cancel_requested"],
        "unfinished_stages": [
            stage_ref(item["stage_id"])
            for item in cast(list[JsonObject], view["stages"])
            if item["snapshot"] is None
            or cast(JsonObject, item["snapshot"])["state"]
            not in ("reported", "cancelled_before_start")
        ],
        "unfinished_claims": [
            item
            for item in cast(list[JsonObject], view["claims"])
            if item["state"] != "finished"
        ],
        "unresolved_cleanup": [
            {"stage_ref": stage_ref(item["stage_id"]), "status": item["status"]}
            for item in cast(list[JsonObject], view["cleanup"])
            if item["status"] != "known"
        ],
    }
    return deepcopy(validate_change_terminal_summary(value))


def validate_change_outcome_ref(value: object, where: str = "value") -> JsonObject:
    row = _object(value, {"work_ref", "outcome_id", "sha256"}, where)
    _work_ref(row["work_ref"], where + ".work_ref")
    _name(row["outcome_id"], where + ".outcome_id")
    _sha(row["sha256"], where + ".sha256")
    return _bounded(row, where)


def validate_change_outcome(value: object, where: str = "value") -> JsonObject:
    row = _object(
        value,
        {
            "format",
            "work_ref",
            "outcome_id",
            "route_ref",
            "ingress_sha256",
            "execution_input_sha256",
            "work_revision",
            "kind",
            "payload",
        },
        where,
    )
    _require(row["format"] == "change-outcome/1", where, "unsupported outcome format")
    ref = _work_ref(row["work_ref"], where + ".work_ref")
    _name(row["outcome_id"], where + ".outcome_id")
    validate_change_route_ref(row["route_ref"], where + ".route_ref")
    for name in ("ingress_sha256", "execution_input_sha256"):
        _sha(row[name], where + "." + name)
    revision = _text(row["work_revision"], where + ".work_revision", 21)
    _format(revision, "work-revision", where + ".work_revision")
    _require(row["kind"] in OUTCOME_KINDS, where, "unknown outcome kind")
    if row["kind"] == "accepted":
        result = c.validate_result_read_output(row["payload"], where + ".payload")
        _require(
            cast(JsonObject, result["accepted_result_ref"])["work_ref"] == ref,
            where,
            "result belongs to another Work",
        )
    else:
        payload = _object(row["payload"], {"summary", "view_audit"}, where + ".payload")
        summary = validate_change_terminal_summary(
            payload["summary"], where + ".payload.summary"
        )
        phase = "blocked" if row["kind"] == "blocked_unknown" else row["kind"]
        _require(
            summary["work_ref"] == ref
            and summary["revision"] == revision
            and summary["phase"] == phase,
            where,
            "immutable summary/ref/revision/kind mismatch",
        )
        audit = _object(
            payload["view_audit"],
            {"status", "reason", "sha256", "size_bytes"},
            where + ".payload.view_audit",
        )
        _require(
            audit["status"] == "unavailable" and audit["reason"] == "not_captured",
            where,
            "audit bytes are not retained by this cohort",
        )
        _sha(audit["sha256"], where + ".payload.view_audit.sha256")
        _require(
            type(audit["size_bytes"]) is int and 1 <= audit["size_bytes"] <= 2**53 - 1,
            where,
            "finite exact view size required",
        )
    return _bounded(row, where, OUTCOME_MAX_BYTES)


def validate_change_outcome_read_input(
    value: object, where: str = "value"
) -> JsonObject:
    row = _object(value, {"outcome_ref"}, where)
    validate_change_outcome_ref(row["outcome_ref"], where + ".outcome_ref")
    return _bounded(row, where)


def validate_change_outcome_read_output(
    value: object, where: str = "value"
) -> JsonObject:
    row = _object(value, {"outcome_ref", "outcome_json"}, where)
    ref = validate_change_outcome_ref(row["outcome_ref"], where + ".outcome_ref")
    body = parse_change_owned_json(
        row["outcome_json"],
        ref["sha256"],
        validate_change_outcome,
        where + ".outcome_json",
        OUTCOME_MAX_BYTES,
    )
    _require(
        body["outcome_id"] == ref["outcome_id"] and body["work_ref"] == ref["work_ref"],
        where,
        "outcome ref/body mismatch",
    )
    return _bounded(row, where, OUTCOME_MAX_BYTES * 2)


def change_event_id(
    outcome_ref: JsonObject, route_ref: JsonObject, scope_sha256: str
) -> str:
    validate_change_outcome_ref(outcome_ref)
    validate_change_route_ref(route_ref)
    _sha(scope_sha256, "scope_sha256")
    return e.change_sha256(
        {
            "kind": "change_outcome",
            "outcome_ref": outcome_ref,
            "route_ref": route_ref,
            "scope_sha256": scope_sha256,
        }
    )


def validate_assistant_change_event(value: object, where: str = "value") -> JsonObject:
    row = _object(
        value,
        {"event_id", "conversation_ref", "reply_to", "outcome_ref", "route_ref"},
        where,
    )
    _sha(row["event_id"], where + ".event_id")
    validate_conversation_ref(row["conversation_ref"], where + ".conversation_ref")
    validate_target(row["reply_to"], where + ".reply_to")
    validate_change_outcome_ref(row["outcome_ref"], where + ".outcome_ref")
    validate_change_route_ref(row["route_ref"], where + ".route_ref")
    return _bounded(row, where)


def validate_assistant_change_receipt(
    value: object, where: str = "value"
) -> JsonObject:
    row = _object(
        value,
        {
            "event_id",
            "event_sha256",
            "conversation_ref",
            "outcome_ref",
            "route_ref",
            "turn_id",
            "accepted_seq",
        },
        where,
    )
    for name in ("event_id", "event_sha256"):
        _sha(row[name], where + "." + name)
    validate_conversation_ref(row["conversation_ref"], where + ".conversation_ref")
    validate_change_outcome_ref(row["outcome_ref"], where + ".outcome_ref")
    validate_change_route_ref(row["route_ref"], where + ".route_ref")
    _text(row["turn_id"], where + ".turn_id", 128)
    _positive_int(row["accepted_seq"], where + ".accepted_seq")
    return _bounded(row, where)


def validate_assistant_change_trigger(
    value: object, where: str = "value"
) -> JsonObject:
    row = _object(
        value,
        {
            "source_kind",
            "event_id",
            "outcome_ref",
            "route_ref",
            "goal",
            "kind",
            "reply_to",
        },
        where,
    )
    _require(
        row["source_kind"] == "change_outcome" and row["kind"] in OUTCOME_KINDS,
        where,
        "change outcome trigger required",
    )
    _sha(row["event_id"], where + ".event_id")
    validate_change_outcome_ref(row["outcome_ref"], where + ".outcome_ref")
    validate_change_route_ref(row["route_ref"], where + ".route_ref")
    _text(row["goal"], where + ".goal", 8000)
    validate_target(row["reply_to"], where + ".reply_to")
    return _bounded(row, where)


def validate_entry_view_v4(value: object, where: str = "value") -> JsonObject:
    row = _object(value, SC_TURN_VIEW_KEYS - {"input_id"} | {"trigger"}, where)
    _text(row["turn_id"], where + ".turn_id", 128)
    _turn_view_fields(row, where)
    trigger = row["trigger"]
    if isinstance(trigger, dict) and trigger.get("source_kind") == "change_outcome":
        validate_assistant_change_trigger(trigger, where + ".trigger")
    else:
        validate_entry_trigger_v3(trigger, where + ".trigger")
    return _bounded(row, where)


def validate_history_v4_input(value: object, where: str = "value") -> JsonObject:
    return validate_history_v2_input(value, where)


def validate_history_v4_output(value: object, where: str = "value") -> JsonObject:
    row = _object(value, {"conversation_id", "entries", "next_before_entry_seq"}, where)
    _id(row["conversation_id"], where + ".conversation_id")
    _require(
        isinstance(row["entries"], list) and len(row["entries"]) <= 100,
        where,
        "history page limit",
    )
    previous = None
    for index, raw in enumerate(cast(list[JsonObject], row["entries"])):
        entry = validate_entry_view_v4(raw, f"{where}.entries[{index}]")
        _require(
            entry["conversation_id"] == row["conversation_id"],
            where,
            "foreign conversation entry",
        )
        seq = cast(int, entry["accepted_seq"])
        _require(
            previous is None or seq > previous, where, "history sequence must increase"
        )
        previous = seq
    if row["next_before_entry_seq"] is not None:
        _positive_int(row["next_before_entry_seq"], where + ".next_before_entry_seq")
    return _bounded(row, where, OUTCOME_MAX_BYTES)


def validate_assistant_change_get_input(
    value: object, where: str = "value"
) -> JsonObject:
    row = _object(value, {"event_id"}, where)
    _sha(row["event_id"], where + ".event_id")
    return row


def validate_assistant_change_get_output(
    value: object, where: str = "value"
) -> JsonObject:
    row = _object(value, {"receipt", "entry"}, where)
    receipt = validate_assistant_change_receipt(row["receipt"], where + ".receipt")
    entry = validate_entry_view_v4(row["entry"], where + ".entry")
    trigger = validate_assistant_change_trigger(
        entry["trigger"], where + ".entry.trigger"
    )
    _require(
        all(
            receipt[name] == trigger[name]
            for name in ("event_id", "outcome_ref", "route_ref")
        ),
        where,
        "event/entry mismatch",
    )
    _require(
        receipt["turn_id"] == entry["turn_id"]
        and receipt["accepted_seq"] == entry["accepted_seq"]
        and cast(JsonObject, receipt["conversation_ref"])["conversation_id"]
        == entry["conversation_id"],
        where,
        "receipt/entry sequence mismatch",
    )
    return _bounded(row, where)


def validate_change_outcomes_input(value: object, where: str = "value") -> JsonObject:
    row = _object(value, {"work_ref", "after_revision", "limit"}, where)
    _work_ref(row["work_ref"], where + ".work_ref")
    if row["after_revision"] is not None:
        _format(
            _text(row["after_revision"], where + ".after_revision", 21),
            "work-revision",
            where + ".after_revision",
        )
    _require(
        type(row["limit"]) is int and 1 <= cast(int, row["limit"]) <= 32,
        where,
        "limit1..32 required",
    )
    return _bounded(row, where, 65536)


def validate_change_outcomes_output(value: object, where: str = "value") -> JsonObject:
    row = _object(value, {"work_ref", "items", "next_after_revision"}, where)
    ref = _work_ref(row["work_ref"], where + ".work_ref")
    _require(
        isinstance(row["items"], list) and len(row["items"]) <= 32,
        where,
        "outcome page limit",
    )
    previous = 0
    identities: set[str] = set()
    revision: object = None
    for index, raw in enumerate(cast(list[JsonObject], row["items"])):
        item = _object(raw, {"outcome_ref", "work_revision"}, f"{where}.items[{index}]")
        outcome = validate_change_outcome_ref(
            item["outcome_ref"], where + ".outcome_ref"
        )
        _format(
            _text(item["work_revision"], where + ".work_revision", 21),
            "work-revision",
            where + ".work_revision",
        )
        number = int(cast(str, item["work_revision"])[1:])
        identity = cast(str, outcome["outcome_id"])
        _require(
            outcome["work_ref"] == ref
            and number > previous
            and identity not in identities,
            where,
            "outcomes must be unique, increasing and from one Work",
        )
        previous = number
        identities.add(identity)
        revision = item["work_revision"]
    _require(
        row["next_after_revision"] is None
        or row["next_after_revision"] == revision
        and revision is not None,
        where,
        "continuation must be the last returned revision",
    )
    return _bounded(row, where, 65536)


def correlate_change_outcome_ingress(
    record: JsonObject, wrapper: JsonObject, where: str = "value"
) -> JsonObject:
    from .change_ingress import validate_change_ingress_read_output

    validate_change_ingress_read_output(record, where + ".ingress_record")
    validate_change_outcome_read_output(wrapper, where + ".outcome_read")
    ref = cast(JsonObject, wrapper["outcome_ref"])
    body = parse_change_owned_json(
        wrapper["outcome_json"],
        ref["sha256"],
        validate_change_outcome,
        where + ".outcome",
        OUTCOME_MAX_BYTES,
    )
    ingress = cast(JsonObject, record["ingress"])
    receipt = cast(JsonObject, record["receipt"])
    execution = cast(JsonObject, ingress["execution_input"])
    admission = cast(JsonObject, receipt["admission"])
    _require(
        body["work_ref"] == admission["work_ref"]
        and body["route_ref"] == ingress["route_ref"]
        and body["ingress_sha256"] == receipt["ingress_sha256"]
        and body["execution_input_sha256"] == e.change_sha256(execution),
        where,
        "outcome/immutable ingress mismatch",
    )
    if body["kind"] == "accepted":
        result = cast(JsonObject, body["payload"])
        _require(
            result["goal"] == cast(JsonObject, execution["snapshot"])["goal"]
            and cast(JsonObject, result["change_result"])["base_commit"]
            == cast(JsonObject, ingress["source_ref"])["commit_sha"],
            where,
            "accepted goal/source mismatch",
        )
    return body
