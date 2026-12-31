from __future__ import annotations

import os

import httpx
import pytest
from serafima_plugin_sdk.fs_security import is_posix

from serafima_gitlab.domain.ports import SnapshotError
from serafima_gitlab.infrastructure.http import ReadBudget

from test_http import ROOT, ROUTE, client
from test_reader import GitLabFixture, collect


@pytest.mark.parametrize("layer", ["snapshots", "snapshots/blobs"])
@pytest.mark.asyncio
async def test_pr1_snapshot_ancestor_symlink_never_writes_foreign(tmp_path, layer):
    state = tmp_path / "state"
    state.mkdir()
    foreign = tmp_path / "foreign"
    foreign.mkdir()
    (foreign / "sentinel").write_bytes(b"unrelated")
    owned = state / layer
    owned.parent.mkdir(parents=True, exist_ok=True)
    owned.symlink_to(foreign, target_is_directory=True)
    before = {p.name: p.read_bytes() for p in foreign.iterdir()}
    with pytest.raises(SnapshotError, match="snapshot_storage_error"):
        await collect(state, GitLabFixture())
    assert {p.name: p.read_bytes() for p in foreign.iterdir()} == before


@pytest.mark.parametrize(
    "headers",
    [
        {"X-Page": "1", "X-Total-Pages": "2", "X-Next-Page": ""},
        {"X-Page": "2"},
        {"X-Per-Page": "50"},
        {"Link": f'<{ROOT}/api/v4{ROUTE}?page=2&per_page=100>; rel="last"'},
    ],
)
@pytest.mark.asyncio
async def test_pr2_contradictory_page_evidence_cannot_silently_terminate(headers):
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json=[{"id": 1}], headers=headers)

    http = client(handler)
    try:
        with pytest.raises(SnapshotError, match="pagination"):
            await http.items(ROUTE, ReadBudget(1000))
        assert len(seen) == 1
    finally:
        await http.close()


@pytest.mark.asyncio
async def test_pr1_trusted_anchor_symlink_normal_save_dedup_and_private_modes(tmp_path):
    target = tmp_path / "state-real"
    target.mkdir()
    anchor = tmp_path / "state-link"
    anchor.symlink_to(target, target_is_directory=True)
    first = await collect(anchor, GitLabFixture())
    second = await collect(anchor, GitLabFixture())
    assert first.snapshot_id != second.snapshot_id
    assert len(list((target / "snapshots/blobs").iterdir())) == 2
    if is_posix():
        for path in target.rglob("*"):
            expected = 0o700 if path.is_dir() else 0o600
            assert path.stat().st_mode & 0o777 == expected


@pytest.mark.asyncio
async def test_pr1_leaf_symlink_preserves_foreign_data(tmp_path):
    import hashlib
    from serafima_gitlab.infrastructure.storage import SnapshotStore

    first = await collect(tmp_path / "baseline", GitLabFixture())
    state = tmp_path / "state"
    blobs = state / "snapshots/blobs"
    blobs.mkdir(parents=True)
    foreign = tmp_path / "foreign"
    foreign.write_bytes(first.sources[0].data)
    digest = hashlib.sha256(foreign.read_bytes()).hexdigest()
    (blobs / digest).symlink_to(foreign)
    with pytest.raises(SnapshotError, match="snapshot_storage_error"):
        SnapshotStore(state, 100000).save(first)
    assert foreign.read_bytes() == first.sources[0].data
    assert list((state / "snapshots").glob("*.json")) == []


@pytest.mark.skipif(not is_posix(), reason="POSIX dir_fd open descriptor check")
def test_pr1_open_directory_descriptor_does_not_follow_replaced_parent(tmp_path):
    from serafima_gitlab.infrastructure.state_files import state_directory

    state = tmp_path / "state"
    foreign = tmp_path / "foreign"
    foreign.mkdir()
    (foreign / "record").write_bytes(b"unrelated")
    with state_directory(state, ("owned",), create=True) as files:
        (state / "owned").rename(state / "original")
        (state / "owned").symlink_to(foreign, target_is_directory=True)
        files.write("record", b"owned", replace=True)
        assert files.read("record", 100) == b"owned"
    assert (foreign / "record").read_bytes() == b"unrelated"
    assert (state / "original/record").read_bytes() == b"owned"


