"""Closed discovery pagination cannot broaden the configured project or filters."""

from __future__ import annotations


import httpx
import pytest

from serafima_gitlab.domain.ports import SnapshotError
from serafima_gitlab.watch_reader import FILTERS, WatchReader

from test_reader import ROOT, metadata, reader

PROJECT = {"instance_url": ROOT, "project_id": 17, "path_with_namespace": "team/repo"}


def rows(start, end):
    return [
        {
            **metadata(),
            "id": 84 + iid,
            "iid": iid,
            "web_url": ROOT + f"/team/repo/-/merge_requests/{iid}",
        }
        for iid in range(start, end)
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("header_only", [False, True])
async def test_listing_uses_fixed_scope_all_for_any_author_and_exact_project(
    tmp_path, header_only
):
    called = []

    async def route(request):
        called.append(request)
        assert dict(request.url.params).items() >= FILTERS.items()
        page = int(request.url.params["page"])
        value = rows(1, 101) if page == 1 else rows(101, 102)
        headers = {
            "X-Page": str(page),
            "X-Per-Page": "100",
            "X-Total": "101",
            "X-Total-Pages": "2",
            "X-Next-Page": "2" if page == 1 else "",
        }
        if page == 1 and not header_only:
            next_url = str(
                request.url.copy_set_param("page", "2").copy_add_param("id", "17")
            )
            headers["Link"] = f'<{next_url}>; rel="next", <{next_url}>; rel="last"'
        return httpx.Response(200, json=value, headers=headers)

    client = reader(tmp_path, route)
    try:
        result = await WatchReader(client).list_open(PROJECT)
        assert len(result) == 101 and [r["mr_iid"] for r in result] == list(
            range(1, 102)
        )
        assert len(called) == 2
        assert all(
            "reviewer_id" not in r.url.params and "assignee_id" not in r.url.params
            for r in called
        )
    finally:
        await client.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "mutation",
    [
        "scope",
        "state",
        "sort",
        "per_page",
        "project",
        "origin",
        "userinfo",
        "fragment",
        "unknown",
        "duplicate",
        "missing",
        "jump",
        "route_id",
        "duplicate_rel",
    ],
)
async def test_untrusted_page_link_is_rejected_before_second_request(
    tmp_path, mutation
):
    calls = []

    async def route(request):
        calls.append(request)
        link = str(request.url.copy_set_param("page", "2"))
        changes = {
            "scope": ("scope=all", "scope=created_by_me"),
            "state": ("state=opened", "state=all"),
            "sort": ("sort=asc", "sort=desc"),
            "per_page": ("per_page=100", "per_page=99"),
            "project": ("/projects/17/", "/projects/23/"),
            "origin": ("https://git.example", "https://foreign.invalid"),
            "userinfo": ("https://git.example", "https://user@git.example"),
            "jump": ("page=2", "page=3"),
        }
        if mutation in changes:
            link = link.replace(*changes[mutation])
        elif mutation == "fragment":
            link += "#fragment"
        elif mutation == "unknown":
            link += "&reviewer_id=204"
        elif mutation == "duplicate":
            link += "&scope=all"
        elif mutation == "missing":
            link = link.replace("state=opened&", "")
        elif mutation == "route_id":
            link += "&id=23"
        header = f'<{link}>; rel="next"'
        if mutation == "duplicate_rel":
            header += ", " + header
        return httpx.Response(
            200, json=rows(1, 101), headers={"X-Next-Page": "2", "Link": header}
        )

    client = reader(tmp_path, route)
    try:
        with pytest.raises(SnapshotError):
            await WatchReader(client).list_open(PROJECT)
        assert len(calls) == 1
    finally:
        await client.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "headers,value,code",
    [
        ({}, rows(1, 2), "incomplete_listing"),
        ({"X-Total": "1001", "X-Next-Page": "2"}, rows(1, 101), "pagination_limit"),
        ({"X-Total": "2", "X-Next-Page": ""}, rows(1, 2), "pagination_changed"),
        (
            {"X-Total": "1", "X-Next-Page": ""},
            [{**metadata(), "target_project_id": 99}],
            "identity_mismatch",
        ),
    ],
)
async def test_incomplete_oversized_or_foreign_listing_fails_closed(
    tmp_path, headers, value, code
):
    client = reader(
        tmp_path, lambda request: httpx.Response(200, json=value, headers=headers)
    )
    try:
        with pytest.raises(SnapshotError) as failed:
            await WatchReader(client).list_open(PROJECT)
        assert failed.value.code == code
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_listing_byte_budget_is_independent_and_bounded(tmp_path):
    client = reader(
        tmp_path,
        lambda request: httpx.Response(200, content=b"[]" + b" " * (2 * 1024 * 1024)),
    )
    try:
        with pytest.raises(SnapshotError) as failed:
            await WatchReader(client).list_open(PROJECT)
        assert failed.value.code == "snapshot_too_large"
    finally:
        await client.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("mutation", [None, "true", "dupe", "foreign_extra"])
async def test_actual_listing_shape_optional_diff_refs_and_fixed_server_defaults(
    tmp_path, mutation
):
    project = {
        "instance_url": ROOT,
        "project_id": 1265,
        "path_with_namespace": "team/sample-web",
    }

    async def route(request):
        values = {
            **FILTERS,
            "id": "1265",
            "page": "1",
            "with_labels_details": "false",
            "with_merge_status_recheck": "false",
        }
        if mutation == "true":
            values["with_merge_status_recheck"] = "true"
        if mutation == "foreign_extra":
            values["reviewer_id"] = "204"
        link = str(request.url.copy_with(query=str(httpx.QueryParams(values)).encode()))
        if mutation == "dupe":
            link += "&with_labels_details=false"
        value = {
            "id": 41474,
            "iid": 728,
            "project_id": 1265,
            "source_project_id": 1265,
            "target_project_id": 1265,
            "state": "opened",
            "sha": "c" * 40,
        }
        return httpx.Response(
            200,
            json=[value],
            headers={
                "X-Total": "1",
                "X-Total-Pages": "1",
                "X-Next-Page": "",
                "Link": f'<{link}>; rel="first", <{link}>; rel="last"',
            },
        )

    client = reader(tmp_path, route)
    try:
        if mutation is None:
            result = await WatchReader(client).list_open(project)
            assert result[0]["mr_iid"] == 728 and result[0]["diff_refs"] is None
            assert (
                result[0]["mr_url"] == ROOT + "/team/sample-web/-/merge_requests/728"
            )
        else:
            with pytest.raises(SnapshotError):
                await WatchReader(client).list_open(project)
    finally:
        await client.close()
