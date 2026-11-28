from __future__ import annotations

import asyncio
import hashlib
import json
from dataclasses import FrozenInstanceError

import httpx
import pytest
from hypothesis import given, strategies as st

from serafima_gitlab.config import GitLabConfig, parse_config
from serafima_gitlab.domain.ports import SnapshotError
from serafima_gitlab.infrastructure.http import GitLabHttp
from serafima_gitlab.infrastructure.reader import GitLabSnapshotReader

BASE, START, HEAD, OTHER = (letter * 40 for letter in "abcd")
ROOT = "https://git.example"
MR_ROUTE = "/api/v4/projects/17/merge_requests/4"


def metadata(head=HEAD):
    return {
        "id": 84,
        "iid": 4,
        "project_id": 17,
        "target_project_id": 17,
        "source_project_id": 23,
        "sha": head,
        "title": "Fix ready",
        "description": "Return readiness",
        "state": "opened",
        "web_url": ROOT + "/team/repo/-/merge_requests/4",
        "diff_refs": {"base_sha": BASE, "start_sha": START, "head_sha": head},
        "head_pipeline": {
            "id": 10,
            "project_id": 23,
            "sha": head,
            "status": "success",
            "source": "push",
        },
    }


def summary(head=HEAD, version_id=9):
    return {
        "id": version_id,
        "merge_request_id": 84,
        "base_commit_sha": BASE,
        "start_commit_sha": START,
        "head_commit_sha": head,
        "state": "collected",
        "real_size": "1",
    }


def changed_file(**changes):
    return {
        "old_path": "src/old.py",
        "new_path": "src/new.py",
        "new_file": False,
        "deleted_file": False,
        "renamed_file": True,
        "diff": "@@ -1 +1 @@\n-old\n+new\n",
        "collapsed": False,
        "too_large": False,
        "generated_file": False,
        "a_mode": "100644",
        "b_mode": "100644",
        **changes,
    }


class GitLabFixture:
    def __init__(self):
        self.calls = []
        self.mr = metadata()
        self.versions = [summary()]
        self.detail = {**summary(), "diffs": [changed_file()]}
        self.old = b"ready = False\r\nprint(ready)\r\n"
        self.new = b"ready = True\r\nprint(ready)\r\n"
        self.overrides = {}
        self.mr_reads = 0
        self.push = False
        self.aba = False

    async def __call__(self, request):
        self.calls.append(request)
        assert request.method == "GET"
        assert request.headers["PRIVATE-TOKEN"] == "synthetic-reader-token"
        path = request.url.raw_path.split(b"?", 1)[0].decode()
        if path in self.overrides:
            response = self.overrides[path]
            return response(request) if callable(response) else response
        if path == "/api/v4/projects/team%2Frepo":
            value = {"id": 17, "new_compatible_field": True}
        elif path == MR_ROUTE:
            self.mr_reads += 1
            value = metadata(OTHER) if self.push and self.mr_reads > 1 else self.mr
        elif path == MR_ROUTE + "/versions":
            value = (
                [summary(OTHER, 10)]
                if self.push and self.mr_reads > 1
                else self.versions
            )
            if self.aba and self.mr_reads > 1:
                value = [summary(HEAD, 10)]
        elif path == MR_ROUTE + "/versions/9":
            value = self.detail
        elif path == MR_ROUTE + "/discussions":
            value = []
        elif path == MR_ROUTE + "/pipelines":
            value = [{"id": 10, "sha": HEAD, "status": "success"}]
        elif path == "/api/v4/projects/17/labels":
            value = [{"id": 1, "name": "type::bug"}]
        elif path == "/api/v4/projects/17/repository/files/src%2Fold.py/raw":
            assert request.url.params["ref"] == BASE
            assert request.url.params["lfs"] == "false"
            return httpx.Response(200, content=self.old)
        elif path == "/api/v4/projects/23/repository/files/src%2Fnew.py/raw":
            assert request.url.params["ref"] == HEAD
            assert request.url.params["lfs"] == "false"
            return httpx.Response(200, content=self.new)
        else:
            raise AssertionError(f"Unexpected request: {request.url}")
        return httpx.Response(200, json=value)


def reader(tmp_path, fixture, **overrides):
    config = GitLabConfig(ROOT, "UNUSED_SYNTHETIC_GITLAB_TOKEN", **overrides)
    http = GitLabHttp(
        config, transport=httpx.MockTransport(fixture), token="synthetic-reader-token"
    )
    return GitLabSnapshotReader(config, tmp_path, http=http)


