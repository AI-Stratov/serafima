import copy
import hashlib

import pytest
from serafima_plugin_api import ConfigError, ServiceError
from serafima_plugin_api.context import canonical_json
from serafima_plugin_sdk import (
    OrchestrationClient,
    VerificationClient,
    WorkControlClient,
)
from serafima_plugin_sdk.contracts import verification as v
from serafima_plugin_sdk.contracts import work_control as w

from pe_examples import (
    HASHES,
    VECTORS,
    WORK_REF,
    admission_input,
    attempt,
    candidate_ref,
    cleanup,
    snapshot,
    vector,
    verification,
    work_view,
)


@pytest.mark.parametrize(
    "validator,value",
    [
        (v.validate_repo_report_plan, vector("plan")),
        (v.validate_candidate, vector("candidate")),
        (v.validate_candidate_ref, candidate_ref()),
        (v.validate_verification, verification()),
        (w.validate_work_view, work_view()),
        (w.validate_attempt_view, attempt()),
        (w.validate_cleanup_view, cleanup()),
    ],
)
def test_closed_production_shapes(validator, value):
    before = copy.deepcopy(value)
    assert validator(value, "value") == before
    assert value == before
    with pytest.raises(ConfigError):
        validator({**value, "unexpected": None}, "value")
    for field in value:
        changed = copy.deepcopy(value)
        del changed[field]
        with pytest.raises(ConfigError):
            validator(changed, "value")


def test_verification_classes_do_not_require_fake_semantic_evidence():
    result = verification()
    v.validate_verification(result, "verification")
    result["criteria"][0].update(status="fail", evidence=[])
    for criterion in result["criteria"][1:]:
        criterion.update(status="unknown", evidence=None)
    result.update(verdict="revise", feedback="Исправить цитату")
    v.validate_verification(result, "verification")
    result["criteria"][0]["status"] = "unknown"
    result.update(verdict="unknown", feedback="Источник недоступен")
    v.validate_verification(result, "verification")


@pytest.mark.parametrize(
    "fault",
    [
        "verdict",
        "duplicate",
        "empty_citations",
        "missing_semantic",
        "foreign_call",
        "missing_feedback",
        "artifact_extra",
    ],
)
def test_verification_rejects_unproved_or_inconsistent_decisions(fault):
    result = verification()
    if fault == "verdict":
        result["verdict"] = "revise"
    elif fault == "duplicate":
        result["criteria"][1]["id"] = "citations_exact"
    elif fault == "empty_citations":
        result["criteria"][0]["evidence"] = []
    elif fault == "missing_semantic":
        result["criteria"][1]["evidence"] = None
    elif fault == "foreign_call":
        result["criteria"][2]["evidence"]["review_call_ref"]["call_id"] = "another"
    elif fault == "missing_feedback":
        result["criteria"][1]["status"] = "unknown"
        result["verdict"] = "unknown"
    else:
        result["verifier_artifact"]["source_path"] = "/tmp"
    with pytest.raises(ConfigError):
        v.validate_verification(result, "verification")


def test_candidate_hash_and_verification_source_are_independently_checked():
    candidate = vector("candidate")
    candidate["text"] += "подмена"
    with pytest.raises(ConfigError):
        v.validate_candidate(candidate, "candidate")
    payload = {
        "plan": vector("plan"),
        "candidate_ref": candidate_ref(),
        "candidate": vector("candidate"),
    }
    v.validate_verification_input(payload, "input")
    payload["candidate_ref"]["sha256"] = "0" * 64
    with pytest.raises(ConfigError):
        v.validate_verification_input(payload, "input")
    payload["candidate_ref"] = candidate_ref()
    payload["plan"]["commit_sha"] = "b" * 40
    with pytest.raises(ConfigError):
        v.validate_verification_input(payload, "input")


def test_citation_ranges_and_frozen_exact_bytes():
    evidence = verification()["criteria"][0]["evidence"][0]
    v.validate_citation_evidence({**evidence, "start": 1, "end": 80}, "citation")
    for over in [
        {"end": 81},
        {"start": True},
        {"path": "../README.md"},
        {"path": "/README.md"},
        {"path": "a//b"},
        {"path": "a\0b"},
    ]:
        with pytest.raises(ConfigError):
            v.validate_citation_evidence({**evidence, **over}, "citation")
    for item in VECTORS["citation_vectors"]:
        blob = bytes.fromhex(item["blob_utf8_hex"])
        starts = [
            0,
            *[
                index + 1
                for index, byte in enumerate(blob)
                if byte == 10 and index + 1 < len(blob)
            ],
        ]
        begin = starts[item["start"] - 1]
        finish = starts[item["end"]] if item["end"] < len(starts) else len(blob)
        excerpt = blob[begin:finish]
        assert excerpt.hex() == item["excerpt_utf8_hex"]
        assert hashlib.sha256(blob).hexdigest() == item["blob_sha256"]
        assert hashlib.sha256(excerpt).hexdigest() == item["excerpt_sha256"]


@pytest.mark.asyncio
async def test_verification_client_binds_candidate_and_plan():
    payload = {
        "plan": vector("plan"),
        "candidate_ref": candidate_ref(),
        "candidate": vector("candidate"),
    }

    async def valid(value, context):
        assert value == payload
        return verification()

    assert (await VerificationClient(valid).repo_report(payload))["verdict"] == "accept"

    async def foreign(value, context):
        result = verification()
        result["plan_sha256"] = "0" * 64
        return result

    with pytest.raises(ServiceError) as exc:
        await VerificationClient(foreign).repo_report(payload)
    assert exc.value.code == "verification_protocol_error"


