import copy
import hashlib
import json
from pathlib import Path

from serafima_plugin_api.context import canonical_json

VECTORS = json.loads(
    (Path(__file__).parent / "fixtures/production-report-vectors.json").read_text()
)
HASHES = {item["id"]: item for item in VECTORS["hash_vectors"]}
WORK_REF = {"provider_instance_id": "work_a", "work_id": "work_1"}


def vector(name):
    return copy.deepcopy(HASHES[name]["preimage"])


def candidate_ref():
    return {
        "work_ref": dict(WORK_REF),
        "attempt_id": "attempt_1",
        "sha256": HASHES["candidate"]["sha256"],
    }


def snapshot():
    return {
        "job_ref": vector("candidate")["job_ref"],
        "seq": 3,
        "state": "reported",
        "cancel_requested": False,
        "report": vector("report"),
        "report_sha256": HASHES["report"]["sha256"],
        "report_acked": False,
        "cleanup": "not_requested",
    }


def verification():
    semantic = {
        "review_call_ref": {"run_id": "run-1", "call_id": "verify-1"},
        "explanation": "Ответ подтверждён исходником.",
    }
    return {
        "candidate_ref": candidate_ref(),
        "plan_sha256": HASHES["plan"]["sha256"],
        "verifier_artifact": {
            "package": "serafima-verify-repo",
            "version": "0.1.0",
            "code_sha256": "d" * 64,
        },
        "criteria": [
            {
                "id": "citations_exact",
                "status": "pass",
                "evidence": [
                    {
                        "path": "README.md",
                        "start": 1,
                        "end": 2,
                        "blob_sha256": VECTORS["citation_vectors"][0]["blob_sha256"],
                        "excerpt_sha256": VECTORS["citation_vectors"][0][
                            "excerpt_sha256"
                        ],
                    }
                ],
            },
            {
                "id": "answers_goal",
                "status": "pass",
                "evidence": copy.deepcopy(semantic),
            },
            {
                "id": "limitations_stated",
                "status": "pass",
                "evidence": copy.deepcopy(semantic),
            },
        ],
        "verdict": "accept",
        "feedback": "",
    }


def admission_input():
    plan = vector("plan")
    return {
        "key": {"issuer_instance_id": "headless", "launch_id": "e" * 64},
        "snapshot": {
            "launch_id": "e" * 64,
            "origin": None,
            "goal": plan["goal"],
            "context_snapshot": {
                "project_ref": None,
                "project_resource_revision": None,
                "context_text": plan["context_text"],
                "resource_refs": [{"uri": "repo://repo_a", "revision": "a" * 40}],
            },
            "result_target": None,
        },
        "assistant_return": None,
    }


def work_view():
    payload = admission_input()
    return {
        "work_ref": dict(WORK_REF),
        "admission": {
            "key": payload["key"],
            "work_ref": dict(WORK_REF),
            "intent_sha256": hashlib.sha256(
                canonical_json(payload).encode("utf-8")
            ).hexdigest(),
        },
        "phase": "queued",
        "resource_revision": "w1",
        "cancel_requested": False,
        "reason": None,
        "resume_phase": None,
        "plan": None,
        "plan_sha256": None,
        "attempts": [],
        "reviews": [],
        "accepted_result_ref": None,
        "workspace_return": {"status": "none", "receipt": None, "error": None},
        "cleanup": [],
    }


def attempt():
    return {
        "attempt_id": "attempt_1",
        "attempt_no": 1,
        "spec": vector("spec"),
        "spec_sha256": HASHES["spec"]["sha256"],
        "previous_candidate_ref": None,
        "execution_state": "terminal",
        "job_ref": vector("candidate")["job_ref"],
        "snapshot": snapshot(),
        "candidate_ref": candidate_ref(),
    }


def cleanup():
    return {
        "attempt_id": "attempt_1",
        "status": "pending",
        "job_ref": vector("candidate")["job_ref"],
        "report_sha256": HASHES["report"]["sha256"],
        "receipt": None,
        "error": None,
    }