async def collect(tmp_path, fixture, **overrides):
    client = reader(tmp_path, fixture, **overrides)
    try:
        return await client.collect(ROOT + "/team/repo/-/merge_requests/4")
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_pinned_fork_rename_raw_bytes_and_immutable_snapshot(tmp_path):
    fixture = GitLabFixture()
    snap = await collect(tmp_path, fixture)
    assert snap.is_current and snap.files_complete
    assert snap.revision.base_sha != snap.revision.start_sha
    assert [(s.side, s.project_id, s.commit_sha, s.path) for s in snap.sources] == [
        ("old", 17, BASE, "src/old.py"),
        ("new", 23, HEAD, "src/new.py"),
    ]
    assert snap.sources[1].data == fixture.new
    assert snap.sources[1].sha256 == hashlib.sha256(fixture.new).hexdigest()
    assert snap.pipelines[0].project_id == 23
    saved = json.loads(
        (tmp_path / "snapshots" / (snap.snapshot_id + ".json")).read_text()
    )
    assert saved["schema"] == "serafima.gitlab.snapshot/1"
    assert "data" not in saved["sources"][0]
    assert (
        tmp_path / "snapshots/blobs" / snap.sources[1].sha256
    ).read_bytes() == fixture.new
    with pytest.raises(FrozenInstanceError):
        snap.sources[0].path = "changed"


@pytest.mark.parametrize("change", ["head", "aba", "source", "title", "base", "start"])
@pytest.mark.asyncio
async def test_changed_collection_is_historical_not_current(tmp_path, change):
    fixture = GitLabFixture()
    fixture.push = change == "head"
    fixture.aba = change == "aba"

    def metadata_race(request):
        fixture.mr_reads += 1
        value = metadata()
        if fixture.mr_reads > 1:
            if change == "source":
                value["source_project_id"] = 99
            elif change == "title":
                value["title"] = "Changed requirements"
            elif change in {"base", "start"}:
                value["diff_refs"][change + "_sha"] = OTHER
        return httpx.Response(200, json=value)

    if change not in {"head", "aba"}:
        fixture.overrides[MR_ROUTE] = metadata_race
    snap = await collect(tmp_path, fixture)
    assert snap.is_current is False
    assert "revision_changed_during_collection" in snap.limitations
    assert snap.revision.head_sha == HEAD


@pytest.mark.parametrize("mutation", ["overflow", "without_files", "count", "capped"])
@pytest.mark.asyncio
async def test_incomplete_inventory_never_claims_complete(tmp_path, mutation):
    fixture = GitLabFixture()
    if mutation in {"overflow", "without_files"}:
        fixture.detail["state"] = mutation
    else:
        fixture.detail["real_size"] = "2" if mutation == "count" else "1000+"
    snap = await collect(tmp_path, fixture)
    assert not snap.files_complete
    assert "file_list_incomplete" in snap.limitations


@pytest.mark.asyncio
async def test_older_flags_unknown_and_missing_source_is_explicit(tmp_path):
    fixture = GitLabFixture()
    for key in ["collapsed", "too_large", "generated_file"]:
        fixture.detail["diffs"][0].pop(key)
    fixture.mr["source_project_id"] = None
    snap = await collect(tmp_path, fixture)
    assert snap.files[0].collapsed is None and snap.files[0].generated is None
    assert (
        snap.sources[1].error == "project_unavailable" and snap.sources[1].data is None
    )
    assert "diff_flags_unavailable" in snap.limitations
    assert not any("/projects/None/" in str(request.url) for request in fixture.calls)


@pytest.mark.parametrize("status,error", [(403, "access_denied"), (404, "not_found")])
@pytest.mark.asyncio
async def test_unavailable_source_never_reads_target_head_fallback(
    tmp_path, status, error
):
    fixture = GitLabFixture()
    fixture.overrides["/api/v4/projects/23/repository/files/src%2Fnew.py/raw"] = (
        httpx.Response(status)
    )
    snap = await collect(tmp_path, fixture)
    assert snap.sources[1].error == error
    assert snap.sources[1].data is None
    assert not any(
        "/projects/17/repository/files/src%2Fnew.py" in str(r.url)
        for r in fixture.calls
    )


