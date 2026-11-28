"""Bounded factual progress projection without frozen execution bodies."""

from __future__ import annotations

from copy import deepcopy
from typing import cast

from serafima_plugin_api import JsonObject

from . import change as c
from . import change_execution as e
from .change_ingress import _bounded, _name, _require
from .workspace import _array, _object

PROGRESS_MAX_BYTES = 131072
STAGE_STEPS = (
    "baseline",
    "edit",
    "candidate_checks",
    "repair",
    "probe_bad",
    "probe_good",
)
EXECUTION_STATES = (
    "admitted",
    "running",
    "stopping",
    "reported",
    "unknown",
    "cancelled_before_start",
)


def validate_change_progress_view(value: object, where: str = "value") -> JsonObject:
    row = _object(
        value,
        {
            "work_ref",
            "revision",
            "phase",
            "step",
            "reason",
            "resume_step",
            "cancel_requested",
            "rounds",
            "stages",
            "claims",
            "cleanup",
            "result_ref",
        },
        where,
    )
    frame = {
        name: row[name]
        for name in (
            "work_ref",
            "revision",
            "phase",
            "step",
            "reason",
            "resume_step",
            "cancel_requested",
            "claims",
            "result_ref",
        )
    }
    frame.update(
        plan=None,
        plan_sha256=None,
        rounds=[],
        stages=[],
        cleanup=[],
        review=None,
        closure=None,
        closure_manifest=None,
    )
    c.validate_work_view(frame, where)
    work = row["work_ref"]
    if row["result_ref"] is not None:
        result_ref = cast(JsonObject, row["result_ref"])
        _require(result_ref["work_ref"] == work, where, "foreign accepted result")
    rounds = _array(row["rounds"], where + ".rounds", 2)
    names = set()
    for index, item in enumerate(rounds):
        round_ = _object(
            item, {"round_id", "round_no", "candidate_ref"}, f"{where}.rounds[{index}]"
        )
        name = _name(round_["round_id"], where + ".round_id")
        _require(
            name not in names
            and type(round_["round_no"]) is int
            and round_["round_no"] == index + 1,
            where,
            "round identity/order mismatch",
        )
        names.add(name)
        if round_["candidate_ref"] is not None:
            c.validate_candidate_read_input(
                {"candidate_ref": round_["candidate_ref"]}, where
            )
            ref = cast(JsonObject, round_["candidate_ref"])
            _require(
                ref["work_ref"] == work and ref["round_id"] == name,
                where,
                "foreign candidate reference",
            )
    seen = set()
    for index, item in enumerate(_array(row["stages"], where + ".stages", 68)):
        stage = _object(
            item, {"stage_ref", "step", "round_id", "state"}, f"{where}.stages[{index}]"
        )
        ref = e.validate_stage_ref(stage["stage_ref"], where + ".stage_ref")
        ident = str(ref["stage_id"])
        _require(
            ref["work_ref"] == work
            and ident not in seen
            and stage["step"] in STAGE_STEPS
            and (stage["state"] is None or stage["state"] in EXECUTION_STATES),
            where,
            "stage reference/state mismatch",
        )
        _require(
            stage["round_id"] is None or stage["round_id"] in names,
            where,
            "unknown stage round",
        )
        seen.add(ident)
    stage_names = seen
    seen = set()
    for index, item in enumerate(_array(row["cleanup"], where + ".cleanup", 68)):
        entry = _object(item, {"stage_ref", "status"}, f"{where}.cleanup[{index}]")
        ref = e.validate_stage_ref(entry["stage_ref"], where + ".stage_ref")
        ident = str(ref["stage_id"])
        _require(
            ref["work_ref"] == work
            and ident not in seen
            and ident in stage_names
            and entry["status"] in ("pending", "known", "unknown"),
            where,
            "cleanup reference/status mismatch",
        )
        seen.add(ident)
    return _bounded(row, where, PROGRESS_MAX_BYTES)


def change_progress_view(view: JsonObject) -> JsonObject:
    c.validate_work_view(view)
    work = view["work_ref"]
    result = {
        name: view[name]
        for name in (
            "work_ref",
            "revision",
            "phase",
            "step",
            "reason",
            "resume_step",
            "cancel_requested",
            "claims",
            "result_ref",
        )
    }
    result["rounds"] = [
        {name: item[name] for name in ("round_id", "round_no", "candidate_ref")}
        for item in cast(list[JsonObject], view["rounds"])
    ]
    result["stages"] = [
        {
            "stage_ref": {"work_ref": work, "stage_id": item["stage_id"]},
            "step": item["step"],
            "round_id": item["round_id"],
            "state": (
                None
                if item["snapshot"] is None
                else cast(JsonObject, item["snapshot"])["state"]
            ),
        }
        for item in cast(list[JsonObject], view["stages"])
    ]
    result["cleanup"] = [
        {
            "stage_ref": {"work_ref": work, "stage_id": item["stage_id"]},
            "status": item["status"],
        }
        for item in cast(list[JsonObject], view["cleanup"])
    ]
    return deepcopy(validate_change_progress_view(result))
