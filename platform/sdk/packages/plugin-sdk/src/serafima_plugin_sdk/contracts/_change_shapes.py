from __future__ import annotations

from typing import Any
from serafima_plugin_api import ConfigError
from .execution import (
    _object,
    _text,
    _integer,
    _boolean,
    _choice,
    canonical_execution_bytes,
)
from ._change_validation import _format, _semantic, _unique, require


def _variant(value: Any, where: str, validators: tuple) -> None:
    for validator in validators:
        try:
            validator(value, where)
        except ConfigError:
            continue
        return
    raise ConfigError(f"{where}: no closed CH variant matches")


def _variant_16(value: Any, where: str) -> Any:
    _object(
        value,
        {
            "guarantee_ids",
            "end",
            "priority",
            "id",
            "proof_mode",
            "required_change",
            "start",
            "path",
            "side",
            "problem",
            "check_id",
            "criterion_ids",
        },
        where,
    )
    _text(value["id"], where + ".id", 68, minimum=1, nonblank=True)
    _format(value["id"], "finding-id", where + ".id")
    _choice(value["priority"], ("P0", "P1", "P2", "P3"), where + ".priority")
    _choice(value["side"], ("base", "candidate"), where + ".side")
    _shape_path(value["path"], where + ".path")
    _integer(value["start"], where + ".start", 1, 18446744073709551615)
    _integer(value["end"], where + ".end", 1, 18446744073709551615)
    _text(value["problem"], where + ".problem", 2000, minimum=1, nonblank=True)
    _text(
        value["required_change"],
        where + ".required_change",
        2000,
        minimum=1,
        nonblank=True,
    )
    require(
        isinstance(value["guarantee_ids"], list)
        and 0 <= len(value["guarantee_ids"]) <= 16,
        where + ".guarantee_ids",
        "array length",
    )
    _unique(value["guarantee_ids"], where + ".guarantee_ids")
    for index_17, item_17 in enumerate(value["guarantee_ids"]):
        _shape_id(item_17, where + ".guarantee_ids" + f"[{index_17}]")
    require(
        isinstance(value["criterion_ids"], list)
        and 1 <= len(value["criterion_ids"]) <= 36,
        where + ".criterion_ids",
        "array length",
    )
    _unique(value["criterion_ids"], where + ".criterion_ids")
    for index_18, item_18 in enumerate(value["criterion_ids"]):
        _text(
            item_18,
            where + ".criterion_ids" + f"[{index_18}]",
            128,
            minimum=1,
            nonblank=True,
        )
        _format(item_18, "criterion-id", where + ".criterion_ids" + f"[{index_18}]")
    _choice(
        value["proof_mode"],
        ("paired_probe", "paired_check", "source_review"),
        where + ".proof_mode",
    )
    if value["check_id"] is not None:
        _shape_id(value["check_id"], where + ".check_id")
    return value


def _variant_19(value: Any, where: str) -> Any:
    _object(
        value,
        {
            "guarantee_ids",
            "end",
            "priority",
            "id",
            "proof_mode",
            "required_change",
            "start",
            "path",
            "side",
            "problem",
            "check_id",
            "criterion_ids",
        },
        where,
    )
    _text(value["id"], where + ".id", 68, minimum=1, nonblank=True)
    _format(value["id"], "finding-id", where + ".id")
    _choice(value["priority"], ("P0", "P1", "P2", "P3"), where + ".priority")
    require(value["side"] is None, where + ".side", "null required")
    require(value["path"] is None, where + ".path", "null required")
    require(value["start"] is None, where + ".start", "null required")
    require(value["end"] is None, where + ".end", "null required")
    _text(value["problem"], where + ".problem", 2000, minimum=1, nonblank=True)
    _text(
        value["required_change"],
        where + ".required_change",
        2000,
        minimum=1,
        nonblank=True,
    )
    require(
        isinstance(value["guarantee_ids"], list)
        and 0 <= len(value["guarantee_ids"]) <= 16,
        where + ".guarantee_ids",
        "array length",
    )
    _unique(value["guarantee_ids"], where + ".guarantee_ids")
    for index_20, item_20 in enumerate(value["guarantee_ids"]):
        _shape_id(item_20, where + ".guarantee_ids" + f"[{index_20}]")
    require(
        isinstance(value["criterion_ids"], list)
        and 1 <= len(value["criterion_ids"]) <= 36,
        where + ".criterion_ids",
        "array length",
    )
    _unique(value["criterion_ids"], where + ".criterion_ids")
    for index_21, item_21 in enumerate(value["criterion_ids"]):
        _text(
            item_21,
            where + ".criterion_ids" + f"[{index_21}]",
            128,
            minimum=1,
            nonblank=True,
        )
        _format(item_21, "criterion-id", where + ".criterion_ids" + f"[{index_21}]")
    _choice(
        value["proof_mode"],
        ("paired_probe", "paired_check", "source_review"),
        where + ".proof_mode",
    )
    if value["check_id"] is not None:
        _shape_id(value["check_id"], where + ".check_id")
    return value


def _variant_55(value: Any, where: str) -> Any:
    _object(value, {"kind", "executable", "size_bytes", "sha256", "path"}, where)
    _shape_path(value["path"], where + ".path")
    _choice(value["kind"], ("file", "symlink"), where + ".kind")
    _boolean(value["executable"], where + ".executable")
    _integer(value["size_bytes"], where + ".size_bytes", 0, 18446744073709551615)
    _shape_sha256(value["sha256"], where + ".sha256")
    return value


def _variant_56(value: Any, where: str) -> Any:
    _object(value, {"kind", "object_sha", "path"}, where)
    _shape_path(value["path"], where + ".path")
    require(
        canonical_execution_bytes(value["kind"])
        == canonical_execution_bytes("gitlink"),
        where + ".kind",
        "unexpected constant",
    )
    _shape_git_sha(value["object_sha"], where + ".object_sha")
    return value


def _variant_60(value: Any, where: str) -> Any:
    _object(value, {"plan_sha256", "kind", "input", "stage_id", "recipe"}, where)
    require(
        canonical_execution_bytes(value["recipe"])
        == canonical_execution_bytes("code-change.v1"),
        where + ".recipe",
        "unexpected constant",
    )
    _shape_id(value["stage_id"], where + ".stage_id")
    _shape_sha256(value["plan_sha256"], where + ".plan_sha256")
    require(
        canonical_execution_bytes(value["kind"]) == canonical_execution_bytes("edit"),
        where + ".kind",
        "unexpected constant",
    )
    _object(
        value["input"],
        {
            "feedback",
            "checks_profile_ref",
            "execution_profile_ref",
            "task",
            "goal",
            "context_text",
            "source_input",
        },
        where + ".input",
    )
    _shape_source_input(
        value["input"]["source_input"], where + ".input" + ".source_input"
    )
    _text(
        value["input"]["goal"],
        where + ".input" + ".goal",
        8000,
        minimum=1,
        nonblank=True,
    )
    _text(
        value["input"]["context_text"],
        where + ".input" + ".context_text",
        16000,
        minimum=0,
        nonblank=False,
    )
    _shape_task(value["input"]["task"], where + ".input" + ".task")
    _shape_profile_ref(
        value["input"]["checks_profile_ref"], where + ".input" + ".checks_profile_ref"
    )
    _shape_profile_ref(
        value["input"]["execution_profile_ref"],
        where + ".input" + ".execution_profile_ref",
    )
    if value["input"]["feedback"] is not None:
        _shape_repair_input(value["input"]["feedback"], where + ".input" + ".feedback")
    return value


def _variant_61(value: Any, where: str) -> Any:
    _object(value, {"plan_sha256", "kind", "input", "stage_id", "recipe"}, where)
    require(
        canonical_execution_bytes(value["recipe"])
        == canonical_execution_bytes("code-change.v1"),
        where + ".recipe",
        "unexpected constant",
    )
    _shape_id(value["stage_id"], where + ".stage_id")
    _shape_sha256(value["plan_sha256"], where + ".plan_sha256")
    require(
        canonical_execution_bytes(value["kind"]) == canonical_execution_bytes("checks"),
        where + ".kind",
        "unexpected constant",
    )
    _object(
        value["input"],
        {"checks_profile_ref", "source_input", "execution_profile_ref"},
        where + ".input",
    )
    _shape_source_input(
        value["input"]["source_input"], where + ".input" + ".source_input"
    )
    _shape_profile_ref(
        value["input"]["checks_profile_ref"], where + ".input" + ".checks_profile_ref"
    )
    _shape_profile_ref(
        value["input"]["execution_profile_ref"],
        where + ".input" + ".execution_profile_ref",
    )
    return value


def _variant_62(value: Any, where: str) -> Any:
    _object(value, {"plan_sha256", "kind", "input", "stage_id", "recipe"}, where)
    require(
        canonical_execution_bytes(value["recipe"])
        == canonical_execution_bytes("code-change.v1"),
        where + ".recipe",
        "unexpected constant",
    )
    _shape_id(value["stage_id"], where + ".stage_id")
    _shape_sha256(value["plan_sha256"], where + ".plan_sha256")
    require(
        canonical_execution_bytes(value["kind"]) == canonical_execution_bytes("probe"),
        where + ".kind",
        "unexpected constant",
    )
    _object(
        value["input"],
        {
            "overlay_candidate",
            "checks_profile_ref",
            "execution_profile_ref",
            "probe_spec",
            "source_input",
        },
        where + ".input",
    )
    _shape_source_input(
        value["input"]["source_input"], where + ".input" + ".source_input"
    )
    _shape_profile_ref(
        value["input"]["checks_profile_ref"], where + ".input" + ".checks_profile_ref"
    )
    _shape_profile_ref(
        value["input"]["execution_profile_ref"],
        where + ".input" + ".execution_profile_ref",
    )
    _shape_probe_spec(value["input"]["probe_spec"], where + ".input" + ".probe_spec")
    _shape_candidate(
        value["input"]["overlay_candidate"], where + ".input" + ".overlay_candidate"
    )
    return value


def _variant_63(value: Any, where: str) -> Any:
    _object(value, {"status"}, where)
    require(
        canonical_execution_bytes(value["status"])
        == canonical_execution_bytes("not_found"),
        where + ".status",
        "unexpected constant",
    )
    return value


def _variant_64(value: Any, where: str) -> Any:
    _object(value, {"status", "snapshot"}, where)
    require(
        canonical_execution_bytes(value["status"])
        == canonical_execution_bytes("found"),
        where + ".status",
        "unexpected constant",
    )
    _shape_execution_snapshot(value["snapshot"], where + ".snapshot")
    return value


def _variant_65(value: Any, where: str) -> Any:
    _object(value, {"status"}, where)
    require(
        canonical_execution_bytes(value["status"])
        == canonical_execution_bytes("not_found"),
        where + ".status",
        "unexpected constant",
    )
    return value


def _variant_66(value: Any, where: str) -> Any:
    _object(value, {"status", "admission"}, where)
    require(
        canonical_execution_bytes(value["status"])
        == canonical_execution_bytes("found"),
        where + ".status",
        "unexpected constant",
    )
    _shape_admission(value["admission"], where + ".admission")
    return value


def _variant_73(value: Any, where: str) -> Any:
    _object(value, {"kind", "plan"}, where)
    require(
        canonical_execution_bytes(value["kind"])
        == canonical_execution_bytes("prepare"),
        where + ".kind",
        "unexpected constant",
    )
    _shape_plan(value["plan"], where + ".plan")
    return value


def _variant_74(value: Any, where: str) -> Any:
    _object(value, {"step", "kind", "stage_id", "round_id", "spec", "round_no"}, where)
    require(
        canonical_execution_bytes(value["kind"])
        == canonical_execution_bytes("stage.allocate"),
        where + ".kind",
        "unexpected constant",
    )
    _shape_id(value["stage_id"], where + ".stage_id")
    _choice(
        value["step"],
        ("baseline", "edit", "candidate_checks", "repair", "probe_bad", "probe_good"),
        where + ".step",
    )
    if value["round_id"] is not None:
        _shape_id(value["round_id"], where + ".round_id")
    if value["round_no"] is not None:
        _integer(value["round_no"], where + ".round_no", 1, 2)
    _shape_job_spec(value["spec"], where + ".spec")
    return value


