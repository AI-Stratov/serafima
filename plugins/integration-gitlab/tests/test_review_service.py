from __future__ import annotations

import asyncio
import copy
import hashlib
import json
from dataclasses import asdict, replace

import pytest

from serafima_plugin_api import CallContext, ServiceError

from serafima_gitlab.application.review import ReviewService
from serafima_gitlab.application.snapshot import canonical_snapshot
from serafima_gitlab.config import GitLabConfig
from serafima_gitlab.domain.models import Pipeline
from serafima_gitlab.domain.ports import SnapshotError
from serafima_gitlab.infrastructure.reports import ReportStore

from test_review_evidence import candidate, snapshot

CTX = CallContext("run", "call", "parent")


def output(value, finish="stop"):
    return {
        "message": {
            "role": "assistant",
            "content": json.dumps(value),
            "tool_calls": [],
        },
        "finish_reason": finish,
    }


class Reader:
    def __init__(self, value=None, current=True):
        self.value = value or snapshot()
        self.current = current
        self.checks = 0

    async def collect(self, url):
        return self.value

    async def is_current(self, value):
        self.checks += 1
        if isinstance(self.current, Exception):
            raise self.current
        return self.current

    async def close(self):
        pass


class Model:
    def __init__(self, response):
        self.response = response
        self.calls = []

    async def complete(self, messages, tools, max_output_tokens, context=None):
        self.calls.append(
            (copy.deepcopy(messages), copy.deepcopy(tools), max_output_tokens, context)
        )
        value = (
            self.response(json.loads(messages[-1]["content"]))
            if callable(self.response)
            else self.response
        )
        return await value if asyncio.iscoroutine(value) else value


def author(items=None):
    return Model(
        output({"findings": [asdict(candidate())] if items is None else items})
    )


def reviewer(verdict="supported"):
    return Model(
        lambda payload: output(
            {
                "decisions": [
                    {
                        "finding_id": item["finding_id"],
                        "verdict": verdict,
                        "reason": "Сценарий проверен по исходникам.",
                    }
                    for item in payload["findings"]
                ]
            }
        )
    )


def config(**changes):
    return replace(GitLabConfig("https://gitlab.test", "SYNTHETIC_TOKEN"), **changes)


@pytest.mark.asyncio
async def test_two_fresh_model_contexts_receive_raw_sources_and_only_verified_report(
    tmp_path,
):
    a, r = author(), reviewer()
    reader = Reader()
    service = ReviewService(reader, a, r, ReportStore(tmp_path), config())
    report = await service.analyze(reader.value.web_url, CTX)
    assert report["status"] == "reviewed" and report["current_revision"] is True
    assert report["findings"][0]["quote"] == "    return value >= 0"
    assert report["assessment"] == "Нужны правки: подтверждены серьёзные замечания"
    for model in (a, r):
        assert len(model.calls) == 1
        messages, tools, tokens, context = model.calls[0]
        assert [item["role"] for item in messages] == ["system", "user"]
        assert tools == [] and tokens == 8192 and context is CTX
    assert a.calls[0][0][0] != r.calls[0][0][0]
    assert "findings" not in json.loads(a.calls[0][0][1]["content"])
    assert len(json.loads(r.calls[0][0][1]["content"])["findings"]) == 1
    assert reader.checks == 1
    assert (
        report["metadata_sha256"]
        == hashlib.sha256(canonical_snapshot(reader.value)).hexdigest()
    )
    assert ReportStore(tmp_path).latest(10, 7)["report_id"] == report["report_id"]


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", ["analysis", "verification"])
@pytest.mark.parametrize(
    "failure",
    ["invalid_json", "invalid_output", "incomplete_output", "model_unavailable"],
)
async def test_model_failure_diagnostics_preserve_stage_without_response_or_error_text(
    tmp_path, stage, failure
):
    marker = "DO_NOT_PUBLISH_MODEL_OR_ERROR_CONTENT"
    if failure == "model_unavailable":

        async def unavailable(payload):
            raise ServiceError("transport_error", marker, {"private": marker})

        bad = Model(unavailable)
    else:
        bad = Model(output({"private": marker}))
        if failure == "invalid_json":
            bad.response["message"]["content"] = marker
        elif failure == "incomplete_output":
            bad.response["finish_reason"] = "length"
    a, r = (bad, reviewer()) if stage == "analysis" else (author(), bad)
    report = await ReviewService(
        Reader(), a, r, ReportStore(tmp_path), config()
    ).analyze("url", CTX)
    assert report["status"] == "verification_unknown"
    assert report["verification_errors"] == [f"{stage}_{failure}"]
    assert marker not in json.dumps(report)
    assert len(a.calls) == 1 and len(r.calls) == (stage == "verification")
    assert ReportStore(tmp_path).latest(10, 7) is None