@pytest.mark.parametrize("kind", ["symlink", "directory", "fifo", "oversize"])
def test_pr1_owned_leaf_reads_are_regular_bounded_and_never_followed(tmp_path, kind):
    from serafima_gitlab.infrastructure.state_files import state_directory

    owned = tmp_path / "owned"
    owned.mkdir()
    path = owned / "leaf"
    if kind == "symlink":
        path.symlink_to(tmp_path / "absent")
    elif kind == "directory":
        path.mkdir()
    elif kind == "fifo":
        if not hasattr(os, "mkfifo"):
            pytest.skip("POSIX FIFO only")
        os.mkfifo(path)
    else:
        path.write_bytes(b"123456")
    with state_directory(tmp_path, ("owned",)) as files:
        with pytest.raises((OSError, ValueError)):
            files.read("leaf", 5)


@pytest.mark.parametrize(
    "headers",
    [
        {"X-Page": "1", "X-Per-Page": "100", "X-Total-Pages": "1", "X-Total": "1"},
        {
            "X-Page": "1",
            "Link": f'<{ROOT}/api/v4{ROUTE}?page=1&per_page=100>; rel="last"',
        },
        {},
    ],
)
@pytest.mark.asyncio
async def test_pr2_final_page_with_consistent_or_absent_metadata_succeeds(headers):
    http = client(
        lambda request: httpx.Response(200, json=[{"id": 1}], headers=headers)
    )
    try:
        assert await http.items(ROUTE, ReadBudget(1000)) == [{"id": 1}]
    finally:
        await http.close()


@pytest.mark.asyncio
async def test_pr2_next_header_keeps_prior_total_page_evidence_when_final_headers_are_absent():
    def handler(request):
        if request.url.params["page"] == "1":
            return httpx.Response(
                200,
                json=[{"id": 1}],
                headers={
                    "X-Page": "1",
                    "X-Per-Page": "100",
                    "X-Total-Pages": "2",
                    "X-Next-Page": "2",
                },
            )
        return httpx.Response(200, json=[{"id": 2}])

    http = client(handler)
    try:
        assert await http.items(ROUTE, ReadBudget(1000)) == [{"id": 1}, {"id": 2}]
    finally:
        await http.close()


@pytest.mark.parametrize(
    "headers",
    [
        {"X-Total-Pages": "0"},
        {"X-Total-Pages": "invalid"},
        {"X-Page": ""},
        {"X-Per-Page": "1"},
        {"X-Total-Pages": "1", "X-Next-Page": "2"},
        {
            "X-Total-Pages": "2",
            "Link": f'<{ROOT}/api/v4{ROUTE}?page=1&per_page=100>; rel="last"',
        },
        {
            "Link": f'<https://foreign.example/api/v4{ROUTE}?page=1&per_page=100>; rel="last"'
        },
    ],
)
@pytest.mark.asyncio
async def test_pr2_bad_optional_page_metadata_fails_before_next_request(headers):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(200, json=[{"id": 1}], headers=headers)

    http = client(handler)
    try:
        with pytest.raises(SnapshotError, match="pagination"):
            await http.items(ROUTE, ReadBudget(1000))
        assert len(calls) == 1
    finally:
        await http.close()


@pytest.mark.asyncio
async def test_pr2_empty_page_zero_totals_is_a_valid_end():
    http = client(
        lambda request: httpx.Response(
            200,
            json=[],
            headers={
                "X-Page": "1",
                "X-Total": "0",
                "X-Total-Pages": "0",
                "X-Per-Page": "100",
            },
        )
    )
    try:
        assert await http.items(ROUTE, ReadBudget(1000)) == []
    finally:
        await http.close()
