from __future__ import annotations

import base64
import binascii
import hashlib
import re
from typing import Any, cast

from serafima_plugin_api import ConfigError, JsonObject

from .execution import canonical_execution_bytes, execution_sha256

FIXED_CRITERIA = {
    "scope_exact",
    "checks_complete",
    "change_explained",
    "change_correct",
}
UNITTEST_ARGV = ["/usr/bin/python3", "-m", "unittest"]


def require(condition: bool, where: str, reason: str) -> None:
    if not condition:
        raise ConfigError(f"{where}: {reason}")


def _format(value: str, kind: str, where: str) -> None:
    patterns = {
        "id": r"[a-z0-9][a-z0-9_-]{0,63}",
        "sha256": r"[0-9a-f]{64}",
        "git-sha": r"(?:[0-9a-f]{40}|[0-9a-f]{64})",
        "image-digest": r"sha256:[0-9a-f]{64}",
        "repo-uri": r"repo://[a-z0-9][a-z0-9_-]{0,63}",
        "env-key": r"[A-Z_][A-Z0-9_]{0,127}",
        "registry": r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?(?::[0-9]{1,5})?",
        "finding-id": r"(?:R[1-8]|C:[a-z0-9][a-z0-9_-]{0,63})",
        "criterion-id": r"(?:task:[a-z0-9][a-z0-9_-]{0,63}|guarantee:[a-z0-9][a-z0-9_-]{0,63}|scope_exact|checks_complete|change_explained|change_correct)",
    }
    if kind in patterns:
        require(re.fullmatch(patterns[kind], value) is not None, where, kind)
    elif kind == "work-revision":
        require(
            re.fullmatch(r"w[1-9][0-9]*", value) is not None
            and int(value[1:]) <= 2**64 - 1,
            where,
            "work revision wN required",
        )
    elif kind in ("path", "cwd"):
        if kind == "cwd" and value == ".":
            return
        require(
            not value.startswith("/")
            and not any(char in value for char in "\0\\*?[]")
            and all(part not in ("", ".", "..", ".git") for part in value.split("/")),
            where,
            "relative ordinary POSIX path required",
        )
    elif kind == "base64":
        try:
            decoded = base64.b64decode(value, validate=True)
        except (ValueError, binascii.Error) as exc:
            raise ConfigError(f"{where}: invalid base64") from exc
        require(
            base64.b64encode(decoded).decode("ascii") == value
            and len(decoded) <= 262144,
            where,
            "noncanonical or oversized chunk",
        )
    else:
        raise ConfigError(f"{where}: unknown CH schema format")


def _unique(values: list[Any], where: str, field: str | None = None) -> None:
    encoded = [
        canonical_execution_bytes(item[field] if field else item) for item in values
    ]
    require(len(set(encoded)) == len(values), where, "duplicate identity")


def _same_work(value: Any, found: set[bytes]) -> None:
    if isinstance(value, dict):
        if set(value) == {"provider_instance_id", "work_id"}:
            found.add(canonical_execution_bytes(value))
        for item in value.values():
            _same_work(item, found)
    elif isinstance(value, list):
        for item in value:
            _same_work(item, found)


def _artifacts(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, dict):
        if set(value) == {
            "runner_id",
            "ledger_id",
            "sha256",
            "size_bytes",
            "media_type",
        }:
            return [value]
        return [artifact for item in value.values() for artifact in _artifacts(item)]
    if isinstance(value, list):
        return [artifact for item in value for artifact in _artifacts(item)]
    return []


def _unittest(argv: list[str], where: str, expected: str | None = None) -> None:
    require(
        len(argv) == 4
        and argv[:3] == UNITTEST_ARGV
        and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.]{0,511}", argv[3]) is not None
        and (expected is None or argv[3] == expected),
        where,
        "unittest.v1 requires the pinned executable and one case/module ID",
    )