def _variant_75(value: Any, where: str) -> Any:
    _object(value, {"snapshot", "kind", "job_ref", "stage_id"}, where)
    require(
        canonical_execution_bytes(value["kind"])
        == canonical_execution_bytes("stage.observe"),
        where + ".kind",
        "unexpected constant",
    )
    _shape_id(value["stage_id"], where + ".stage_id")
    _shape_job_ref(value["job_ref"], where + ".job_ref")
    _shape_execution_snapshot(value["snapshot"], where + ".snapshot")
    return value


def _variant_76(value: Any, where: str) -> Any:
    _object(
        value, {"kind", "descriptor", "author_closure", "round_id", "summary"}, where
    )
    require(
        canonical_execution_bytes(value["kind"])
        == canonical_execution_bytes("candidate.capture"),
        where + ".kind",
        "unexpected constant",
    )
    _shape_id(value["round_id"], where + ".round_id")
    _shape_candidate(value["descriptor"], where + ".descriptor")
    _text(value["summary"], where + ".summary", 8000, minimum=0, nonblank=False)
    if value["author_closure"] is not None:
        _shape_author_closure(value["author_closure"], where + ".author_closure")
    return value


def _variant_77(value: Any, where: str) -> Any:
    _object(value, {"claim_id", "kind", "verify_kind", "subject_sha256"}, where)
    require(
        canonical_execution_bytes(value["kind"])
        == canonical_execution_bytes("verify.begin"),
        where + ".kind",
        "unexpected constant",
    )
    _shape_id(value["claim_id"], where + ".claim_id")
    _choice(value["verify_kind"], ("review", "closure"), where + ".verify_kind")
    _shape_sha256(value["subject_sha256"], where + ".subject_sha256")
    return value


def _variant_78(value: Any, where: str) -> Any:
    _object(value, {"claim_id", "kind", "packet"}, where)
    require(
        canonical_execution_bytes(value["kind"])
        == canonical_execution_bytes("verify.packet"),
        where + ".kind",
        "unexpected constant",
    )
    _shape_id(value["claim_id"], where + ".claim_id")
    _shape_packet(value["packet"], where + ".packet")
    return value


def _variant_80(value: Any, where: str) -> Any:
    _object(value, {"packet", "review"}, where)
    _shape_packet(value["packet"], where + ".packet")
    _shape_review(value["review"], where + ".review")
    return value


def _variant_81(value: Any, where: str) -> Any:
    _object(value, {"closure", "packet"}, where)
    _shape_packet(value["packet"], where + ".packet")
    _shape_closure(value["closure"], where + ".closure")
    return value


def _variant_79(value: Any, where: str) -> Any:
    _object(value, {"claim_id", "kind", "output"}, where)
    require(
        canonical_execution_bytes(value["kind"])
        == canonical_execution_bytes("verify.finish"),
        where + ".kind",
        "unexpected constant",
    )
    _shape_id(value["claim_id"], where + ".claim_id")
    _variant(
        value["output"],
        where + ".output",
        (
            _variant_80,
            _variant_81,
        ),
    )
    return value


def _variant_82(value: Any, where: str) -> Any:
    _object(value, {"reason", "claim_id", "kind"}, where)
    require(
        canonical_execution_bytes(value["kind"])
        == canonical_execution_bytes("verify.abandon"),
        where + ".kind",
        "unexpected constant",
    )
    _shape_id(value["claim_id"], where + ".claim_id")
    _text(value["reason"], where + ".reason", 4000, minimum=1, nonblank=True)
    return value


def _variant_83(value: Any, where: str) -> Any:
    _object(value, {"manifest", "kind"}, where)
    require(
        canonical_execution_bytes(value["kind"])
        == canonical_execution_bytes("closure.bind"),
        where + ".kind",
        "unexpected constant",
    )
    _shape_closure_manifest(value["manifest"], where + ".manifest")
    return value


def _variant_84(value: Any, where: str) -> Any:
    _object(
        value,
        {"kind", "check_report_ref", "closure_ref", "candidate_ref", "review_ref"},
        where,
    )
    require(
        canonical_execution_bytes(value["kind"]) == canonical_execution_bytes("accept"),
        where + ".kind",
        "unexpected constant",
    )
    _shape_candidate_ref(value["candidate_ref"], where + ".candidate_ref")
    _shape_evidence_ref(value["check_report_ref"], where + ".check_report_ref")
    _shape_review_ref(value["review_ref"], where + ".review_ref")
    if value["closure_ref"] is not None:
        _shape_closure_ref(value["closure_ref"], where + ".closure_ref")
    return value


def _variant_85(value: Any, where: str) -> Any:
    _object(value, {"reason", "kind", "resume_step"}, where)
    require(
        canonical_execution_bytes(value["kind"]) == canonical_execution_bytes("block"),
        where + ".kind",
        "unexpected constant",
    )
    _text(value["reason"], where + ".reason", 4000, minimum=1, nonblank=True)
    _choice(
        value["resume_step"],
        (
            "baseline",
            "edit",
            "checks",
            "review",
            "repair",
            "proofs",
            "closure",
            "accept",
        ),
        where + ".resume_step",
    )
    return value


def _variant_86(value: Any, where: str) -> Any:
    _object(value, {"reason", "kind"}, where)
    require(
        canonical_execution_bytes(value["kind"]) == canonical_execution_bytes("fail"),
        where + ".kind",
        "unexpected constant",
    )
    _text(value["reason"], where + ".reason", 4000, minimum=1, nonblank=True)
    return value


def _variant_87(value: Any, where: str) -> Any:
    _object(value, {"kind"}, where)
    require(
        canonical_execution_bytes(value["kind"])
        == canonical_execution_bytes("finish_cancel"),
        where + ".kind",
        "unexpected constant",
    )
    return value


def _shape_id(value: Any, where: str) -> Any:
    _text(value, where, 64, minimum=1, nonblank=True)
    _format(value, "id", where)
    _semantic("id", value, where)
    return value


def _shape_sha256(value: Any, where: str) -> Any:
    _text(value, where, 64, minimum=64, nonblank=True)
    _format(value, "sha256", where)
    _semantic("sha256", value, where)
    return value


def _shape_git_sha(value: Any, where: str) -> Any:
    _text(value, where, 64, minimum=40, nonblank=True)
    _format(value, "git-sha", where)
    _semantic("git_sha", value, where)
    return value


def _shape_path(value: Any, where: str) -> Any:
    _text(value, where, 4096, minimum=1, nonblank=True)
    _format(value, "path", where)
    _semantic("path", value, where)
    return value


def _shape_source(value: Any, where: str) -> Any:
    _object(value, {"repository_id", "commit_sha"}, where)
    _shape_id(value["repository_id"], where + ".repository_id")
    _shape_git_sha(value["commit_sha"], where + ".commit_sha")
    _semantic("source", value, where)
    return value


def _shape_work_ref(value: Any, where: str) -> Any:
    _object(value, {"work_id", "provider_instance_id"}, where)
    _text(
        value["provider_instance_id"],
        where + ".provider_instance_id",
        128,
        minimum=1,
        nonblank=True,
    )
    _shape_id(value["work_id"], where + ".work_id")
    _semantic("work_ref", value, where)
    return value


def _shape_admission_key(value: Any, where: str) -> Any:
    _object(value, {"launch_id", "issuer_instance_id"}, where)
    _text(
        value["issuer_instance_id"],
        where + ".issuer_instance_id",
        128,
        minimum=1,
        nonblank=True,
    )
    _shape_sha256(value["launch_id"], where + ".launch_id")
    _semantic("admission_key", value, where)
    return value


def _shape_admission(value: Any, where: str) -> Any:
    _object(value, {"work_ref", "intent_sha256", "key"}, where)
    _shape_admission_key(value["key"], where + ".key")
    _shape_work_ref(value["work_ref"], where + ".work_ref")
    _shape_sha256(value["intent_sha256"], where + ".intent_sha256")
    _semantic("admission", value, where)
    return value


def _shape_candidate_ref(value: Any, where: str) -> Any:
    _object(value, {"round_id", "work_ref", "sha256"}, where)
    _shape_work_ref(value["work_ref"], where + ".work_ref")
    _shape_id(value["round_id"], where + ".round_id")
    _shape_sha256(value["sha256"], where + ".sha256")
    _semantic("candidate_ref", value, where)
    return value


def _shape_review_ref(value: Any, where: str) -> Any:
    _object(value, {"work_ref", "sha256", "review_id"}, where)
    _shape_work_ref(value["work_ref"], where + ".work_ref")
    _shape_id(value["review_id"], where + ".review_id")
    _shape_sha256(value["sha256"], where + ".sha256")
    _semantic("review_ref", value, where)
    return value


def _shape_closure_ref(value: Any, where: str) -> Any:
    _object(value, {"work_ref", "sha256", "closure_id"}, where)
    _shape_work_ref(value["work_ref"], where + ".work_ref")
    _shape_id(value["closure_id"], where + ".closure_id")
    _shape_sha256(value["sha256"], where + ".sha256")
    _semantic("closure_ref", value, where)
    return value


def _shape_evidence_ref(value: Any, where: str) -> Any:
    _object(value, {"work_ref", "report_sha256", "stage_id"}, where)
    _shape_work_ref(value["work_ref"], where + ".work_ref")
    _shape_id(value["stage_id"], where + ".stage_id")
    _shape_sha256(value["report_sha256"], where + ".report_sha256")
    _semantic("evidence_ref", value, where)
    return value


def _shape_result_ref(value: Any, where: str) -> Any:
    _object(value, {"work_ref", "sha256", "result_id"}, where)
    _shape_work_ref(value["work_ref"], where + ".work_ref")
    _shape_id(value["result_id"], where + ".result_id")
    _shape_sha256(value["sha256"], where + ".sha256")
    _semantic("result_ref", value, where)
    return value


def _shape_stage_ref(value: Any, where: str) -> Any:
    _object(value, {"work_ref", "stage_id"}, where)
    _shape_work_ref(value["work_ref"], where + ".work_ref")
    _shape_id(value["stage_id"], where + ".stage_id")
    _semantic("stage_ref", value, where)
    return value


def _shape_profile_ref(value: Any, where: str) -> Any:
    _object(value, {"sha256", "id"}, where)
    _shape_id(value["id"], where + ".id")
    _shape_sha256(value["sha256"], where + ".sha256")
    _semantic("profile_ref", value, where)
    return value


def _shape_path_rule(value: Any, where: str) -> Any:
    _object(value, {"recursive", "path"}, where)
    _shape_path(value["path"], where + ".path")
    _boolean(value["recursive"], where + ".recursive")
    _semantic("path_rule", value, where)
    return value


def _shape_task_criterion(value: Any, where: str) -> Any:
    _object(value, {"id", "description", "check_ids"}, where)
    _shape_id(value["id"], where + ".id")
    _text(value["description"], where + ".description", 2000, minimum=1, nonblank=True)
    require(
        isinstance(value["check_ids"], list) and 0 <= len(value["check_ids"]) <= 32,
        where + ".check_ids",
        "array length",
    )
    _unique(value["check_ids"], where + ".check_ids")
    for index_1, item_1 in enumerate(value["check_ids"]):
        _shape_id(item_1, where + ".check_ids" + f"[{index_1}]")
    _semantic("task_criterion", value, where)
    return value


