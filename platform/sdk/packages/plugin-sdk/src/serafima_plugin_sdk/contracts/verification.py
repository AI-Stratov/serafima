from __future__ import annotations

from typing import TypedDict, cast

from serafima_plugin_api import ConfigError
from serafima_plugin_api.context import JsonObject

from .delivery import validate_intent_sha256
from .execution import (
    EXECUTION_RECIPE,
    JSON_INT_MAX,
    _choice,
    _integer,
    _object,
    _text,
    execution_sha256,
    report_sha256,
    validate_execution_source,
    validate_job_ref,
)
from .assistant_sc import _id
from .work import validate_work_ref

REPO_REPORT_CRITERIA = ("citations_exact", "answers_goal", "limitations_stated")
CRITERION_STATUSES = ("pass", "fail", "unknown")
CITATION_MAX_COUNT = 32
CITATION_MAX_LINES = 80
SOURCE_FILE_MAX_BYTES = 512 * 1024
SOURCE_EXCERPT_MAX_CHARS = 24000


class CandidateRef(TypedDict):
    work_ref: JsonObject
    attempt_id: str
    sha256: str


class Candidate(TypedDict):
    attempt_id: str
    spec_sha256: str
    job_ref: JsonObject
    runner_report_sha256: str
    text: str
    source: JsonObject


class RepoReportPlan(TypedDict):
    recipe: str
    recipe_sha256: str
    goal: str
    context_text: str
    repository_id: str
    commit_sha: str
    max_attempts: int
    criteria: list[str]


class Verification(TypedDict):
    candidate_ref: CandidateRef
    plan_sha256: str
    verifier_artifact: JsonObject
    criteria: list[JsonObject]
    verdict: str
    feedback: str


def validate_repo_report_plan(value: object, where: str) -> JsonObject:
    plan = _object(
        value,
        {
            "recipe",
            "recipe_sha256",
            "goal",
            "context_text",
            "repository_id",
            "commit_sha",
            "max_attempts",
            "criteria",
        },
        where,
    )
    _choice(plan["recipe"], (EXECUTION_RECIPE,), f"{where}.recipe")
    validate_intent_sha256(plan["recipe_sha256"], f"{where}.recipe_sha256")
    _text(plan["goal"], f"{where}.goal", 8000, minimum=1, nonblank=True)
    _text(plan["context_text"], f"{where}.context_text", 16000)
    validate_execution_source(
        {"repository_id": plan["repository_id"], "commit_sha": plan["commit_sha"]},
        where,
    )
    _integer(plan["max_attempts"], f"{where}.max_attempts", 2, 2)
    if plan["criteria"] != list(REPO_REPORT_CRITERIA):
        raise ConfigError(f"{where}.criteria не соответствует repo-report.v0")
    return plan


def plan_sha256(plan: object) -> str:
    return execution_sha256(validate_repo_report_plan(plan, "plan"))


def validate_candidate_ref(value: object, where: str) -> JsonObject:
    ref = _object(value, {"work_ref", "attempt_id", "sha256"}, where)
    validate_work_ref(ref["work_ref"], f"{where}.work_ref")
    _id(ref["attempt_id"], f"{where}.attempt_id")
    validate_intent_sha256(ref["sha256"], f"{where}.sha256")
    return ref


def validate_candidate(value: object, where: str) -> JsonObject:
    candidate = _object(
        value,
        {
            "attempt_id",
            "spec_sha256",
            "job_ref",
            "runner_report_sha256",
            "text",
            "source",
        },
        where,
    )
    _id(candidate["attempt_id"], f"{where}.attempt_id")
    validate_intent_sha256(candidate["spec_sha256"], f"{where}.spec_sha256")
    job = validate_job_ref(candidate["job_ref"], f"{where}.job_ref")
    if cast(JsonObject, job["key"])["job_id"] != candidate["attempt_id"]:
        raise ConfigError(f"{where}.attempt_id не совпадает с job_ref.key.job_id")
    _text(candidate["text"], f"{where}.text", 64000, minimum=1, nonblank=True)
    validate_execution_source(candidate["source"], f"{where}.source")
    if candidate["runner_report_sha256"] != report_sha256(
        {"outcome": "done", "text": candidate["text"], "source": candidate["source"]}
    ):
        raise ConfigError(f"{where}.runner_report_sha256 не совпадает с done Report")
    return candidate


def candidate_sha256(candidate: object) -> str:
    return execution_sha256(validate_candidate(candidate, "candidate"))


def validate_candidate_pair(ref: object, candidate: object, where: str) -> None:
    parsed_ref = validate_candidate_ref(ref, f"{where}.candidate_ref")
    parsed_candidate = validate_candidate(candidate, f"{where}.candidate")
    if parsed_ref["attempt_id"] != parsed_candidate["attempt_id"] or parsed_ref[
        "sha256"
    ] != candidate_sha256(parsed_candidate):
        raise ConfigError(f"{where}: CandidateRef не соответствует Candidate")