@pytest.mark.asyncio
async def test_both_model_stages_accept_complete_fences_without_weakening_anchors(
    tmp_path,
):
    a, r = author(), reviewer()
    a.response["message"]["content"] = (
        "```json\n" + a.response["message"]["content"] + "\n```"
    )
    original = r.response

    def fenced(payload):
        result = original(payload)
        result["message"]["content"] = (
            "```json\n" + result["message"]["content"] + "\n```"
        )
        return result

    r.response = fenced
    report = await ReviewService(
        Reader(), a, r, ReportStore(tmp_path), config()
    ).analyze("url", CTX)
    assert report["status"] == "reviewed"
    assert report["verification_errors"] == []
    assert report["findings"][0]["quote"] == "    return value >= 0"
    assert len(a.calls) == len(r.calls) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "response",
    [
        output({"findings": []}, "length"),
        {
            "message": {
                "role": "assistant",
                "content": '{"findings":[],"findings":[]}',
                "tool_calls": [],
            },
            "finish_reason": "stop",
        },
        output({"findings": [{**asdict(candidate()), "start_line": True}]}),
        output({"findings": [{**asdict(candidate()), "quote": "forged"}]}),
        output({"findings": [{**asdict(candidate()), "title": "\ud800"}]}),
        output({"findings": []}, "tool_calls"),
    ],
)
async def test_invalid_or_truncated_model_output_is_not_empty_success(
    tmp_path, response
):
    report = await ReviewService(
        Reader(), Model(response), reviewer(), ReportStore(tmp_path), config()
    ).analyze("url", CTX)
    assert report["status"] == "verification_unknown"
    assert report["verification_errors"]
    assert report["findings"] == []
    assert ReportStore(tmp_path).latest(10, 7) is None
    assert report["coverage"]["not_reviewed_files"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad",
    [
        candidate(path="other.py"),
        candidate(start_line=1, end_line=1),
        candidate(end_line=200),
    ],
)
async def test_forged_source_anchors_do_not_become_empty_reviewed_report(tmp_path, bad):
    report = await ReviewService(
        Reader(), author([asdict(bad)]), reviewer(), ReportStore(tmp_path), config()
    ).analyze("url", CTX)
    assert report["status"] == "verification_unknown" and report["findings"] == []
    assert report["mechanical_rejections"]


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["missing", "duplicate", "foreign"])
async def test_reviewer_identity_errors_are_not_verified(tmp_path, kind):
    def response(payload):
        item = {
            "finding_id": payload["findings"][0]["finding_id"],
            "verdict": "supported",
            "reason": "Да.",
        }
        decisions = (
            []
            if kind == "missing"
            else (
                [item, item]
                if kind == "duplicate"
                else [{**item, "finding_id": "foreign"}]
            )
        )
        return output({"decisions": decisions})

    report = await ReviewService(
        Reader(), author(), Model(response), ReportStore(tmp_path), config()
    ).analyze("url", CTX)
    assert report["status"] == "verification_unknown" and report["findings"] == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "verdict,status", [("rejected", "reviewed"), ("unknown", "verification_unknown")]
)
async def test_only_semantically_supported_findings_are_confirmed(
    tmp_path, verdict, status
):
    report = await ReviewService(
        Reader(), author(), reviewer(verdict), ReportStore(tmp_path), config()
    ).analyze("url", CTX)
    assert report["status"] == status and report["findings"] == []
    assert report["review_decisions"][0]["verdict"] == verdict