def _shape_task(value: Any, where: str) -> Any:
    _object(
        value,
        {
            "execution_profile_id",
            "write_paths",
            "criteria",
            "guarantees",
            "review_paths",
            "checks_profile_id",
        },
        where,
    )
    require(
        isinstance(value["write_paths"], list) and 1 <= len(value["write_paths"]) <= 32,
        where + ".write_paths",
        "array length",
    )
    _unique(value["write_paths"], where + ".write_paths")
    for index_2, item_2 in enumerate(value["write_paths"]):
        _shape_path_rule(item_2, where + ".write_paths" + f"[{index_2}]")
    require(
        isinstance(value["review_paths"], list)
        and 0 <= len(value["review_paths"]) <= 16,
        where + ".review_paths",
        "array length",
    )
    _unique(value["review_paths"], where + ".review_paths")
    for index_3, item_3 in enumerate(value["review_paths"]):
        _shape_path_rule(item_3, where + ".review_paths" + f"[{index_3}]")
    require(
        isinstance(value["criteria"], list) and 1 <= len(value["criteria"]) <= 16,
        where + ".criteria",
        "array length",
    )
    for index_4, item_4 in enumerate(value["criteria"]):
        _shape_task_criterion(item_4, where + ".criteria" + f"[{index_4}]")
    require(
        isinstance(value["guarantees"], list) and 1 <= len(value["guarantees"]) <= 16,
        where + ".guarantees",
        "array length",
    )
    for index_5, item_5 in enumerate(value["guarantees"]):
        _shape_task_criterion(item_5, where + ".guarantees" + f"[{index_5}]")
    _shape_id(value["checks_profile_id"], where + ".checks_profile_id")
    _shape_id(value["execution_profile_id"], where + ".execution_profile_id")
    _semantic("task", value, where)
    return value


def _shape_launch_snapshot(value: Any, where: str) -> Any:
    _object(
        value,
        {"launch_id", "goal", "origin", "result_target", "context_snapshot"},
        where,
    )
    _shape_sha256(value["launch_id"], where + ".launch_id")
    require(value["origin"] is None, where + ".origin", "null required")
    _text(value["goal"], where + ".goal", 8000, minimum=1, nonblank=True)
    _object(
        value["context_snapshot"],
        {"context_text", "project_ref", "project_resource_revision", "resource_refs"},
        where + ".context_snapshot",
    )
    require(
        value["context_snapshot"]["project_ref"] is None,
        where + ".context_snapshot" + ".project_ref",
        "null required",
    )
    require(
        value["context_snapshot"]["project_resource_revision"] is None,
        where + ".context_snapshot" + ".project_resource_revision",
        "null required",
    )
    _text(
        value["context_snapshot"]["context_text"],
        where + ".context_snapshot" + ".context_text",
        16000,
        minimum=0,
        nonblank=False,
    )
    require(
        isinstance(value["context_snapshot"]["resource_refs"], list)
        and 1 <= len(value["context_snapshot"]["resource_refs"]) <= 1,
        where + ".context_snapshot" + ".resource_refs",
        "array length",
    )
    for index_6, item_6 in enumerate(value["context_snapshot"]["resource_refs"]):
        _object(
            item_6,
            {"uri", "revision"},
            where + ".context_snapshot" + ".resource_refs" + f"[{index_6}]",
        )
        _text(
            item_6["uri"],
            where + ".context_snapshot" + ".resource_refs" + f"[{index_6}]" + ".uri",
            128,
            minimum=1,
            nonblank=True,
        )
        _format(
            item_6["uri"],
            "repo-uri",
            where + ".context_snapshot" + ".resource_refs" + f"[{index_6}]" + ".uri",
        )
        _shape_git_sha(
            item_6["revision"],
            where
            + ".context_snapshot"
            + ".resource_refs"
            + f"[{index_6}]"
            + ".revision",
        )
    require(value["result_target"] is None, where + ".result_target", "null required")
    _semantic("launch_snapshot", value, where)
    return value


def _shape_accept_input(value: Any, where: str) -> Any:
    _object(value, {"task", "snapshot", "key"}, where)
    _shape_admission_key(value["key"], where + ".key")
    _shape_launch_snapshot(value["snapshot"], where + ".snapshot")
    _shape_task(value["task"], where + ".task")
    _semantic("accept_input", value, where)
    return value


def _shape_step(value: Any, where: str) -> Any:
    _object(value, {"timeout_seconds", "cwd", "id", "argv"}, where)
    _shape_id(value["id"], where + ".id")
    require(
        isinstance(value["argv"], list) and 1 <= len(value["argv"]) <= 32,
        where + ".argv",
        "array length",
    )
    for index_7, item_7 in enumerate(value["argv"]):
        _text(item_7, where + ".argv" + f"[{index_7}]", 8192, minimum=1, nonblank=True)
    _text(value["cwd"], where + ".cwd", 4096, minimum=1, nonblank=True)
    _format(value["cwd"], "cwd", where + ".cwd")
    _integer(value["timeout_seconds"], where + ".timeout_seconds", 1, 900)
    _semantic("step", value, where)
    return value


def _shape_check(value: Any, where: str) -> Any:
    _object(
        value,
        {"cwd", "timeout_seconds", "required", "id", "argv", "case_adapter"},
        where,
    )
    _shape_id(value["id"], where + ".id")
    require(
        isinstance(value["argv"], list) and 1 <= len(value["argv"]) <= 32,
        where + ".argv",
        "array length",
    )
    for index_8, item_8 in enumerate(value["argv"]):
        _text(item_8, where + ".argv" + f"[{index_8}]", 8192, minimum=1, nonblank=True)
    _text(value["cwd"], where + ".cwd", 4096, minimum=1, nonblank=True)
    _format(value["cwd"], "cwd", where + ".cwd")
    _integer(value["timeout_seconds"], where + ".timeout_seconds", 1, 900)
    _boolean(value["required"], where + ".required")
    if value["case_adapter"] is not None:
        _choice(value["case_adapter"], ("unittest.v1",), where + ".case_adapter")
    _semantic("check", value, where)
    return value


def _shape_checks_profile(value: Any, where: str) -> Any:
    _object(
        value, {"env", "checks", "tooling_paths", "id", "prepare", "test_paths"}, where
    )
    _shape_id(value["id"], where + ".id")
    require(isinstance(value["env"], dict), where + ".env", "object required")
    require(len(value["env"]) <= 64, where + ".env", "too many keys")
    for key, item in value["env"].items():
        _format(key, "env-key", where + ".env")
        _text(item, where + ".env", 8192, minimum=0, nonblank=False)
    require(
        isinstance(value["prepare"], list) and 0 <= len(value["prepare"]) <= 32,
        where + ".prepare",
        "array length",
    )
    for index_9, item_9 in enumerate(value["prepare"]):
        _shape_step(item_9, where + ".prepare" + f"[{index_9}]")
    require(
        isinstance(value["checks"], list) and 1 <= len(value["checks"]) <= 32,
        where + ".checks",
        "array length",
    )
    for index_10, item_10 in enumerate(value["checks"]):
        _shape_check(item_10, where + ".checks" + f"[{index_10}]")
    require(
        isinstance(value["test_paths"], list) and 1 <= len(value["test_paths"]) <= 32,
        where + ".test_paths",
        "array length",
    )
    _unique(value["test_paths"], where + ".test_paths")
    for index_11, item_11 in enumerate(value["test_paths"]):
        _shape_path_rule(item_11, where + ".test_paths" + f"[{index_11}]")
    require(
        isinstance(value["tooling_paths"], list)
        and 0 <= len(value["tooling_paths"]) <= 64,
        where + ".tooling_paths",
        "array length",
    )
    _unique(value["tooling_paths"], where + ".tooling_paths")
    for index_12, item_12 in enumerate(value["tooling_paths"]):
        _shape_path_rule(item_12, where + ".tooling_paths" + f"[{index_12}]")
    _semantic("checks_profile", value, where)
    return value


def _shape_execution_profile(value: Any, where: str) -> Any:
    _object(
        value,
        {
            "registry_rules",
            "image_digest",
            "edit_seconds",
            "cpu_millis",
            "id",
            "checks_seconds",
            "pids",
            "memory_mib",
            "probe_seconds",
            "network",
        },
        where,
    )
    _shape_id(value["id"], where + ".id")
    _text(value["image_digest"], where + ".image_digest", 71, minimum=71, nonblank=True)
    _format(value["image_digest"], "image-digest", where + ".image_digest")
    _choice(value["network"], ("none", "registries"), where + ".network")
    require(
        isinstance(value["registry_rules"], list)
        and 0 <= len(value["registry_rules"]) <= 32,
        where + ".registry_rules",
        "array length",
    )
    _unique(value["registry_rules"], where + ".registry_rules")
    for index_13, item_13 in enumerate(value["registry_rules"]):
        _text(
            item_13,
            where + ".registry_rules" + f"[{index_13}]",
            253,
            minimum=1,
            nonblank=True,
        )
        _format(item_13, "registry", where + ".registry_rules" + f"[{index_13}]")
    _integer(value["cpu_millis"], where + ".cpu_millis", 1, 64000)
    _integer(value["memory_mib"], where + ".memory_mib", 64, 131072)
    _integer(value["pids"], where + ".pids", 1, 4096)
    _integer(value["edit_seconds"], where + ".edit_seconds", 1, 900)
    _integer(value["checks_seconds"], where + ".checks_seconds", 1, 900)
    _integer(value["probe_seconds"], where + ".probe_seconds", 1, 30)
    _semantic("execution_profile", value, where)
    return value


def _shape_checks_profile_bundle(value: Any, where: str) -> Any:
    _object(value, {"definition", "ref"}, where)
    _shape_profile_ref(value["ref"], where + ".ref")
    _shape_checks_profile(value["definition"], where + ".definition")
    _semantic("checks_profile_bundle", value, where)
    return value


def _shape_execution_profile_bundle(value: Any, where: str) -> Any:
    _object(value, {"definition", "ref"}, where)
    _shape_profile_ref(value["ref"], where + ".ref")
    _shape_execution_profile(value["definition"], where + ".definition")
    _semantic("execution_profile_bundle", value, where)
    return value


def _shape_profiles_input(value: Any, where: str) -> Any:
    _object(value, {"execution_profile_id", "checks_profile_id"}, where)
    _shape_id(value["checks_profile_id"], where + ".checks_profile_id")
    _shape_id(value["execution_profile_id"], where + ".execution_profile_id")
    _semantic("profiles_input", value, where)
    return value


def _shape_profiles_output(value: Any, where: str) -> Any:
    _object(value, {"checks_profile", "execution_profile"}, where)
    _shape_checks_profile_bundle(value["checks_profile"], where + ".checks_profile")
    _shape_execution_profile_bundle(
        value["execution_profile"], where + ".execution_profile"
    )
    _semantic("profiles_output", value, where)
    return value


def _shape_plan(value: Any, where: str) -> Any:
    _object(
        value,
        {
            "max_full_reviews",
            "source",
            "context_text",
            "max_closures",
            "recipe_sha256",
            "task",
            "max_edit_rounds",
            "goal",
            "checks_profile",
            "recipe",
            "execution_profile",
        },
        where,
    )
    require(
        canonical_execution_bytes(value["recipe"])
        == canonical_execution_bytes("code-change.v1"),
        where + ".recipe",
        "unexpected constant",
    )
    _shape_sha256(value["recipe_sha256"], where + ".recipe_sha256")
    _text(value["goal"], where + ".goal", 8000, minimum=1, nonblank=True)
    _text(
        value["context_text"], where + ".context_text", 16000, minimum=0, nonblank=False
    )
    _shape_source(value["source"], where + ".source")
    _shape_task(value["task"], where + ".task")
    _shape_checks_profile_bundle(value["checks_profile"], where + ".checks_profile")
    _shape_execution_profile_bundle(
        value["execution_profile"], where + ".execution_profile"
    )
    require(
        canonical_execution_bytes(value["max_edit_rounds"])
        == canonical_execution_bytes(2),
        where + ".max_edit_rounds",
        "unexpected constant",
    )
    require(
        canonical_execution_bytes(value["max_full_reviews"])
        == canonical_execution_bytes(1),
        where + ".max_full_reviews",
        "unexpected constant",
    )
    require(
        canonical_execution_bytes(value["max_closures"])
        == canonical_execution_bytes(1),
        where + ".max_closures",
        "unexpected constant",
    )
    _semantic("plan", value, where)
    return value