def changes():
    reason = {"code": "unavailable", "message": "Сервис недоступен", "details": None}
    return [
        {"kind": "prepare", "plan": vector("plan")},
        {
            "kind": "allocate",
            "attempt_id": "attempt_1",
            "attempt_no": 1,
            "spec": vector("spec"),
        },
        {
            "kind": "observe",
            "attempt_id": "attempt_1",
            "job_ref": snapshot()["job_ref"],
            "snapshot": snapshot(),
        },
        {"kind": "candidate", "attempt_id": "attempt_1", "report": vector("report")},
        {"kind": "begin_review", "attempt_id": "attempt_1", "review_id": "review_1"},
        {
            "kind": "finish_review",
            "review_id": "review_1",
            "verification": verification(),
        },
        {"kind": "abandon_review", "review_id": "review_1", "reason": reason},
        {"kind": "finish_cancel"},
        {"kind": "block", "reason": reason, "resume_phase": "active"},
        {"kind": "fail", "reason": reason},
    ]


@pytest.mark.parametrize("change", changes(), ids=lambda item: item["kind"])
def test_change_union_has_exact_fields(change):
    w.validate_work_change(change, "change")
    with pytest.raises(ConfigError):
        w.validate_work_change({**change, "extra": True}, "change")
    for field in change:
        changed = copy.deepcopy(change)
        del changed[field]
        with pytest.raises(ConfigError):
            w.validate_work_change(changed, "change")


def test_work_view_preserves_spec_hash_and_blocked_reason():
    view = work_view()
    view.update(
        plan=vector("plan"),
        plan_sha256=HASHES["plan"]["sha256"],
        attempts=[attempt()],
        cleanup=[cleanup()],
        phase="checking",
    )
    w.validate_work_view(view, "view")
    view["attempts"][0]["spec_sha256"] = "0" * 64
    with pytest.raises(ConfigError):
        w.validate_work_view(view, "view")
    view = work_view()
    view["phase"] = "blocked"
    with pytest.raises(ConfigError):
        w.validate_work_view(view, "view")
    view.update(
        reason={"code": "unavailable", "message": "Нет источника", "details": None},
        resume_phase="active",
    )
    w.validate_work_view(view, "view")


def test_admission_reader_is_exact_at_v1_and_checks_immutable_input():
    payload = admission_input()
    output = {"admission": work_view()["admission"], "input": payload}
    w.validate_work_admission_read_output(output, "output")
    output["input"]["snapshot"]["goal"] += "new"
    with pytest.raises(ConfigError):
        w.validate_work_admission_read_output(output, "output")
    output = {"admission": work_view()["admission"], "input": admission_input()}
    del output["input"]["assistant_return"]
    with pytest.raises(ConfigError):
        w.validate_work_admission_read_output(output, "output")


def test_work_action_ids_are_128_scalars_not_wire_ids():
    payload = {
        "work_ref": dict(WORK_REF),
        "action_id": "Р" * 128,
        "expected_revision": "w1",
        "change": {"kind": "finish_cancel"},
    }
    w.validate_work_apply_input(payload, "input")
    payload["action_id"] += "Р"
    with pytest.raises(ConfigError):
        w.validate_work_apply_input(payload, "input")
    for revision in ["w0", "w01", "w-1", "1", True]:
        with pytest.raises(ConfigError):
            w.validate_work_revision(revision, "revision")
    expected = hashlib.sha256(
        canonical_json(
            {
                "work_ref": dict(WORK_REF),
                "step": "observe",
                "subject_id": "attempt_1",
                "expected_revision": "w1",
            }
        ).encode()
    ).hexdigest()
    assert (
        w.orchestration_action_id(dict(WORK_REF), "observe", "attempt_1", "w1")
        == expected
    )


@pytest.mark.asyncio
async def test_work_clients_correlate_receipts_and_readers():
    payload = {
        "work_ref": dict(WORK_REF),
        "request_id": "Wake №1",
        "expected_revision": "w1",
    }
    receipt = {
        "action_id": payload["request_id"],
        "before_revision": "w1",
        "resource_revision": "w1",
        "changed": False,
        "result": work_view(),
    }

    async def valid(value, context):
        return copy.deepcopy(receipt)

    assert await WorkControlClient(valid).wake(payload) == receipt

    async def wrong(value, context):
        return {**receipt, "action_id": "different"}

    with pytest.raises(ServiceError) as exc:
        await WorkControlClient(wrong).cancel(payload)
    assert exc.value.code == "work_protocol_error"

    async def wrong_work(value, context):
        result = work_view()
        result["work_ref"]["work_id"] = "work_2"
        result["admission"]["work_ref"]["work_id"] = "work_2"
        return result

    with pytest.raises(ServiceError):
        await WorkControlClient(wrong_work).read({"work_ref": dict(WORK_REF)})

    async def advance(value, context):
        return {
            "work_ref": dict(WORK_REF),
            "resource_revision": "w1",
            "phase": "queued",
        }

    assert (await OrchestrationClient(advance).advance({"work_ref": dict(WORK_REF)}))[
        "phase"
    ] == "queued"


@pytest.mark.asyncio
async def test_ready_cursor_and_limit_are_bound_to_request():
    async def ready(value, context):
        return {"items": [dict(WORK_REF)], "next_after_id": "work_1"}

    assert (await WorkControlClient(ready).ready({"after_id": None, "limit": 1}))[
        "items"
    ] == [WORK_REF]
    with pytest.raises(ServiceError):
        await WorkControlClient(ready).ready({"after_id": "work_1", "limit": 1})
    with pytest.raises(ConfigError):
        w.validate_work_ready_input({"after_id": None, "limit": True}, "input")