def _semantic(name: str, v: Any, w: str) -> None:
    if name in ("task", "checks_profile"):
        fields = ("criteria", "guarantees") if name == "task" else ("prepare", "checks")
        for field in fields:
            _unique(v[field], w, "id")
        if name == "checks_profile":
            _unique(v["prepare"] + v["checks"], w, "id")
            require(
                any(check["required"] for check in v["checks"]), w, "no required check"
            )
            for check in v["checks"]:
                if check["case_adapter"] == "unittest.v1":
                    _unittest(check["argv"], w)
            require(
                all(
                    not re.search("TOKEN|SECRET|PASSWORD|API_KEY", key)
                    for key in v["env"]
                ),
                w,
                "credential environment key",
            )
    elif name == "execution_profile":
        require(
            v["network"] != "none" or not v["registry_rules"],
            w,
            "network policy mismatch",
        )
        require(
            v["network"] != "registries" or bool(v["registry_rules"]),
            w,
            "missing registry rules",
        )
    elif name.endswith("_profile_bundle"):
        require(
            v["ref"]["id"] == v["definition"]["id"]
            and v["ref"]["sha256"] == execution_sha256(v["definition"]),
            w,
            "profile identity/hash mismatch",
        )
    elif name == "accept_input":
        require(
            v["key"]["launch_id"] == v["snapshot"]["launch_id"],
            w,
            "launch identity mismatch",
        )
    elif name == "plan":
        checks = v["checks_profile"]["definition"]
        execution = v["execution_profile"]["definition"]
        require(
            v["task"]["checks_profile_id"] == checks["id"]
            and v["task"]["execution_profile_id"] == execution["id"],
            w,
            "task profile mismatch",
        )
        check_ids = {item["id"] for item in checks["checks"]}
        require(
            all(
                set(item["check_ids"]) <= check_ids
                for item in v["task"]["criteria"] + v["task"]["guarantees"]
            ),
            w,
            "criterion references unknown check",
        )
        require(
            all(
                step["timeout_seconds"] <= execution["checks_seconds"]
                for step in checks["prepare"] + checks["checks"]
            ),
            w,
            "step exceeds stage budget",
        )
    elif name == "candidate":
        require(
            v["changed_paths"] == sorted(v["changed_paths"]),
            w,
            "changed paths not sorted",
        )
        require(
            v["bundle_ref"]["media_type"] == "application/x-git-bundle",
            w,
            "candidate bundle media type",
        )
        require(
            v["commit_sha"] != v["source"]["commit_sha"]
            and len(v["commit_sha"])
            == len(v["tree_sha"])
            == len(v["source"]["commit_sha"]),
            w,
            "candidate git identity mismatch",
        )
    elif name == "checkpoint":
        require(
            v["bundle_ref"] is not None or v["held"],
            w,
            "unretained checkpoint must be held",
        )
        require(
            v["bundle_ref"] is None
            or v["bundle_ref"]["media_type"] == "application/x-git-bundle",
            w,
            "checkpoint media type",
        )
    elif name == "finding":
        deterministic = v["id"].startswith("C:")
        require((v["side"] is None) == deterministic, w, "finding source kind mismatch")
        require(
            (v["check_id"] is not None) == (v["proof_mode"] == "paired_check"),
            w,
            "finding check binding mismatch",
        )
        if deterministic:
            require(
                v["id"] == "C:" + str(v["check_id"])
                and v["proof_mode"] == "paired_check"
                and v["priority"] in ("P0", "P1", "P2"),
                w,
                "deterministic finding mismatch",
            )
        else:
            require(v["start"] <= v["end"], w, "reversed finding range")
    elif name in ("review", "review_output"):
        _unique(v["criteria"], w, "id")
        _unique(v["findings"], w, "id")
        ids = {item["id"] for item in v["criteria"]}
        require(FIXED_CRITERIA <= ids, w, "missing fixed review criteria")
        required = [f for f in v["findings"] if f["priority"] != "P3"]
        require(
            all(set(f["criterion_ids"]) <= ids for f in v["findings"]),
            w,
            "unknown finding criterion",
        )
        require(
            all(
                c["status"] != "fail"
                or any(c["id"] in f["criterion_ids"] for f in required)
                for c in v["criteria"]
            ),
            w,
            "failed criterion without must-fix finding",
        )
        states = {c["status"] for c in v["criteria"]}
        verdict = (
            "unknown"
            if "unknown" in states
            else "revise" if "fail" in states else "accept"
        )
        require(
            v["verdict"] == verdict and (verdict != "accept" or not required),
            w,
            "inconsistent review verdict",
        )
    elif name in ("closure", "closure_output"):
        _unique(v["items"], w, "finding_id")
        _unique(v["criteria"], w, "id")
        require(
            FIXED_CRITERIA <= {c["id"] for c in v["criteria"]},
            w,
            "missing closure criteria",
        )
        states = {item["status"] for item in v["items"] + v["criteria"]}
        verdict = (
            "unknown"
            if v["new_scope_risk"] or "unknown" in states
            else "fail" if "fail" in states else "pass"
        )
        require(v["verdict"] == verdict, w, "inconsistent closure verdict")
    elif name in ("author_closure", "closure_manifest"):
        _unique(v["items"], w, "finding_id")
        if name == "closure_manifest":
            require(
                v["from_candidate_ref"] != v["to_candidate_ref"],
                w,
                "closure requires distinct candidate refs",
            )
    elif name == "author_closure_item":
        require(
            all(p["finding_id"] == v["finding_id"] for p in v["probe_specs"]),
            w,
            "probe belongs to another finding",
        )
        _unique(v["probe_specs"], w, "probe_id")
    elif name == "packet_item":
        require(
            v["sha256"] == hashlib.sha256(v["text"].encode("utf-8")).hexdigest(),
            w,
            "packet item hash mismatch",
        )
    elif name == "packet":
        _unique(v["items"], w, "id")
    elif name == "cases":
        _unique(v["cases"], w, "id")
        require(
            all(
                (c["status"] == "fail") == (c["category"] is not None)
                for c in v["cases"]
            ),
            w,
            "case category mismatch",
        )
    elif name in ("step_result", "check_result"):
        require(v["status"] != "pass" or v["exit_code"] == 0, w, "pass requires exit0")
        require(
            v["status"] != "fail" or v["exit_code"] not in (0, None),
            w,
            "fail requires known nonzero exit",
        )
        require(
            v["status"] != "skipped" or v["exit_code"] is None, w, "skipped exit code"
        )
        require(v["log_ref"]["media_type"] == "text/plain", w, "log media type")
        if name == "check_result":
            require(
                v["cases_ref"] is None
                or v["cases_ref"]["media_type"] == "application/json",
                w,
                "cases media type",
            )
    elif name == "check_report":
        _unique(v["prepare"] + v["checks"], w, "id")
        required = [c for c in v["checks"] if c["required"]]
        passed = bool(required) and all(
            c["status"] == "pass" for c in required + v["prepare"]
        )
        require(v["all_required_passed"] == passed, w, "false checks aggregate")
    elif name in ("probe_spec", "probe_report"):
        _unittest(v["argv"], w, v["expected_case_id"])
        if name == "probe_report":
            require(
                v["status"] == "unknown" or v["cases_ref"] is not None,
                w,
                "probe needs case evidence",
            )
    elif name == "inventory":
        _unique(v["files"], w, "path")
        require(
            [f["path"] for f in v["files"]] == sorted(f["path"] for f in v["files"]),
            w,
            "inventory order",
        )
        require(
            (v["check_id"] is not None)
            == (v["phase"] in ("before_check", "after_check")),
            w,
            "inventory phase mismatch",
        )
    elif name == "source_input":
        require(
            v["candidate"] is None or v["candidate"]["source"] == v["source"],
            w,
            "source candidate mismatch",
        )
    elif name == "repair_input":
        require(
            v["previous_candidate_ref"]["sha256"]
            == execution_sha256(v["previous_candidate"])
            and v["review"]["candidate_ref"] == v["previous_candidate_ref"],
            w,
            "repair candidate binding mismatch",
        )
        required_findings = {
            f["id"] for f in v["review"]["findings"] if f["priority"] != "P3"
        } | {"C:" + c["id"] for c in v["failed_checks"]}
        require(
            set(v["required_findings"]) == required_findings,
            w,
            "repair omitted required finding",
        )
        require(
            all(c["status"] == "fail" for c in v["failed_checks"]),
            w,
            "repair check is not a known fail",
        )
    elif name == "job_spec":
        inp = v["input"]
        if v["kind"] == "edit":
            require(
                inp["task"]["checks_profile_id"] == inp["checks_profile_ref"]["id"]
                and inp["task"]["execution_profile_id"]
                == inp["execution_profile_ref"]["id"],
                w,
                "edit profile mismatch",
            )
            candidate = inp["source_input"]["candidate"]
            feedback = inp["feedback"]
            require(
                (candidate is None) == (feedback is None),
                w,
                "edit/repair input mismatch",
            )
            require(
                feedback is None or candidate == feedback["previous_candidate"],
                w,
                "repair source mismatch",
            )
    elif name in ("execution_submit_input", "wire_submit_input"):
        key = (
            v["stage_ref"]["stage_id"]
            if name == "execution_submit_input"
            else v["key"]["job_id"]
        )
        require(key == v["spec"]["stage_id"], w, "stage/spec identity mismatch")
    elif name == "report":
        payloads = [
            v[key] for key in ("candidate", "checks", "probe") if v[key] is not None
        ]
        require(
            (
                (len(payloads) == 1 and v["checkpoint"] is None)
                if v["outcome"] == "done"
                else not payloads and v["closure"] is None
            ),
            w,
            "report outcome/payload mismatch",
        )
        for payload in payloads + ([v["checkpoint"]] if v["checkpoint"] else []):
            require(payload["source"] == v["source"], w, "report source mismatch")
        if v["candidate"]:
            require(
                (v["closure"] is not None)
                == (v["candidate"]["input_candidate_sha256"] is not None),
                w,
                "repair closure missing or initial closure present",
            )
        else:
            require(v["closure"] is None, w, "closure without candidate")
        declared = {canonical_execution_bytes(a) for a in v["artifact_refs"]}
        referenced = _artifacts({k: x for k, x in v.items() if k != "artifact_refs"})
        require(
            all(canonical_execution_bytes(a) in declared for a in referenced),
            w,
            "undeclared artifact",
        )
        by_sha: dict[str, bytes] = {}
        for a in v["artifact_refs"]:
            encoded = canonical_execution_bytes(a)
            require(
                a["sha256"] not in by_sha or by_sha[a["sha256"]] == encoded,
                w,
                "conflicting artifact metadata",
            )
            by_sha[a["sha256"]] = encoded
    elif name == "execution_snapshot":
        if v["state"] == "reported":
            require(
                v["report"] is not None
                and v["report_sha256"] == execution_sha256(v["report"]),
                w,
                "report hash mismatch",
            )
        else:
            require(
                v["report"] is None
                and v["report_sha256"] is None
                and not v["report_acked"],
                w,
                "nonterminal report",
            )
        require(
            v["state"] != "cancelled_before_start"
            or (v["cancel_requested"] and v["cleanup"] == "done"),
            w,
            "invalid tombstone",
        )
    elif name in ("wire_artifact_input", "execution_artifact_input"):
        require(
            v["offset"] <= v["artifact_ref"]["size_bytes"], w, "offset exceeds artifact"
        )
    elif name == "artifact_chunk":
        end = v["offset"] + len(base64.b64decode(v["data_base64"]))
        size = v["artifact_ref"]["size_bytes"]
        require(
            end <= size
            and v["eof"] == (end == size)
            and (end != v["offset"] or v["eof"]),
            w,
            "chunk offset/eof mismatch",
        )
    elif name == "candidate_read_output":
        require(
            v["candidate_ref"]["sha256"] == execution_sha256(v["descriptor"]),
            w,
            "candidate descriptor hash mismatch",
        )
    elif name == "evidence_read_output":
        require(
            v["evidence_ref"]["stage_id"] == v["spec"]["stage_id"]
            and v["evidence_ref"]["report_sha256"] == execution_sha256(v["report"]),
            w,
            "evidence binding mismatch",
        )
        stage_result(v["spec"], v["report"], w)
    elif name == "packet_read_output":
        require(
            v["packet_sha256"] == execution_sha256(v["packet"]),
            w,
            "packet hash mismatch",
        )
    elif name == "result_read_output":
        require(
            v["accepted_result_ref"]["sha256"]
            == hashlib.sha256(v["text"].encode()).hexdigest(),
            w,
            "result text hash mismatch",
        )
    elif name == "work_view":
        require(
            (v["plan"] is None and v["plan_sha256"] is None)
            or (
                v["plan"] is not None
                and v["plan_sha256"] == execution_sha256(v["plan"])
            ),
            w,
            "plan hash mismatch",
        )
        require(
            (v["phase"] == "accepted") == (v["result_ref"] is not None),
            w,
            "accepted result mismatch",
        )
        for field, key in (
            ("rounds", "round_id"),
            ("stages", "stage_id"),
            ("claims", "claim_id"),
            ("cleanup", "stage_id"),
        ):
            _unique(v[field], w, key)
    elif name == "action_receipt":
        require(
            int(v["resource_revision"][1:])
            == int(v["before_revision"][1:]) + int(v["changed"])
            and v["result"]["revision"] == v["resource_revision"],
            w,
            "receipt revision mismatch",
        )
    elif name == "admission_read_output":
        require(
            v["admission"]["key"] == v["input"]["key"]
            and v["admission"]["intent_sha256"] == execution_sha256(v["input"]),
            w,
            "admission input/hash mismatch",
        )
    elif name == "ready_output":
        ready_ids = [ref["work_id"] for ref in v["items"]]
        require(ready_ids == sorted(set(ready_ids)), w, "ready page order")
        require(
            v["next_after_id"] is None
            or (bool(ready_ids) and v["next_after_id"] == ready_ids[-1]),
            w,
            "ready page cursor",
        )
    elif name in ("verification_review_output", "verification_closure_output"):
        packet = v["packet"]
        output = v["review"] if name == "verification_review_output" else v["closure"]
        require(
            output["packet_sha256"] == execution_sha256(packet),
            w,
            "verification packet hash mismatch",
        )
        refs = (
            [output["candidate_ref"]]
            if name == "verification_review_output"
            else [output["from_candidate_ref"], output["to_candidate_ref"]]
        )
        require(
            packet["candidate_refs"] == refs, w, "verification candidate refs mismatch"
        )
        require(
            name != "verification_review_output"
            or output["plan_sha256"] == packet["plan_sha256"],
            w,
            "verification plan mismatch",
        )
        ids = {item["id"] for item in packet["items"]}
        entries = output["criteria"] + (
            [] if name == "verification_review_output" else output["items"]
        )
        require(
            all(set(item["evidence_ids"]) <= ids for item in entries),
            w,
            "verification references missing packet evidence",
        )

    if name in {
        "closure_manifest",
        "closure",
        "packet",
        "work_view",
        "action_receipt",
        "repair_input",
        "verification_review_input",
        "verification_review_output",
        "verification_closure_input",
        "verification_closure_output",
        "change_result",
        "result_read_output",
        "admission_read_output",
        "execution_submit_input",
        "evidence_read_output",
        "apply_input",
    }:
        identities: set[bytes] = set()
        _same_work(v, identities)
        require(len(identities) <= 1, w, "cross-work reference")