def _shape_artifact_ref(value: Any, where: str) -> Any:
    _object(
        value, {"ledger_id", "media_type", "runner_id", "sha256", "size_bytes"}, where
    )
    _shape_id(value["runner_id"], where + ".runner_id")
    _shape_id(value["ledger_id"], where + ".ledger_id")
    _shape_sha256(value["sha256"], where + ".sha256")
    _integer(value["size_bytes"], where + ".size_bytes", 0, 33554432)
    _choice(
        value["media_type"],
        ("application/x-git-bundle", "application/json", "text/plain"),
        where + ".media_type",
    )
    _semantic("artifact_ref", value, where)
    return value


def _shape_candidate(value: Any, where: str) -> Any:
    _object(
        value,
        {
            "source",
            "bundle_ref",
            "changed_paths",
            "commit_sha",
            "tree_sha",
            "input_candidate_sha256",
        },
        where,
    )
    _shape_source(value["source"], where + ".source")
    if value["input_candidate_sha256"] is not None:
        _shape_sha256(
            value["input_candidate_sha256"], where + ".input_candidate_sha256"
        )
    _shape_git_sha(value["commit_sha"], where + ".commit_sha")
    _shape_git_sha(value["tree_sha"], where + ".tree_sha")
    _shape_artifact_ref(value["bundle_ref"], where + ".bundle_ref")
    require(
        isinstance(value["changed_paths"], list)
        and 1 <= len(value["changed_paths"]) <= 32,
        where + ".changed_paths",
        "array length",
    )
    _unique(value["changed_paths"], where + ".changed_paths")
    for index_14, item_14 in enumerate(value["changed_paths"]):
        _shape_path(item_14, where + ".changed_paths" + f"[{index_14}]")
    _semantic("candidate", value, where)
    return value


def _shape_checkpoint(value: Any, where: str) -> Any:
    _object(
        value,
        {"reason", "held", "source", "bundle_ref", "input_candidate_sha256"},
        where,
    )
    _shape_source(value["source"], where + ".source")
    if value["input_candidate_sha256"] is not None:
        _shape_sha256(
            value["input_candidate_sha256"], where + ".input_candidate_sha256"
        )
    if value["bundle_ref"] is not None:
        _shape_artifact_ref(value["bundle_ref"], where + ".bundle_ref")
    _boolean(value["held"], where + ".held")
    _text(value["reason"], where + ".reason", 4000, minimum=1, nonblank=True)
    _semantic("checkpoint", value, where)
    return value


def _shape_review_criterion(value: Any, where: str) -> Any:
    _object(value, {"status", "evidence_ids", "id"}, where)
    _text(value["id"], where + ".id", 128, minimum=1, nonblank=True)
    _format(value["id"], "criterion-id", where + ".id")
    _choice(value["status"], ("pass", "fail", "unknown"), where + ".status")
    require(
        isinstance(value["evidence_ids"], list)
        and 1 <= len(value["evidence_ids"]) <= 256,
        where + ".evidence_ids",
        "array length",
    )
    _unique(value["evidence_ids"], where + ".evidence_ids")
    for index_15, item_15 in enumerate(value["evidence_ids"]):
        _text(
            item_15,
            where + ".evidence_ids" + f"[{index_15}]",
            128,
            minimum=1,
            nonblank=True,
        )
    _semantic("review_criterion", value, where)
    return value


def _shape_finding(value: Any, where: str) -> Any:
    _variant(
        value,
        where,
        (
            _variant_16,
            _variant_19,
        ),
    )
    _semantic("finding", value, where)
    return value


def _shape_package_identity(value: Any, where: str) -> Any:
    _object(
        value,
        {
            "distribution",
            "wheel_sha256",
            "source_kind",
            "root_package",
            "version",
            "code_sha256",
        },
        where,
    )
    _text(value["distribution"], where + ".distribution", 256, minimum=1, nonblank=True)
    _text(value["version"], where + ".version", 128, minimum=1, nonblank=True)
    _text(value["root_package"], where + ".root_package", 256, minimum=1, nonblank=True)
    _choice(value["source_kind"], ("installed", "editable"), where + ".source_kind")
    _shape_sha256(value["code_sha256"], where + ".code_sha256")
    if value["wheel_sha256"] is not None:
        _shape_sha256(value["wheel_sha256"], where + ".wheel_sha256")
    _semantic("package_identity", value, where)
    return value


def _shape_review_output(value: Any, where: str) -> Any:
    _object(value, {"findings", "explanation", "criteria", "verdict"}, where)
    require(
        isinstance(value["criteria"], list) and 1 <= len(value["criteria"]) <= 36,
        where + ".criteria",
        "array length",
    )
    for index_22, item_22 in enumerate(value["criteria"]):
        _shape_review_criterion(item_22, where + ".criteria" + f"[{index_22}]")
    require(
        isinstance(value["findings"], list) and 0 <= len(value["findings"]) <= 40,
        where + ".findings",
        "array length",
    )
    for index_23, item_23 in enumerate(value["findings"]):
        _shape_finding(item_23, where + ".findings" + f"[{index_23}]")
    _choice(value["verdict"], ("accept", "revise", "unknown"), where + ".verdict")
    _text(value["explanation"], where + ".explanation", 4000, minimum=1, nonblank=True)
    _semantic("review_output", value, where)
    return value


def _shape_review(value: Any, where: str) -> Any:
    _object(
        value,
        {
            "plan_sha256",
            "findings",
            "packet_sha256",
            "explanation",
            "criteria",
            "review_id",
            "trace_ref",
            "verdict",
            "verifier_artifact",
            "candidate_ref",
        },
        where,
    )
    _shape_id(value["review_id"], where + ".review_id")
    _shape_sha256(value["plan_sha256"], where + ".plan_sha256")
    _shape_candidate_ref(value["candidate_ref"], where + ".candidate_ref")
    _shape_sha256(value["packet_sha256"], where + ".packet_sha256")
    _shape_package_identity(value["verifier_artifact"], where + ".verifier_artifact")
    _object(value["trace_ref"], {"run_id", "call_id"}, where + ".trace_ref")
    _text(
        value["trace_ref"]["run_id"],
        where + ".trace_ref" + ".run_id",
        128,
        minimum=1,
        nonblank=True,
    )
    _text(
        value["trace_ref"]["call_id"],
        where + ".trace_ref" + ".call_id",
        128,
        minimum=1,
        nonblank=True,
    )
    require(
        isinstance(value["criteria"], list) and 1 <= len(value["criteria"]) <= 36,
        where + ".criteria",
        "array length",
    )
    for index_24, item_24 in enumerate(value["criteria"]):
        _shape_review_criterion(item_24, where + ".criteria" + f"[{index_24}]")
    require(
        isinstance(value["findings"], list) and 0 <= len(value["findings"]) <= 40,
        where + ".findings",
        "array length",
    )
    for index_25, item_25 in enumerate(value["findings"]):
        _shape_finding(item_25, where + ".findings" + f"[{index_25}]")
    _choice(value["verdict"], ("accept", "revise", "unknown"), where + ".verdict")
    _text(value["explanation"], where + ".explanation", 4000, minimum=1, nonblank=True)
    _semantic("review", value, where)
    return value


def _shape_probe_spec(value: Any, where: str) -> Any:
    _object(
        value,
        {"finding_id", "cwd", "probe_id", "overlay_paths", "argv", "expected_case_id"},
        where,
    )
    _text(value["finding_id"], where + ".finding_id", 68, minimum=1, nonblank=True)
    _format(value["finding_id"], "finding-id", where + ".finding_id")
    _shape_id(value["probe_id"], where + ".probe_id")
    require(
        isinstance(value["argv"], list) and 4 <= len(value["argv"]) <= 4,
        where + ".argv",
        "array length",
    )
    for index_26, item_26 in enumerate(value["argv"]):
        _text(
            item_26, where + ".argv" + f"[{index_26}]", 8192, minimum=1, nonblank=True
        )
    _text(value["cwd"], where + ".cwd", 4096, minimum=1, nonblank=True)
    _format(value["cwd"], "cwd", where + ".cwd")
    require(
        isinstance(value["overlay_paths"], list)
        and 1 <= len(value["overlay_paths"]) <= 16,
        where + ".overlay_paths",
        "array length",
    )
    _unique(value["overlay_paths"], where + ".overlay_paths")
    for index_27, item_27 in enumerate(value["overlay_paths"]):
        _shape_path(item_27, where + ".overlay_paths" + f"[{index_27}]")
    _text(
        value["expected_case_id"],
        where + ".expected_case_id",
        512,
        minimum=1,
        nonblank=True,
    )
    _semantic("probe_spec", value, where)
    return value


def _shape_author_closure_item(value: Any, where: str) -> Any:
    _object(
        value,
        {
            "probe_specs",
            "finding_id",
            "guarantee_ids",
            "explanation",
            "removed_conditions",
            "disposition",
            "changed_paths",
        },
        where,
    )
    _text(value["finding_id"], where + ".finding_id", 68, minimum=1, nonblank=True)
    _format(value["finding_id"], "finding-id", where + ".finding_id")
    _choice(value["disposition"], ("fixed", "disputed"), where + ".disposition")
    _text(value["explanation"], where + ".explanation", 2000, minimum=1, nonblank=True)
    require(
        isinstance(value["changed_paths"], list)
        and 0 <= len(value["changed_paths"]) <= 32,
        where + ".changed_paths",
        "array length",
    )
    _unique(value["changed_paths"], where + ".changed_paths")
    for index_28, item_28 in enumerate(value["changed_paths"]):
        _shape_path(item_28, where + ".changed_paths" + f"[{index_28}]")
    require(
        isinstance(value["removed_conditions"], list)
        and 0 <= len(value["removed_conditions"]) <= 32,
        where + ".removed_conditions",
        "array length",
    )
    for index_29, item_29 in enumerate(value["removed_conditions"]):
        _text(
            item_29,
            where + ".removed_conditions" + f"[{index_29}]",
            2000,
            minimum=1,
            nonblank=True,
        )
    require(
        isinstance(value["guarantee_ids"], list)
        and 0 <= len(value["guarantee_ids"]) <= 16,
        where + ".guarantee_ids",
        "array length",
    )
    _unique(value["guarantee_ids"], where + ".guarantee_ids")
    for index_30, item_30 in enumerate(value["guarantee_ids"]):
        _shape_id(item_30, where + ".guarantee_ids" + f"[{index_30}]")
    require(
        isinstance(value["probe_specs"], list) and 0 <= len(value["probe_specs"]) <= 16,
        where + ".probe_specs",
        "array length",
    )
    for index_31, item_31 in enumerate(value["probe_specs"]):
        _shape_probe_spec(item_31, where + ".probe_specs" + f"[{index_31}]")
    _semantic("author_closure_item", value, where)
    return value


def _shape_author_closure(value: Any, where: str) -> Any:
    _object(value, {"items"}, where)
    require(
        isinstance(value["items"], list) and 1 <= len(value["items"]) <= 40,
        where + ".items",
        "array length",
    )
    for index_32, item_32 in enumerate(value["items"]):
        _shape_author_closure_item(item_32, where + ".items" + f"[{index_32}]")
    _semantic("author_closure", value, where)
    return value


def _shape_author_output(value: Any, where: str) -> Any:
    _object(value, {"closure", "summary"}, where)
    _text(value["summary"], where + ".summary", 8000, minimum=0, nonblank=False)
    if value["closure"] is not None:
        _shape_author_closure(value["closure"], where + ".closure")
    require(len(canonical_execution_bytes(value)) <= 262144, where, "byte limit")
    _semantic("author_output", value, where)
    return value