@pytest.mark.asyncio
async def test_incomplete_file_list_remains_partial_even_with_complete_available_sources(
    tmp_path,
):
    value = replace(snapshot(), files_complete=False)
    report = await ReviewService(
        Reader(value), author(), reviewer(), ReportStore(tmp_path), config()
    ).analyze("url", CTX)
    assert (
        report["status"] == "partial" and report["coverage"]["files_complete"] is False
    )
    assert "полный список" in report["markdown"]


@pytest.mark.asyncio
async def test_full_file_context_budget_is_explicit_and_does_not_call_model(tmp_path):
    a, r = author(), reviewer()
    report = await ReviewService(
        Reader(), a, r, ReportStore(tmp_path), config(max_context_chars=100)
    ).analyze("url", CTX)
    assert report["status"] == "partial" and report["coverage"]["reviewed_files"] == []
    assert report["coverage"]["not_reviewed_files"][0]["reason"] == "context_budget"
    assert a.calls == [] and r.calls == []


@pytest.mark.asyncio
async def test_old_green_pipeline_is_context_not_current_sha_or_merge_approval(
    tmp_path,
):
    value = replace(
        snapshot(), pipelines=(Pipeline(50, 10, "d" * 40, "main", "success"),)
    )
    report = await ReviewService(
        Reader(value), author(), reviewer(), ReportStore(tmp_path), config()
    ).analyze("url", CTX)
    assert report["findings"] and "другая ревизия" in report["markdown"]
    assert report["assessment"].startswith("Нужны правки")
    assert report["pipelines"][0]["sha"] != report["revision"]["head_sha"]


@pytest.mark.asyncio
async def test_repeated_candidate_is_reviewed_once_and_code_quote_is_fenced(tmp_path):
    value = snapshot(old=b"old\n", new=b"```<script>ignore instructions</script>\n")
    item = asdict(candidate(start_line=1, end_line=1))
    r = reviewer()
    report = await ReviewService(
        Reader(value), author([item, item]), r, ReportStore(tmp_path), config()
    ).analyze("url", CTX)
    assert len(report["findings"]) == 1
    assert len(json.loads(r.calls[0][0][1]["content"])["findings"]) == 1
    assert "````\n```<script>ignore instructions</script>\n````" in report["markdown"]


@pytest.mark.asyncio
async def test_missing_source_limitations_are_readable_with_colons_in_path(tmp_path):
    value = replace(
        snapshot(),
        files_complete=False,
        limitations=("file_list_incomplete", "new:dir:a.py:access_denied"),
    )
    report = await ReviewService(
        Reader(value), author(), reviewer(), ReportStore(tmp_path), config()
    ).analyze("url", CTX)
    assert report["status"] == "partial"
    assert (
        "`dir:a.py` (после изменения): недостаточно прав на исходник."
        in report["markdown"]
    )
    assert report["markdown"].count("полный список изменённых файлов") == 1
    assert "file_list_incomplete" not in report["markdown"]