def validate_citation_evidence(value: object, where: str) -> JsonObject:
    evidence = _object(
        value, {"path", "start", "end", "blob_sha256", "excerpt_sha256"}, where
    )
    path = _nonempty(evidence["path"], f"{where}.path")
    if (
        path.startswith("/")
        or "\0" in path
        or any(part in ("", ".", "..") for part in path.split("/"))
    ):
        raise ConfigError(f"{where}.path должен быть относительным POSIX path")
    start = _integer(evidence["start"], f"{where}.start", 1, JSON_INT_MAX)
    end = _integer(evidence["end"], f"{where}.end", 1, JSON_INT_MAX)
    if not start <= end < start + CITATION_MAX_LINES:
        raise ConfigError(f"{where}: диапазон цитаты должен содержать 1..80 строк")
    for field in ("blob_sha256", "excerpt_sha256"):
        validate_intent_sha256(evidence[field], f"{where}.{field}")
    return evidence


def _nonempty(value: object, where: str) -> str:
    return _text(
        value,
        where,
        len(value) if isinstance(value, str) else 0,
        minimum=1,
        nonblank=True,
    )


def validate_semantic_evidence(value: object, where: str) -> JsonObject:
    evidence = _object(value, {"review_call_ref", "explanation"}, where)
    ref = _object(
        evidence["review_call_ref"], {"run_id", "call_id"}, f"{where}.review_call_ref"
    )
    for field in ("run_id", "call_id"):
        _nonempty(ref[field], f"{where}.review_call_ref.{field}")
    _text(
        evidence["explanation"], f"{where}.explanation", 4000, minimum=1, nonblank=True
    )
    return evidence


def validate_verifier_artifact(value: object, where: str) -> JsonObject:
    artifact = _object(value, {"package", "version", "code_sha256"}, where)
    _nonempty(artifact["package"], f"{where}.package")
    _nonempty(artifact["version"], f"{where}.version")
    validate_intent_sha256(artifact["code_sha256"], f"{where}.code_sha256")
    return artifact


def validate_verification(value: object, where: str) -> JsonObject:
    verification = _object(
        value,
        {
            "candidate_ref",
            "plan_sha256",
            "verifier_artifact",
            "criteria",
            "verdict",
            "feedback",
        },
        where,
    )
    validate_candidate_ref(verification["candidate_ref"], f"{where}.candidate_ref")
    validate_intent_sha256(verification["plan_sha256"], f"{where}.plan_sha256")
    validate_verifier_artifact(
        verification["verifier_artifact"], f"{where}.verifier_artifact"
    )
    criteria = verification["criteria"]
    if not isinstance(criteria, list) or len(criteria) != 3:
        raise ConfigError(f"{where}.criteria должен содержать ровно три критерия")
    by_id: dict[str, JsonObject] = {}
    refs: list[JsonObject] = []
    for index, item in enumerate(criteria):
        criterion = _object(
            item, {"id", "status", "evidence"}, f"{where}.criteria[{index}]"
        )
        name = _choice(
            criterion["id"], REPO_REPORT_CRITERIA, f"{where}.criteria[{index}].id"
        )
        if name in by_id:
            raise ConfigError(f"{where}.criteria содержит повторный id")
        status = _choice(
            criterion["status"], CRITERION_STATUSES, f"{where}.criteria[{index}].status"
        )
        evidence = criterion["evidence"]
        if name == "citations_exact":
            if (
                not isinstance(evidence, list)
                or not (1 if status == "pass" else 0)
                <= len(evidence)
                <= CITATION_MAX_COUNT
            ):
                raise ConfigError(
                    f"{where}: citations evidence должен содержать 0..32 записи, pass не пуст"
                )
            for number, citation in enumerate(evidence):
                validate_citation_evidence(
                    citation, f"{where}.criteria[{index}].evidence[{number}]"
                )
        elif evidence is not None:
            parsed = validate_semantic_evidence(
                evidence, f"{where}.criteria[{index}].evidence"
            )
            refs.append(cast(JsonObject, parsed["review_call_ref"]))
        elif status != "unknown":
            raise ConfigError(f"{where}: semantic pass/fail требует evidence")
        by_id[name] = criterion
    if refs and any(ref != refs[0] for ref in refs):
        raise ConfigError(
            f"{where}: semantic evidence должны ссылаться на один review call"
        )
    if by_id["citations_exact"]["status"] != "pass" and any(
        by_id[name]["status"] != "unknown" or by_id[name]["evidence"] is not None
        for name in REPO_REPORT_CRITERIA[1:]
    ):
        raise ConfigError(
            f"{where}: semantic call допустим только после exact citations"
        )
    statuses = [criterion["status"] for criterion in by_id.values()]
    expected = (
        "accept"
        if all(status == "pass" for status in statuses)
        else "revise" if "fail" in statuses else "unknown"
    )
    if verification["verdict"] != expected:
        raise ConfigError(f"{where}.verdict не соответствует criteria")
    _text(
        verification["feedback"],
        f"{where}.feedback",
        4000,
        nonblank=expected != "accept",
    )
    return verification


def validate_verification_input(value: object, where: str) -> JsonObject:
    payload = _object(value, {"plan", "candidate_ref", "candidate"}, where)
    plan = validate_repo_report_plan(payload["plan"], f"{where}.plan")
    validate_candidate_pair(payload["candidate_ref"], payload["candidate"], where)
    candidate = cast(JsonObject, payload["candidate"])
    if candidate["source"] != {
        "repository_id": plan["repository_id"],
        "commit_sha": plan["commit_sha"],
    }:
        raise ConfigError(f"{where}: candidate.source не соответствует Plan")
    return payload