def stage_result(spec: Any, report: Any, where: str) -> None:
    inp = spec["input"]
    source_input = inp["source_input"]
    require(
        report["source"] == source_input["source"],
        where,
        "stage report source mismatch",
    )
    if report["outcome"] != "done":
        return
    key = {"edit": "candidate", "checks": "checks", "probe": "probe"}[spec["kind"]]
    result = report[key]
    require(result is not None, where, "stage report kind mismatch")
    if spec["kind"] == "edit":
        expected = (
            None
            if inp["feedback"] is None
            else execution_sha256(inp["feedback"]["previous_candidate"])
        )
        require(
            result["input_candidate_sha256"] == expected,
            where,
            "repair predecessor mismatch",
        )
    else:
        require(
            all(
                result[k] == inp[k]
                for k in ("checks_profile_ref", "execution_profile_ref")
            ),
            where,
            "stage report profile mismatch",
        )
        if source_input["candidate"] is not None:
            require(
                result["tree_sha"] == source_input["candidate"]["tree_sha"],
                where,
                "stage report tree mismatch",
            )
        if spec["kind"] == "probe":
            probe = inp["probe_spec"]
            require(
                all(
                    result[k] == probe[k]
                    for k in ("finding_id", "probe_id", "argv", "expected_case_id")
                ),
                where,
                "probe report identity mismatch",
            )


def finalize(value: object, where: str) -> JsonObject:
    canonical_execution_bytes(value)
    return cast(JsonObject, value)