def _shape_closure_manifest(value: Any, where: str) -> Any:
    _object(value, {"from_candidate_ref", "to_candidate_ref", "items"}, where)
    _shape_candidate_ref(value["from_candidate_ref"], where + ".from_candidate_ref")
    _shape_candidate_ref(value["to_candidate_ref"], where + ".to_candidate_ref")
    require(
        isinstance(value["items"], list) and 1 <= len(value["items"]) <= 40,
        where + ".items",
        "array length",
    )
    for index_33, item_33 in enumerate(value["items"]):
        _object(
            item_33,
            {
                "finding_id",
                "guarantee_ids",
                "explanation",
                "proof_refs",
                "removed_conditions",
                "disposition",
                "changed_paths",
            },
            where + ".items" + f"[{index_33}]",
        )
        _text(
            item_33["finding_id"],
            where + ".items" + f"[{index_33}]" + ".finding_id",
            68,
            minimum=1,
            nonblank=True,
        )
        _format(
            item_33["finding_id"],
            "finding-id",
            where + ".items" + f"[{index_33}]" + ".finding_id",
        )
        _choice(
            item_33["disposition"],
            ("fixed", "disputed"),
            where + ".items" + f"[{index_33}]" + ".disposition",
        )
        _text(
            item_33["explanation"],
            where + ".items" + f"[{index_33}]" + ".explanation",
            2000,
            minimum=1,
            nonblank=True,
        )
        require(
            isinstance(item_33["changed_paths"], list)
            and 0 <= len(item_33["changed_paths"]) <= 32,
            where + ".items" + f"[{index_33}]" + ".changed_paths",
            "array length",
        )
        _unique(
            item_33["changed_paths"],
            where + ".items" + f"[{index_33}]" + ".changed_paths",
        )
        for index_34, item_34 in enumerate(item_33["changed_paths"]):
            _shape_path(
                item_34,
                where + ".items" + f"[{index_33}]" + ".changed_paths" + f"[{index_34}]",
            )
        require(
            isinstance(item_33["removed_conditions"], list)
            and 0 <= len(item_33["removed_conditions"]) <= 32,
            where + ".items" + f"[{index_33}]" + ".removed_conditions",
            "array length",
        )
        for index_35, item_35 in enumerate(item_33["removed_conditions"]):
            _text(
                item_35,
                where
                + ".items"
                + f"[{index_33}]"
                + ".removed_conditions"
                + f"[{index_35}]",
                2000,
                minimum=1,
                nonblank=True,
            )
        require(
            isinstance(item_33["guarantee_ids"], list)
            and 0 <= len(item_33["guarantee_ids"]) <= 16,
            where + ".items" + f"[{index_33}]" + ".guarantee_ids",
            "array length",
        )
        _unique(
            item_33["guarantee_ids"],
            where + ".items" + f"[{index_33}]" + ".guarantee_ids",
        )
        for index_36, item_36 in enumerate(item_33["guarantee_ids"]):
            _shape_id(
                item_36,
                where + ".items" + f"[{index_33}]" + ".guarantee_ids" + f"[{index_36}]",
            )
        require(
            isinstance(item_33["proof_refs"], list)
            and 0 <= len(item_33["proof_refs"]) <= 32,
            where + ".items" + f"[{index_33}]" + ".proof_refs",
            "array length",
        )
        _unique(
            item_33["proof_refs"], where + ".items" + f"[{index_33}]" + ".proof_refs"
        )
        for index_37, item_37 in enumerate(item_33["proof_refs"]):
            _shape_evidence_ref(
                item_37,
                where + ".items" + f"[{index_33}]" + ".proof_refs" + f"[{index_37}]",
            )
    _semantic("closure_manifest", value, where)
    return value


def _shape_closure_output(value: Any, where: str) -> Any:
    _object(
        value, {"new_scope_risk", "explanation", "criteria", "items", "verdict"}, where
    )
    require(
        isinstance(value["items"], list) and 1 <= len(value["items"]) <= 40,
        where + ".items",
        "array length",
    )
    for index_38, item_38 in enumerate(value["items"]):
        _object(
            item_38,
            {"status", "finding_id", "evidence_ids"},
            where + ".items" + f"[{index_38}]",
        )
        _text(
            item_38["finding_id"],
            where + ".items" + f"[{index_38}]" + ".finding_id",
            68,
            minimum=1,
            nonblank=True,
        )
        _format(
            item_38["finding_id"],
            "finding-id",
            where + ".items" + f"[{index_38}]" + ".finding_id",
        )
        _choice(
            item_38["status"],
            ("pass", "fail", "unknown"),
            where + ".items" + f"[{index_38}]" + ".status",
        )
        require(
            isinstance(item_38["evidence_ids"], list)
            and 1 <= len(item_38["evidence_ids"]) <= 256,
            where + ".items" + f"[{index_38}]" + ".evidence_ids",
            "array length",
        )
        _unique(
            item_38["evidence_ids"],
            where + ".items" + f"[{index_38}]" + ".evidence_ids",
        )
        for index_39, item_39 in enumerate(item_38["evidence_ids"]):
            _text(
                item_39,
                where + ".items" + f"[{index_38}]" + ".evidence_ids" + f"[{index_39}]",
                128,
                minimum=1,
                nonblank=True,
            )
    require(
        isinstance(value["criteria"], list) and 1 <= len(value["criteria"]) <= 36,
        where + ".criteria",
        "array length",
    )
    for index_40, item_40 in enumerate(value["criteria"]):
        _shape_review_criterion(item_40, where + ".criteria" + f"[{index_40}]")
    _boolean(value["new_scope_risk"], where + ".new_scope_risk")
    _choice(value["verdict"], ("pass", "fail", "unknown"), where + ".verdict")
    _text(value["explanation"], where + ".explanation", 4000, minimum=1, nonblank=True)
    _semantic("closure_output", value, where)
    return value


def _shape_closure(value: Any, where: str) -> Any:
    _object(
        value,
        {
            "new_scope_risk",
            "packet_sha256",
            "to_candidate_ref",
            "criteria",
            "explanation",
            "trace_ref",
            "closure_id",
            "review_ref",
            "verdict",
            "from_candidate_ref",
            "manifest_sha256",
            "verifier_artifact",
            "proof_report_refs",
            "items",
        },
        where,
    )
    _shape_id(value["closure_id"], where + ".closure_id")
    _shape_review_ref(value["review_ref"], where + ".review_ref")
    _shape_candidate_ref(value["from_candidate_ref"], where + ".from_candidate_ref")
    _shape_candidate_ref(value["to_candidate_ref"], where + ".to_candidate_ref")
    _shape_sha256(value["packet_sha256"], where + ".packet_sha256")
    _shape_sha256(value["manifest_sha256"], where + ".manifest_sha256")
    _shape_package_identity(value["verifier_artifact"], where + ".verifier_artifact")
    _object(value["trace_ref"], {"run_id", "call_id"}, where + ".trace_ref")
    _text(
        value["trace_ref"]["run_id"],
        where + ".trace_ref" + ".run_id",
        128,
        minimum=1,
        nonblank=True,
    )
    _text(
        value["trace_ref"]["call_id"],
        where + ".trace_ref" + ".call_id",
        128,
        minimum=1,
        nonblank=True,
    )
    require(
        isinstance(value["proof_report_refs"], list)
        and 0 <= len(value["proof_report_refs"]) <= 128,
        where + ".proof_report_refs",
        "array length",
    )
    _unique(value["proof_report_refs"], where + ".proof_report_refs")
    for index_41, item_41 in enumerate(value["proof_report_refs"]):
        _shape_evidence_ref(item_41, where + ".proof_report_refs" + f"[{index_41}]")
    require(
        isinstance(value["items"], list) and 1 <= len(value["items"]) <= 40,
        where + ".items",
        "array length",
    )
    for index_42, item_42 in enumerate(value["items"]):
        _object(
            item_42,
            {"status", "finding_id", "evidence_ids"},
            where + ".items" + f"[{index_42}]",
        )
        _text(
            item_42["finding_id"],
            where + ".items" + f"[{index_42}]" + ".finding_id",
            68,
            minimum=1,
            nonblank=True,
        )
        _format(
            item_42["finding_id"],
            "finding-id",
            where + ".items" + f"[{index_42}]" + ".finding_id",
        )
        _choice(
            item_42["status"],
            ("pass", "fail", "unknown"),
            where + ".items" + f"[{index_42}]" + ".status",
        )
        require(
            isinstance(item_42["evidence_ids"], list)
            and 1 <= len(item_42["evidence_ids"]) <= 256,
            where + ".items" + f"[{index_42}]" + ".evidence_ids",
            "array length",
        )
        _unique(
            item_42["evidence_ids"],
            where + ".items" + f"[{index_42}]" + ".evidence_ids",
        )
        for index_43, item_43 in enumerate(item_42["evidence_ids"]):
            _text(
                item_43,
                where + ".items" + f"[{index_42}]" + ".evidence_ids" + f"[{index_43}]",
                128,
                minimum=1,
                nonblank=True,
            )
    require(
        isinstance(value["criteria"], list) and 1 <= len(value["criteria"]) <= 36,
        where + ".criteria",
        "array length",
    )
    for index_44, item_44 in enumerate(value["criteria"]):
        _shape_review_criterion(item_44, where + ".criteria" + f"[{index_44}]")
    _boolean(value["new_scope_risk"], where + ".new_scope_risk")
    _choice(value["verdict"], ("pass", "fail", "unknown"), where + ".verdict")
    _text(value["explanation"], where + ".explanation", 4000, minimum=1, nonblank=True)
    _semantic("closure", value, where)
    return value


def _shape_packet_item(value: Any, where: str) -> Any:
    _object(value, {"kind", "sha256", "text", "id"}, where)
    _text(value["id"], where + ".id", 128, minimum=1, nonblank=True)
    _choice(
        value["kind"],
        ("plan", "diff", "source", "check", "proof", "author"),
        where + ".kind",
    )
    _shape_sha256(value["sha256"], where + ".sha256")
    _text(value["text"], where + ".text", 262144, minimum=0, nonblank=False)
    _semantic("packet_item", value, where)
    return value


def _shape_packet(value: Any, where: str) -> Any:
    _object(value, {"plan_sha256", "candidate_refs", "items"}, where)
    _shape_sha256(value["plan_sha256"], where + ".plan_sha256")
    require(
        isinstance(value["candidate_refs"], list)
        and 1 <= len(value["candidate_refs"]) <= 2,
        where + ".candidate_refs",
        "array length",
    )
    _unique(value["candidate_refs"], where + ".candidate_refs")
    for index_45, item_45 in enumerate(value["candidate_refs"]):
        _shape_candidate_ref(item_45, where + ".candidate_refs" + f"[{index_45}]")
    require(
        isinstance(value["items"], list) and 1 <= len(value["items"]) <= 256,
        where + ".items",
        "array length",
    )
    for index_46, item_46 in enumerate(value["items"]):
        _shape_packet_item(item_46, where + ".items" + f"[{index_46}]")
    require(len(canonical_execution_bytes(value)) <= 262144, where, "byte limit")
    _semantic("packet", value, where)
    return value


def _shape_cases(value: Any, where: str) -> Any:
    _object(value, {"version", "cases"}, where)
    require(
        canonical_execution_bytes(value["version"]) == canonical_execution_bytes(1),
        where + ".version",
        "unexpected constant",
    )
    require(
        isinstance(value["cases"], list) and 0 <= len(value["cases"]) <= 10000,
        where + ".cases",
        "array length",
    )
    for index_47, item_47 in enumerate(value["cases"]):
        _object(
            item_47, {"status", "id", "category"}, where + ".cases" + f"[{index_47}]"
        )
        _text(
            item_47["id"],
            where + ".cases" + f"[{index_47}]" + ".id",
            512,
            minimum=1,
            nonblank=True,
        )
        _choice(
            item_47["status"],
            ("pass", "fail", "skipped"),
            where + ".cases" + f"[{index_47}]" + ".status",
        )
        if item_47["category"] is not None:
            _choice(
                item_47["category"],
                ("assertion", "infrastructure"),
                where + ".cases" + f"[{index_47}]" + ".category",
            )
    _semantic("cases", value, where)
    return value


def _shape_step_result(value: Any, where: str) -> Any:
    _object(value, {"status", "exit_code", "id", "log_ref"}, where)
    _shape_id(value["id"], where + ".id")
    _choice(value["status"], ("pass", "fail", "unknown", "skipped"), where + ".status")
    if value["exit_code"] is not None:
        _integer(value["exit_code"], where + ".exit_code", -2147483648, 2147483647)
    _shape_artifact_ref(value["log_ref"], where + ".log_ref")
    _semantic("step_result", value, where)
    return value


