"""A watcher never follows a new revision or calls an empty review verified."""

from dataclasses import replace

import pytest

from serafima_gitlab.application.review import ReviewService
from serafima_gitlab.domain.ports import SnapshotError
from serafima_gitlab.infrastructure.reports import ReportStore
from test_review_evidence import snapshot
from test_review_service import CTX, Model, Reader, config, output


@pytest.mark.asyncio
async def test_expected_full_revision_refuses_changed_collection_before_any_model(
    tmp_path,
):
    original = snapshot()
    changed = replace(
        original,
        revision=replace(original.revision, head_sha="d" * 40),
        sources=tuple(
            replace(blob, commit_sha="d" * 40) if blob.side == "new" else blob
            for blob in original.sources
        ),
    )
    analysis = Model(output({"findings": []}))
    reviewer = Model(output({"decisions": []}))
    with pytest.raises(SnapshotError) as refused:
        await ReviewService(
            Reader(changed), analysis, reviewer, ReportStore(tmp_path), config()
        ).analyze("url", CTX, expected_revision=original.revision)
    assert refused.value.code == "revision_changed"
    assert analysis.calls == reviewer.calls == []
    assert not (tmp_path / "reviews").exists()


@pytest.mark.asyncio
async def test_no_reviewable_files_is_partial_without_model_or_verified_claim(tmp_path):
    empty = replace(snapshot(), files=(), sources=())
    analysis = Model(output({"findings": []}))
    reviewer = Model(output({"decisions": []}))
    report = await ReviewService(
        Reader(empty), analysis, reviewer, ReportStore(tmp_path), config()
    ).analyze("url", CTX)
    assert report["status"] == "partial"
    assert report["coverage"]["reviewed_files"] == []
    assert analysis.calls == reviewer.calls == []
    assert "Нет проверенных" in report["assessment"]