@pytest.mark.parametrize("code", [401, 429, 502])
@pytest.mark.asyncio
async def test_api_failure_is_not_empty_success(tmp_path, code):
    fixture = GitLabFixture()
    fixture.overrides[MR_ROUTE + "/discussions"] = httpx.Response(
        code, content=b"secret response body"
    )
    with pytest.raises(SnapshotError) as failure:
        await collect(tmp_path, fixture)
    assert "secret" not in str(failure.value)
    assert not (tmp_path / "snapshots").exists()


@pytest.mark.parametrize("changed", ["mr", "version", "file", "json"])
@pytest.mark.asyncio
async def test_malformed_or_foreign_responses_fail_closed(tmp_path, changed):
    fixture = GitLabFixture()
    if changed == "mr":
        fixture.mr["project_id"] = 999
    elif changed == "version":
        fixture.detail["merge_request_id"] = 999
    elif changed == "file":
        fixture.detail["diffs"][0]["new_path"] = "../foreign"
    else:
        fixture.overrides[MR_ROUTE] = httpx.Response(200, content=b"not-json")
    with pytest.raises(SnapshotError):
        await collect(tmp_path, fixture)


@pytest.mark.asyncio
async def test_two_concurrent_collections_have_independent_byte_budgets(tmp_path):
    fixture = GitLabFixture()
    client = reader(tmp_path, fixture, max_snapshot_bytes=6000)
    try:
        a, b = await asyncio.gather(
            *[client.collect(ROOT + "/team/repo/-/merge_requests/4") for _ in range(2)]
        )
        assert a.snapshot_id != b.snapshot_id
        assert a.sources == b.sources
        assert len(list((tmp_path / "snapshots").glob("*.json"))) == 2
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_cancellation_interrupts_http_and_writes_no_snapshot(tmp_path):
    entered = asyncio.Event()

    async def held(request):
        entered.set()
        await asyncio.Event().wait()

    client = reader(tmp_path, held)
    task = asyncio.create_task(client.collect(ROOT + "/team/repo/-/merge_requests/4"))
    await entered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await client.close()
    assert not (tmp_path / "snapshots").exists()


@pytest.mark.asyncio
async def test_missing_credential_is_lazy_and_does_not_break_construction(
    tmp_path, monkeypatch
):
    monkeypatch.delenv("UNUSED_SYNTHETIC_GITLAB_TOKEN", raising=False)
    client = GitLabSnapshotReader(
        GitLabConfig(ROOT, "UNUSED_SYNTHETIC_GITLAB_TOKEN"), tmp_path
    )
    with pytest.raises(SnapshotError, match="not_configured"):
        await client.collect(ROOT + "/team/repo/-/merge_requests/4")
    await client.close()


@pytest.mark.parametrize(
    "bad",
    [
        "https://foreign.example/team/repo/-/merge_requests/4",
        ROOT + "/team/repo/-/merge_requests/0",
        ROOT + "/team/../repo/-/merge_requests/4",
    ],
)
@pytest.mark.asyncio
async def test_invalid_mr_url_does_not_send_any_request(tmp_path, bad):
    fixture = GitLabFixture()
    client = reader(tmp_path, fixture)
    try:
        with pytest.raises(SnapshotError):
            await client.collect(bad)
        assert fixture.calls == []
    finally:
        await client.close()


@given(st.binary(max_size=10000))
@pytest.mark.asyncio
async def test_raw_source_hash_is_exact_for_arbitrary_bytes(tmp_path_factory, data):
    fixture = GitLabFixture()
    fixture.new = data
    snap = await collect(tmp_path_factory.mktemp("property-raw"), fixture)
    assert snap.sources[1].data == data
    assert snap.sources[1].sha256 == hashlib.sha256(data).hexdigest()


@pytest.mark.parametrize(
    "key,value",
    [
        ("max_pages", True),
        ("review_deadline_seconds", float("nan")),
        ("review_deadline_seconds", 10**1000),
        ("max_response_bytes", 0),
        ("credential_env", "BAD-NAME"),
        ("unknown", 1),
    ],
)
def test_config_rejects_unsafe_boundaries(key, value):
    from serafima_plugin_api import ConfigError

    with pytest.raises(ConfigError):
        parse_config(
            {"base_url": ROOT, "credential_env": "SYNTHETIC_TOKEN", key: value}
        )