def _shape_check_result(value: Any, where: str) -> Any:
    _object(
        value, {"required", "id", "status", "exit_code", "cases_ref", "log_ref"}, where
    )
    _shape_id(value["id"], where + ".id")
    _choice(value["status"], ("pass", "fail", "unknown", "skipped"), where + ".status")
    if value["exit_code"] is not None:
        _integer(value["exit_code"], where + ".exit_code", -2147483648, 2147483647)
    _shape_artifact_ref(value["log_ref"], where + ".log_ref")
    _boolean(value["required"], where + ".required")
    if value["cases_ref"] is not None:
        _shape_artifact_ref(value["cases_ref"], where + ".cases_ref")
    _semantic("check_result", value, where)
    return value


def _shape_check_report(value: Any, where: str) -> Any:
    _object(
        value,
        {
            "checks_profile_ref",
            "source",
            "tree_sha",
            "source_inventories",
            "checks",
            "execution_profile_ref",
            "all_required_passed",
            "prepare",
            "executor_sha256",
        },
        where,
    )
    _shape_source(value["source"], where + ".source")
    _shape_git_sha(value["tree_sha"], where + ".tree_sha")
    _shape_profile_ref(value["checks_profile_ref"], where + ".checks_profile_ref")
    _shape_profile_ref(value["execution_profile_ref"], where + ".execution_profile_ref")
    _shape_sha256(value["executor_sha256"], where + ".executor_sha256")
    require(
        isinstance(value["prepare"], list) and 0 <= len(value["prepare"]) <= 32,
        where + ".prepare",
        "array length",
    )
    for index_48, item_48 in enumerate(value["prepare"]):
        _shape_step_result(item_48, where + ".prepare" + f"[{index_48}]")
    require(
        isinstance(value["checks"], list) and 1 <= len(value["checks"]) <= 32,
        where + ".checks",
        "array length",
    )
    for index_49, item_49 in enumerate(value["checks"]):
        _shape_check_result(item_49, where + ".checks" + f"[{index_49}]")
    require(
        isinstance(value["source_inventories"], list)
        and 1 <= len(value["source_inventories"]) <= 130,
        where + ".source_inventories",
        "array length",
    )
    for index_50, item_50 in enumerate(value["source_inventories"]):
        _shape_artifact_ref(item_50, where + ".source_inventories" + f"[{index_50}]")
    _boolean(value["all_required_passed"], where + ".all_required_passed")
    _semantic("check_report", value, where)
    return value


def _shape_probe_report(value: Any, where: str) -> Any:
    _object(
        value,
        {
            "finding_id",
            "checks_profile_ref",
            "source",
            "argv",
            "status",
            "expected_case_id",
            "overlay_sha256",
            "tree_sha",
            "cases_ref",
            "log_ref",
            "source_inventories",
            "probe_id",
            "execution_profile_ref",
            "prepare",
            "executor_sha256",
        },
        where,
    )
    _text(value["finding_id"], where + ".finding_id", 68, minimum=1, nonblank=True)
    _format(value["finding_id"], "finding-id", where + ".finding_id")
    _shape_id(value["probe_id"], where + ".probe_id")
    _shape_source(value["source"], where + ".source")
    _shape_git_sha(value["tree_sha"], where + ".tree_sha")
    _shape_sha256(value["overlay_sha256"], where + ".overlay_sha256")
    _shape_sha256(value["executor_sha256"], where + ".executor_sha256")
    require(
        isinstance(value["source_inventories"], list)
        and 1 <= len(value["source_inventories"]) <= 6,
        where + ".source_inventories",
        "array length",
    )
    for index_51, item_51 in enumerate(value["source_inventories"]):
        _shape_artifact_ref(item_51, where + ".source_inventories" + f"[{index_51}]")
    require(
        isinstance(value["prepare"], list) and 0 <= len(value["prepare"]) <= 32,
        where + ".prepare",
        "array length",
    )
    for index_52, item_52 in enumerate(value["prepare"]):
        _shape_step_result(item_52, where + ".prepare" + f"[{index_52}]")
    require(
        isinstance(value["argv"], list) and 4 <= len(value["argv"]) <= 4,
        where + ".argv",
        "array length",
    )
    for index_53, item_53 in enumerate(value["argv"]):
        _text(
            item_53, where + ".argv" + f"[{index_53}]", 8192, minimum=1, nonblank=True
        )
    _text(
        value["expected_case_id"],
        where + ".expected_case_id",
        512,
        minimum=1,
        nonblank=True,
    )
    _shape_profile_ref(value["checks_profile_ref"], where + ".checks_profile_ref")
    _shape_profile_ref(value["execution_profile_ref"], where + ".execution_profile_ref")
    _choice(value["status"], ("pass", "expected_failure", "unknown"), where + ".status")
    if value["cases_ref"] is not None:
        _shape_artifact_ref(value["cases_ref"], where + ".cases_ref")
    _shape_artifact_ref(value["log_ref"], where + ".log_ref")
    _semantic("probe_report", value, where)
    return value


def _shape_inventory(value: Any, where: str) -> Any:
    _object(
        value,
        {"phase", "check_id", "files", "overlay_sha256", "expected_tree_sha"},
        where,
    )
    _choice(
        value["phase"],
        ("before_prepare", "after_prepare", "before_check", "after_check"),
        where + ".phase",
    )
    if value["check_id"] is not None:
        _shape_id(value["check_id"], where + ".check_id")
    _shape_git_sha(value["expected_tree_sha"], where + ".expected_tree_sha")
    if value["overlay_sha256"] is not None:
        _shape_sha256(value["overlay_sha256"], where + ".overlay_sha256")
    require(
        isinstance(value["files"], list) and 0 <= len(value["files"]) <= 100000,
        where + ".files",
        "array length",
    )
    for index_54, item_54 in enumerate(value["files"]):
        _variant(
            item_54,
            where + ".files" + f"[{index_54}]",
            (
                _variant_55,
                _variant_56,
            ),
        )
    _semantic("inventory", value, where)
    return value


def _shape_report(value: Any, where: str) -> Any:
    _object(
        value,
        {
            "artifact_refs",
            "source",
            "closure",
            "probe",
            "checkpoint",
            "checks",
            "outcome",
            "candidate",
            "summary",
        },
        where,
    )
    _choice(
        value["outcome"],
        ("done", "incomplete", "failed", "cancelled"),
        where + ".outcome",
    )
    _shape_source(value["source"], where + ".source")
    _text(value["summary"], where + ".summary", 8000, minimum=0, nonblank=False)
    if value["candidate"] is not None:
        _shape_candidate(value["candidate"], where + ".candidate")
    if value["checks"] is not None:
        _shape_check_report(value["checks"], where + ".checks")
    if value["probe"] is not None:
        _shape_probe_report(value["probe"], where + ".probe")
    if value["closure"] is not None:
        _shape_author_closure(value["closure"], where + ".closure")
    if value["checkpoint"] is not None:
        _shape_checkpoint(value["checkpoint"], where + ".checkpoint")
    require(
        isinstance(value["artifact_refs"], list)
        and 0 <= len(value["artifact_refs"]) <= 256,
        where + ".artifact_refs",
        "array length",
    )
    _unique(value["artifact_refs"], where + ".artifact_refs")
    for index_57, item_57 in enumerate(value["artifact_refs"]):
        _shape_artifact_ref(item_57, where + ".artifact_refs" + f"[{index_57}]")
    _semantic("report", value, where)
    return value


def _shape_source_input(value: Any, where: str) -> Any:
    _object(value, {"candidate", "source"}, where)
    _shape_source(value["source"], where + ".source")
    if value["candidate"] is not None:
        _shape_candidate(value["candidate"], where + ".candidate")
    _semantic("source_input", value, where)
    return value


def _shape_repair_input(value: Any, where: str) -> Any:
    _object(
        value,
        {
            "previous_candidate_ref",
            "required_findings",
            "previous_candidate",
            "failed_checks",
            "review",
        },
        where,
    )
    _shape_candidate_ref(
        value["previous_candidate_ref"], where + ".previous_candidate_ref"
    )
    _shape_candidate(value["previous_candidate"], where + ".previous_candidate")
    _shape_review(value["review"], where + ".review")
    require(
        isinstance(value["failed_checks"], list)
        and 0 <= len(value["failed_checks"]) <= 32,
        where + ".failed_checks",
        "array length",
    )
    for index_58, item_58 in enumerate(value["failed_checks"]):
        _shape_check_result(item_58, where + ".failed_checks" + f"[{index_58}]")
    require(
        isinstance(value["required_findings"], list)
        and 1 <= len(value["required_findings"]) <= 40,
        where + ".required_findings",
        "array length",
    )
    _unique(value["required_findings"], where + ".required_findings")
    for index_59, item_59 in enumerate(value["required_findings"]):
        _text(
            item_59,
            where + ".required_findings" + f"[{index_59}]",
            68,
            minimum=1,
            nonblank=True,
        )
        _format(item_59, "finding-id", where + ".required_findings" + f"[{index_59}]")
    _semantic("repair_input", value, where)
    return value


def _shape_job_spec(value: Any, where: str) -> Any:
    _variant(
        value,
        where,
        (
            _variant_60,
            _variant_61,
            _variant_62,
        ),
    )
    _semantic("job_spec", value, where)
    return value


def _shape_job_key(value: Any, where: str) -> Any:
    _object(value, {"issuer_instance_id", "job_id"}, where)
    _shape_id(value["issuer_instance_id"], where + ".issuer_instance_id")
    _shape_id(value["job_id"], where + ".job_id")
    _semantic("job_key", value, where)
    return value


def _shape_job_ref(value: Any, where: str) -> Any:
    _object(value, {"runner_id", "ledger_id", "job_sha256", "key"}, where)
    _shape_id(value["runner_id"], where + ".runner_id")
    _shape_id(value["ledger_id"], where + ".ledger_id")
    _shape_job_key(value["key"], where + ".key")
    _shape_sha256(value["job_sha256"], where + ".job_sha256")
    _semantic("job_ref", value, where)
    return value


def _shape_execution_snapshot(value: Any, where: str) -> Any:
    _object(
        value,
        {
            "report_acked",
            "seq",
            "job_ref",
            "report",
            "cleanup",
            "state",
            "cancel_requested",
            "report_sha256",
        },
        where,
    )
    _shape_job_ref(value["job_ref"], where + ".job_ref")
    _integer(value["seq"], where + ".seq", 1, 18446744073709551615)
    _choice(
        value["state"],
        (
            "admitted",
            "running",
            "stopping",
            "reported",
            "unknown",
            "cancelled_before_start",
        ),
        where + ".state",
    )
    _boolean(value["cancel_requested"], where + ".cancel_requested")
    if value["report"] is not None:
        _shape_report(value["report"], where + ".report")
    if value["report_sha256"] is not None:
        _shape_sha256(value["report_sha256"], where + ".report_sha256")
    _boolean(value["report_acked"], where + ".report_acked")
    _choice(
        value["cleanup"],
        ("not_requested", "pending", "done", "unknown"),
        where + ".cleanup",
    )
    _semantic("execution_snapshot", value, where)
    return value


def _shape_execution_submit_input(value: Any, where: str) -> Any:
    _object(value, {"stage_ref", "spec"}, where)
    _shape_stage_ref(value["stage_ref"], where + ".stage_ref")
    _shape_job_spec(value["spec"], where + ".spec")
    _semantic("execution_submit_input", value, where)
    return value


def _shape_execution_admission(value: Any, where: str) -> Any:
    _object(value, {"job_ref", "admission"}, where)
    _shape_job_ref(value["job_ref"], where + ".job_ref")
    _choice(value["admission"], ("accepted", "cancelled"), where + ".admission")
    _semantic("execution_admission", value, where)
    return value


def _shape_execution_read_input(value: Any, where: str) -> Any:
    _object(value, {"job_ref"}, where)
    _shape_job_ref(value["job_ref"], where + ".job_ref")
    _semantic("execution_read_input", value, where)
    return value