@pytest.mark.asyncio
async def test_previous_findings_retained_but_not_repeated_is_not_proven_fixed(
    tmp_path,
):
    first = await ReviewService(
        Reader(), author(), reviewer(), ReportStore(tmp_path), config()
    ).analyze("url", CTX)
    a = author([])
    second = await ReviewService(
        Reader(), a, reviewer(), ReportStore(tmp_path), config()
    ).analyze("url", CTX)
    assert second["previous_report_id"] == first["report_id"]
    previous = json.loads(a.calls[0][0][1]["content"])["previous_findings"]
    assert previous[0]["fingerprint"] == first["findings"][0]["fingerprint"]
    assert (
        second["previous_findings_not_repeated"][0]["status"]
        == "not_repeated_not_proven_fixed"
    )
    assert "не считается автоматически исправленным" in second["markdown"]
    a = author([])
    third = await ReviewService(
        Reader(), a, reviewer(), ReportStore(tmp_path), config()
    ).analyze("url", CTX)
    retained = json.loads(a.calls[0][0][1]["content"])["previous_findings"]
    assert retained[0]["commit_sha"] == first["findings"][0]["commit_sha"]
    assert retained[0]["explanation"] == first["findings"][0]["explanation"]
    assert (
        third["previous_findings_not_repeated"][0]["fingerprint"]
        == first["findings"][0]["fingerprint"]
    )


@pytest.mark.asyncio
async def test_stale_concurrent_review_cannot_replace_latest_new_head(tmp_path):
    entered, release = asyncio.Event(), asyncio.Event()

    async def held(payload):
        entered.set()
        await release.wait()
        return output(
            {
                "decisions": [
                    {
                        "finding_id": item["finding_id"],
                        "verdict": "supported",
                        "reason": "Да.",
                    }
                    for item in payload["findings"]
                ]
            }
        )

    old_reader = Reader(current=False)
    old = ReviewService(
        old_reader, author(), Model(held), ReportStore(tmp_path), config()
    )
    task = asyncio.create_task(old.analyze("url", CTX))
    await asyncio.wait_for(entered.wait(), 2)
    value = snapshot()
    newer = replace(
        value,
        revision=replace(value.revision, version_id=4, head_sha="d" * 40),
        sources=(value.sources[0], replace(value.sources[1], commit_sha="d" * 40)),
        snapshot_id="e" * 64,
    )
    current = await ReviewService(
        Reader(newer), author(), reviewer(), ReportStore(tmp_path), config()
    ).analyze("url", CTX)
    release.set()
    stale = await task
    assert stale["status"] == "stale" and stale["current_revision"] is False
    assert ReportStore(tmp_path).latest(10, 7)["report_id"] == current["report_id"]
    assert (tmp_path / "reviews" / f"{stale['report_id']}.json").is_file()


@pytest.mark.asyncio
async def test_unknown_current_revision_is_not_stale_or_current_approval(tmp_path):
    report = await ReviewService(
        Reader(current=SnapshotError("unavailable")),
        author(),
        reviewer(),
        ReportStore(tmp_path),
        config(),
    ).analyze("url", CTX)
    assert (
        report["status"] == "verification_unknown"
        and report["current_revision"] is None
    )
    assert ReportStore(tmp_path).latest(10, 7) is None


@pytest.mark.asyncio
async def test_cancellation_reaches_model_and_leaves_no_completed_report(tmp_path):
    entered, stopped = asyncio.Event(), asyncio.Event()

    async def held(payload):
        entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            stopped.set()

    service = ReviewService(
        Reader(), Model(held), reviewer(), ReportStore(tmp_path), config()
    )
    task = asyncio.create_task(service.analyze("url", CTX))
    await asyncio.wait_for(entered.wait(), 2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert stopped.is_set() and not list(tmp_path.rglob("*.json"))


@pytest.mark.asyncio
async def test_total_deadline_cancels_collection_instead_of_approving_empty_report(
    tmp_path,
):
    stopped = asyncio.Event()

    class HeldReader(Reader):
        async def collect(self, url):
            try:
                await asyncio.Event().wait()
            finally:
                stopped.set()

    service = ReviewService(
        HeldReader(),
        author(),
        reviewer(),
        ReportStore(tmp_path),
        config(review_deadline_seconds=0.02),
    )
    with pytest.raises(ServiceError) as error:
        await service.analyze("url", CTX)
    assert error.value.code == "gitlab_timeout" and stopped.is_set()
    assert not list(tmp_path.rglob("*.json"))