def _shape_execution_release_input(value: Any, where: str) -> Any:
    _object(value, {"report_sha256", "job_ref"}, where)
    _shape_job_ref(value["job_ref"], where + ".job_ref")
    _shape_sha256(value["report_sha256"], where + ".report_sha256")
    _semantic("execution_release_input", value, where)
    return value


def _shape_execution_release_output(value: Any, where: str) -> Any:
    _object(value, {"cleanup", "job_ref"}, where)
    _shape_job_ref(value["job_ref"], where + ".job_ref")
    require(
        canonical_execution_bytes(value["cleanup"])
        == canonical_execution_bytes("done"),
        where + ".cleanup",
        "unexpected constant",
    )
    _semantic("execution_release_output", value, where)
    return value


def _shape_execution_cancel_output(value: Any, where: str) -> Any:
    _object(value, {"cancel_requested", "job_ref"}, where)
    _shape_job_ref(value["job_ref"], where + ".job_ref")
    _boolean(value["cancel_requested"], where + ".cancel_requested")
    _semantic("execution_cancel_output", value, where)
    return value


def _shape_wire_hello_input(value: Any, where: str) -> Any:
    _object(value, set(), where)
    _semantic("wire_hello_input", value, where)
    return value


def _shape_wire_hello_output(value: Any, where: str) -> Any:
    _object(
        value, {"ledger_id", "artifact_api", "runner_id", "capacity", "recipes"}, where
    )
    _shape_id(value["runner_id"], where + ".runner_id")
    _shape_id(value["ledger_id"], where + ".ledger_id")
    require(
        canonical_execution_bytes(value["capacity"]) == canonical_execution_bytes(1),
        where + ".capacity",
        "unexpected constant",
    )
    require(
        canonical_execution_bytes(value["recipes"])
        == canonical_execution_bytes(["code-change.v1"]),
        where + ".recipes",
        "unexpected constant",
    )
    require(
        canonical_execution_bytes(value["artifact_api"])
        == canonical_execution_bytes(1),
        where + ".artifact_api",
        "unexpected constant",
    )
    _semantic("wire_hello_output", value, where)
    return value


def _shape_wire_submit_input(value: Any, where: str) -> Any:
    _object(value, {"spec", "key"}, where)
    _shape_job_key(value["key"], where + ".key")
    _shape_job_spec(value["spec"], where + ".spec")
    _semantic("wire_submit_input", value, where)
    return value


def _shape_wire_lookup_input(value: Any, where: str) -> Any:
    _object(value, {"key"}, where)
    _shape_job_key(value["key"], where + ".key")
    _semantic("wire_lookup_input", value, where)
    return value


def _shape_wire_lookup_output(value: Any, where: str) -> Any:
    _variant(
        value,
        where,
        (
            _variant_63,
            _variant_64,
        ),
    )
    _semantic("wire_lookup_output", value, where)
    return value


def _shape_wire_cancel_input(value: Any, where: str) -> Any:
    _object(value, {"job_sha256", "key"}, where)
    _shape_job_key(value["key"], where + ".key")
    _shape_sha256(value["job_sha256"], where + ".job_sha256")
    _semantic("wire_cancel_input", value, where)
    return value


def _shape_wire_ack_output(value: Any, where: str) -> Any:
    _object(value, {"report_acked", "report_sha256", "job_ref"}, where)
    _shape_job_ref(value["job_ref"], where + ".job_ref")
    _shape_sha256(value["report_sha256"], where + ".report_sha256")
    require(
        canonical_execution_bytes(value["report_acked"])
        == canonical_execution_bytes(True),
        where + ".report_acked",
        "unexpected constant",
    )
    _semantic("wire_ack_output", value, where)
    return value


def _shape_wire_artifact_input(value: Any, where: str) -> Any:
    _object(value, {"max_bytes", "artifact_ref", "job_ref", "offset"}, where)
    _shape_job_ref(value["job_ref"], where + ".job_ref")
    _shape_artifact_ref(value["artifact_ref"], where + ".artifact_ref")
    _integer(value["offset"], where + ".offset", 0, 18446744073709551615)
    _integer(value["max_bytes"], where + ".max_bytes", 1, 262144)
    _semantic("wire_artifact_input", value, where)
    return value


def _shape_execution_artifact_input(value: Any, where: str) -> Any:
    _object(value, {"max_bytes", "stage_ref", "artifact_ref", "offset"}, where)
    _shape_stage_ref(value["stage_ref"], where + ".stage_ref")
    _shape_artifact_ref(value["artifact_ref"], where + ".artifact_ref")
    _integer(value["offset"], where + ".offset", 0, 18446744073709551615)
    _integer(value["max_bytes"], where + ".max_bytes", 1, 262144)
    _semantic("execution_artifact_input", value, where)
    return value


def _shape_artifact_chunk(value: Any, where: str) -> Any:
    _object(value, {"data_base64", "eof", "artifact_ref", "offset"}, where)
    _shape_artifact_ref(value["artifact_ref"], where + ".artifact_ref")
    _integer(value["offset"], where + ".offset", 0, 18446744073709551615)
    _text(
        value["data_base64"], where + ".data_base64", 349528, minimum=0, nonblank=False
    )
    _format(value["data_base64"], "base64", where + ".data_base64")
    _boolean(value["eof"], where + ".eof")
    _semantic("artifact_chunk", value, where)
    return value


def _shape_wire_error(value: Any, where: str) -> Any:
    _object(value, {"details", "message", "code"}, where)
    _choice(
        value["code"],
        (
            "bad_request",
            "incompatible",
            "unsupported_recipe",
            "busy",
            "job_conflict",
            "job_not_found",
            "identity_mismatch",
            "report_conflict",
            "not_terminal",
            "source_unavailable",
            "store_error",
            "internal_error",
            "profile_mismatch",
            "artifact_invalid",
            "artifact_unavailable",
            "artifact_not_retained",
        ),
        where + ".code",
    )
    _text(value["message"], where + ".message", 4000, minimum=1, nonblank=True)
    if value["details"] is not None:
        require(
            isinstance(value["details"], dict), where + ".details", "object required"
        )
        require(
            len(canonical_execution_bytes(value["details"])) <= 8192,
            where + ".details",
            "byte limit",
        )
    _semantic("wire_error", value, where)
    return value


def _shape_lookup_input(value: Any, where: str) -> Any:
    _object(value, {"key"}, where)
    _shape_admission_key(value["key"], where + ".key")
    _semantic("lookup_input", value, where)
    return value


def _shape_lookup_output(value: Any, where: str) -> Any:
    _variant(
        value,
        where,
        (
            _variant_65,
            _variant_66,
        ),
    )
    _semantic("lookup_output", value, where)
    return value


def _shape_read_input(value: Any, where: str) -> Any:
    _object(value, {"work_ref"}, where)
    _shape_work_ref(value["work_ref"], where + ".work_ref")
    _semantic("read_input", value, where)
    return value


def _shape_candidate_read_input(value: Any, where: str) -> Any:
    _object(value, {"candidate_ref"}, where)
    _shape_candidate_ref(value["candidate_ref"], where + ".candidate_ref")
    _semantic("candidate_read_input", value, where)
    return value


def _shape_candidate_read_output(value: Any, where: str) -> Any:
    _object(value, {"summary", "candidate_ref", "descriptor", "author_closure"}, where)
    _shape_candidate_ref(value["candidate_ref"], where + ".candidate_ref")
    _shape_candidate(value["descriptor"], where + ".descriptor")
    _text(value["summary"], where + ".summary", 8000, minimum=0, nonblank=False)
    if value["author_closure"] is not None:
        _shape_author_closure(value["author_closure"], where + ".author_closure")
    _semantic("candidate_read_output", value, where)
    return value


def _shape_evidence_read_input(value: Any, where: str) -> Any:
    _object(value, {"evidence_ref"}, where)
    _shape_evidence_ref(value["evidence_ref"], where + ".evidence_ref")
    _semantic("evidence_read_input", value, where)
    return value


def _shape_evidence_read_output(value: Any, where: str) -> Any:
    _object(value, {"evidence_ref", "report", "spec"}, where)
    _shape_evidence_ref(value["evidence_ref"], where + ".evidence_ref")
    _shape_job_spec(value["spec"], where + ".spec")
    _shape_report(value["report"], where + ".report")
    _semantic("evidence_read_output", value, where)
    return value


def _shape_packet_read_input(value: Any, where: str) -> Any:
    _object(value, {"claim_id", "work_ref"}, where)
    _shape_work_ref(value["work_ref"], where + ".work_ref")
    _shape_id(value["claim_id"], where + ".claim_id")
    _semantic("packet_read_input", value, where)
    return value


def _shape_packet_read_output(value: Any, where: str) -> Any:
    _object(value, {"packet", "packet_sha256"}, where)
    _shape_sha256(value["packet_sha256"], where + ".packet_sha256")
    _shape_packet(value["packet"], where + ".packet")
    _semantic("packet_read_output", value, where)
    return value


def _shape_artifact_read_input(value: Any, where: str) -> Any:
    _object(value, {"max_bytes", "work_ref", "sha256", "offset"}, where)
    _shape_work_ref(value["work_ref"], where + ".work_ref")
    _shape_sha256(value["sha256"], where + ".sha256")
    _integer(value["offset"], where + ".offset", 0, 18446744073709551615)
    _integer(value["max_bytes"], where + ".max_bytes", 1, 262144)
    _semantic("artifact_read_input", value, where)
    return value


def _shape_artifact_read_output(value: Any, where: str) -> Any:
    _object(value, {"data_base64", "sha256", "eof", "offset"}, where)
    _shape_sha256(value["sha256"], where + ".sha256")
    _integer(value["offset"], where + ".offset", 0, 18446744073709551615)
    _text(
        value["data_base64"], where + ".data_base64", 349528, minimum=0, nonblank=False
    )
    _format(value["data_base64"], "base64", where + ".data_base64")
    _boolean(value["eof"], where + ".eof")
    _semantic("artifact_read_output", value, where)
    return value


def _shape_change_result(value: Any, where: str) -> Any:
    _object(
        value,
        {
            "check_report_ref",
            "closure_ref",
            "candidate_ref",
            "review_ref",
            "base_commit",
            "advisories",
        },
        where,
    )
    _shape_git_sha(value["base_commit"], where + ".base_commit")
    _shape_candidate_ref(value["candidate_ref"], where + ".candidate_ref")
    _shape_evidence_ref(value["check_report_ref"], where + ".check_report_ref")
    _shape_review_ref(value["review_ref"], where + ".review_ref")
    if value["closure_ref"] is not None:
        _shape_closure_ref(value["closure_ref"], where + ".closure_ref")
    require(
        isinstance(value["advisories"], list) and 0 <= len(value["advisories"]) <= 40,
        where + ".advisories",
        "array length",
    )
    _unique(value["advisories"], where + ".advisories")
    for index_67, item_67 in enumerate(value["advisories"]):
        _text(
            item_67,
            where + ".advisories" + f"[{index_67}]",
            68,
            minimum=1,
            nonblank=True,
        )
        _format(item_67, "finding-id", where + ".advisories" + f"[{index_67}]")
    _semantic("change_result", value, where)
    return value


def _shape_result_read_input(value: Any, where: str) -> Any:
    _object(value, {"accepted_result_ref"}, where)
    _shape_result_ref(value["accepted_result_ref"], where + ".accepted_result_ref")
    _semantic("result_read_input", value, where)
    return value


def _shape_result_read_output(value: Any, where: str) -> Any:
    _object(value, {"change_result", "text", "accepted_result_ref", "goal"}, where)
    _shape_result_ref(value["accepted_result_ref"], where + ".accepted_result_ref")
    _text(value["text"], where + ".text", 64000, minimum=1, nonblank=True)
    _text(value["goal"], where + ".goal", 8000, minimum=1, nonblank=True)
    _shape_change_result(value["change_result"], where + ".change_result")
    _semantic("result_read_output", value, where)
    return value


def _shape_work_view(value: Any, where: str) -> Any:
    _object(
        value,
        {
            "stages",
            "claims",
            "reason",
            "cleanup",
            "phase",
            "cancel_requested",
            "review",
            "plan_sha256",
            "rounds",
            "resume_step",
            "closure",
            "closure_manifest",
            "result_ref",
            "plan",
            "step",
            "revision",
            "work_ref",
        },
        where,
    )
    _shape_work_ref(value["work_ref"], where + ".work_ref")
    if value["closure_manifest"] is not None:
        _shape_closure_manifest(value["closure_manifest"], where + ".closure_manifest")
    _shape_revision(value["revision"], where + ".revision")
    _choice(
        value["phase"],
        (
            "queued",
            "active",
            "checking",
            "repairing",
            "blocked",
            "accepted",
            "failed",
            "cancelled",
        ),
        where + ".phase",
    )
    _choice(
        value["step"],
        (
            "baseline",
            "edit",
            "checks",
            "review",
            "repair",
            "proofs",
            "closure",
            "accept",
        ),
        where + ".step",
    )
    _boolean(value["cancel_requested"], where + ".cancel_requested")
    if value["reason"] is not None:
        _text(value["reason"], where + ".reason", 4000, minimum=1, nonblank=True)
    if value["resume_step"] is not None:
        _choice(
            value["resume_step"],
            (
                "baseline",
                "edit",
                "checks",
                "review",
                "repair",
                "proofs",
                "closure",
                "accept",
            ),
            where + ".resume_step",
        )
    if value["plan"] is not None:
        _shape_plan(value["plan"], where + ".plan")
    if value["plan_sha256"] is not None:
        _shape_sha256(value["plan_sha256"], where + ".plan_sha256")
    require(
        isinstance(value["rounds"], list) and 0 <= len(value["rounds"]) <= 2,
        where + ".rounds",
        "array length",
    )
    for index_68, item_68 in enumerate(value["rounds"]):
        _object(
            item_68,
            {
                "round_id",
                "input_candidate_ref",
                "candidate_ref",
                "editor_stage_id",
                "round_no",
            },
            where + ".rounds" + f"[{index_68}]",
        )
        _shape_id(
            item_68["round_id"], where + ".rounds" + f"[{index_68}]" + ".round_id"
        )
        _integer(
            item_68["round_no"], where + ".rounds" + f"[{index_68}]" + ".round_no", 1, 2
        )
        if item_68["input_candidate_ref"] is not None:
            _shape_candidate_ref(
                item_68["input_candidate_ref"],
                where + ".rounds" + f"[{index_68}]" + ".input_candidate_ref",
            )
        _shape_id(
            item_68["editor_stage_id"],
            where + ".rounds" + f"[{index_68}]" + ".editor_stage_id",
        )
        if item_68["candidate_ref"] is not None:
            _shape_candidate_ref(
                item_68["candidate_ref"],
                where + ".rounds" + f"[{index_68}]" + ".candidate_ref",
            )
    require(
        isinstance(value["stages"], list) and 0 <= len(value["stages"]) <= 68,
        where + ".stages",
        "array length",
    )
    for index_69, item_69 in enumerate(value["stages"]):
        _object(
            item_69,
            {
                "step",
                "job_ref",
                "stage_id",
                "spec_sha256",
                "round_id",
                "snapshot",
                "spec",
            },
            where + ".stages" + f"[{index_69}]",
        )
        _shape_id(
            item_69["stage_id"], where + ".stages" + f"[{index_69}]" + ".stage_id"
        )
        _choice(
            item_69["step"],
            (
                "baseline",
                "edit",
                "candidate_checks",
                "repair",
                "probe_bad",
                "probe_good",
            ),
            where + ".stages" + f"[{index_69}]" + ".step",
        )
        if item_69["round_id"] is not None:
            _shape_id(
                item_69["round_id"], where + ".stages" + f"[{index_69}]" + ".round_id"
            )
        _shape_job_spec(item_69["spec"], where + ".stages" + f"[{index_69}]" + ".spec")
        _shape_sha256(
            item_69["spec_sha256"], where + ".stages" + f"[{index_69}]" + ".spec_sha256"
        )
        if item_69["job_ref"] is not None:
            _shape_job_ref(
                item_69["job_ref"], where + ".stages" + f"[{index_69}]" + ".job_ref"
            )
        if item_69["snapshot"] is not None:
            _shape_execution_snapshot(
                item_69["snapshot"], where + ".stages" + f"[{index_69}]" + ".snapshot"
            )
    require(
        isinstance(value["claims"], list) and 0 <= len(value["claims"]) <= 2,
        where + ".claims",
        "array length",
    )
    for index_70, item_70 in enumerate(value["claims"]):
        _object(
            item_70,
            {"claim_id", "kind", "packet_sha256", "state", "subject_sha256"},
            where + ".claims" + f"[{index_70}]",
        )
        _shape_id(
            item_70["claim_id"], where + ".claims" + f"[{index_70}]" + ".claim_id"
        )
        _choice(
            item_70["kind"],
            ("review", "closure"),
            where + ".claims" + f"[{index_70}]" + ".kind",
        )
        _choice(
            item_70["state"],
            ("active", "interrupted", "finished"),
            where + ".claims" + f"[{index_70}]" + ".state",
        )
        _shape_sha256(
            item_70["subject_sha256"],
            where + ".claims" + f"[{index_70}]" + ".subject_sha256",
        )
        if item_70["packet_sha256"] is not None:
            _shape_sha256(
                item_70["packet_sha256"],
                where + ".claims" + f"[{index_70}]" + ".packet_sha256",
            )
    if value["review"] is not None:
        _shape_review(value["review"], where + ".review")
    if value["closure"] is not None:
        _shape_closure(value["closure"], where + ".closure")
    if value["result_ref"] is not None:
        _shape_result_ref(value["result_ref"], where + ".result_ref")
    require(
        isinstance(value["cleanup"], list) and 0 <= len(value["cleanup"]) <= 68,
        where + ".cleanup",
        "array length",
    )
    for index_71, item_71 in enumerate(value["cleanup"]):
        _object(
            item_71,
            {"status", "receipt", "stage_id", "error"},
            where + ".cleanup" + f"[{index_71}]",
        )
        _shape_id(
            item_71["stage_id"], where + ".cleanup" + f"[{index_71}]" + ".stage_id"
        )
        _choice(
            item_71["status"],
            ("pending", "known", "unknown"),
            where + ".cleanup" + f"[{index_71}]" + ".status",
        )
        if item_71["receipt"] is not None:
            _shape_execution_release_output(
                item_71["receipt"], where + ".cleanup" + f"[{index_71}]" + ".receipt"
            )
        if item_71["error"] is not None:
            _text(
                item_71["error"],
                where + ".cleanup" + f"[{index_71}]" + ".error",
                4000,
                minimum=1,
                nonblank=True,
            )
    _semantic("work_view", value, where)
    return value


def _shape_ready_input(value: Any, where: str) -> Any:
    _object(value, {"limit", "after_id"}, where)
    if value["after_id"] is not None:
        _shape_id(value["after_id"], where + ".after_id")
    _integer(value["limit"], where + ".limit", 1, 100)
    _semantic("ready_input", value, where)
    return value


def _shape_ready_output(value: Any, where: str) -> Any:
    _object(value, {"items", "next_after_id"}, where)
    require(
        isinstance(value["items"], list) and 0 <= len(value["items"]) <= 100,
        where + ".items",
        "array length",
    )
    for index_72, item_72 in enumerate(value["items"]):
        _shape_work_ref(item_72, where + ".items" + f"[{index_72}]")
    if value["next_after_id"] is not None:
        _shape_id(value["next_after_id"], where + ".next_after_id")
    _semantic("ready_output", value, where)
    return value


def _shape_apply_input(value: Any, where: str) -> Any:
    _object(value, {"expected_revision", "work_ref", "action_id", "change"}, where)
    _shape_work_ref(value["work_ref"], where + ".work_ref")
    _text(value["action_id"], where + ".action_id", 128, minimum=1, nonblank=True)
    _shape_revision(value["expected_revision"], where + ".expected_revision")
    _variant(
        value["change"],
        where + ".change",
        (
            _variant_73,
            _variant_74,
            _variant_75,
            _variant_76,
            _variant_77,
            _variant_78,
            _variant_79,
            _variant_82,
            _variant_83,
            _variant_84,
            _variant_85,
            _variant_86,
            _variant_87,
        ),
    )
    _semantic("apply_input", value, where)
    return value


def _shape_control_input(value: Any, where: str) -> Any:
    _object(value, {"expected_revision", "work_ref", "request_id"}, where)
    _shape_work_ref(value["work_ref"], where + ".work_ref")
    _text(value["request_id"], where + ".request_id", 128, minimum=1, nonblank=True)
    _shape_revision(value["expected_revision"], where + ".expected_revision")
    _semantic("control_input", value, where)
    return value


def _shape_action_receipt(value: Any, where: str) -> Any:
    _object(
        value,
        {"result", "resource_revision", "changed", "before_revision", "action_id"},
        where,
    )
    _text(value["action_id"], where + ".action_id", 128, minimum=1, nonblank=True)
    _shape_revision(value["before_revision"], where + ".before_revision")
    _shape_revision(value["resource_revision"], where + ".resource_revision")
    _boolean(value["changed"], where + ".changed")
    _shape_work_view(value["result"], where + ".result")
    _semantic("action_receipt", value, where)
    return value


def _shape_verification_packet_input(value: Any, where: str) -> Any:
    _object(value, {"claim_id", "work_ref"}, where)
    _shape_work_ref(value["work_ref"], where + ".work_ref")
    _shape_id(value["claim_id"], where + ".claim_id")
    _semantic("verification_packet_input", value, where)
    return value


def _shape_verification_review_input(value: Any, where: str) -> Any:
    _object(value, {"claim_id", "work_ref", "candidate_ref"}, where)
    _shape_work_ref(value["work_ref"], where + ".work_ref")
    _shape_id(value["claim_id"], where + ".claim_id")
    _shape_candidate_ref(value["candidate_ref"], where + ".candidate_ref")
    _semantic("verification_review_input", value, where)
    return value


def _shape_verification_review_output(value: Any, where: str) -> Any:
    _object(value, {"packet", "review"}, where)
    _shape_packet(value["packet"], where + ".packet")
    _shape_review(value["review"], where + ".review")
    _semantic("verification_review_output", value, where)
    return value


def _shape_verification_closure_input(value: Any, where: str) -> Any:
    _object(
        value,
        {"claim_id", "manifest", "to_candidate_ref", "work_ref", "review_ref"},
        where,
    )
    _shape_work_ref(value["work_ref"], where + ".work_ref")
    _shape_id(value["claim_id"], where + ".claim_id")
    _shape_review_ref(value["review_ref"], where + ".review_ref")
    _shape_candidate_ref(value["to_candidate_ref"], where + ".to_candidate_ref")
    _shape_closure_manifest(value["manifest"], where + ".manifest")
    _semantic("verification_closure_input", value, where)
    return value


def _shape_verification_closure_output(value: Any, where: str) -> Any:
    _object(value, {"closure", "packet"}, where)
    _shape_packet(value["packet"], where + ".packet")
    _shape_closure(value["closure"], where + ".closure")
    _semantic("verification_closure_output", value, where)
    return value


def _shape_revision(value: Any, where: str) -> Any:
    _text(value, where, 21, minimum=2, nonblank=True)
    _format(value, "work-revision", where)
    _semantic("revision", value, where)
    return value


def _shape_admission_read_input(value: Any, where: str) -> Any:
    _object(value, {"work_ref"}, where)
    _shape_work_ref(value["work_ref"], where + ".work_ref")
    _semantic("admission_read_input", value, where)
    return value


def _shape_admission_read_output(value: Any, where: str) -> Any:
    _object(value, {"input", "admission"}, where)
    _shape_admission(value["admission"], where + ".admission")
    _shape_accept_input(value["input"], where + ".input")
    _semantic("admission_read_output", value, where)
    return value
