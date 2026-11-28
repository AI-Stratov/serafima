from __future__ import annotations

import httpx
import pytest

from serafima_gitlab.config import GitLabConfig
from serafima_gitlab.domain.ports import SnapshotError
from serafima_gitlab.infrastructure.http import GitLabHttp, ReadBudget

ROOT = "https://git.example"
ROUTE = "/projects/17/labels"


def client(handler, **config):
    return GitLabHttp(
        GitLabConfig(ROOT, "SYNTHETIC_TOKEN", **config),
        transport=httpx.MockTransport(handler),
        token="synthetic",
    )


@pytest.mark.asyncio
async def test_next_link_without_totals_collects_both_pages():
    requests = []

    def handler(request):
        requests.append(request)
        if request.url.params["page"] == "1":
            return httpx.Response(
                200,
                json=[{"id": 1}],
                headers={
                    "Link": f'<{ROOT}/api/v4{ROUTE}?page=2&per_page=100>; rel="next"'
                },
            )
        return httpx.Response(200, json=[{"id": 2}])

    http = client(handler)
    try:
        assert await http.items(ROUTE, ReadBudget(1000)) == [{"id": 1}, {"id": 2}]
        assert len(requests) == 2
    finally:
        await http.close()


@pytest.mark.parametrize(
    "next_url",
    [
        "https://foreign.example/api/v4/projects/17/labels?page=2",
        ROOT + "/api/v4/projects/99/labels?page=2",
        ROOT + "/api/v4/projects/17/labels?page=1",
        ROOT + "/api/v4/projects/17/labels?page=3",
        ROOT + "/api/v4/projects/17/labels?page=2&page=3",
        ROOT + "/api/v4/projects/17/labels?page=2&search=other",
        ROOT + "/api/v4/projects/17/labels?page=2&per_page=50",
        "https://user@git.example/api/v4/projects/17/labels?page=2",
        "http://[invalid/api/v4/projects/17/labels?page=2&per_page=100",
    ],
)
@pytest.mark.asyncio
async def test_bad_next_link_cannot_forward_token_or_skip_page(next_url):
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(
            200, json=[{"id": 1}], headers={"Link": f'<{next_url}>; rel="next"'}
        )

    http = client(handler)
    try:
        with pytest.raises(SnapshotError):
            await http.items(ROUTE, ReadBudget(1000))
        assert len(seen) == 1
    finally:
        await http.close()


@pytest.mark.parametrize(
    "variant", ["duplicate", "contradiction", "total", "max_pages"]
)
@pytest.mark.asyncio
async def test_pagination_inconsistency_is_never_silent_success(variant):
    def handler(request):
        first = request.url.params["page"] == "1"
        headers = {"X-Next-Page": "2"} if first else {}
        if first and variant == "contradiction":
            headers["Link"] = f'<{ROOT}/api/v4{ROUTE}?page=3>; rel="next"'
        if not first and variant == "total":
            headers["X-Total"] = "3"
        return httpx.Response(
            200,
            json=[{"id": 1 if first or variant == "duplicate" else 2}],
            headers=headers,
        )

    http = client(handler, max_pages=1 if variant == "max_pages" else 200)
    try:
        with pytest.raises(SnapshotError):
            await http.items(ROUTE, ReadBudget(1000))
    finally:
        await http.close()


class ResponseStream(httpx.AsyncByteStream):
    closed = False

    async def __aiter__(self):
        yield b"1234"
        yield b"5678"

    async def aclose(self):
        self.closed = True


@pytest.mark.asyncio
async def test_stream_size_limit_closes_response_without_retaining_oversize_body():
    stream = ResponseStream()
    http = client(
        lambda request: httpx.Response(200, stream=stream), max_response_bytes=5
    )
    try:
        with pytest.raises(SnapshotError, match="response_too_large"):
            await http.request(ROUTE, ReadBudget(100))
        assert stream.closed
    finally:
        await http.close()


@pytest.mark.asyncio
async def test_aggregate_budget_covers_separate_responses():
    http = client(
        lambda request: httpx.Response(200, content=b"1234"), max_response_bytes=6
    )
    try:
        budget = ReadBudget(7)
        await http.request(ROUTE, budget)
        with pytest.raises(SnapshotError, match="snapshot_too_large"):
            await http.request(ROUTE, budget)
    finally:
        await http.close()


@pytest.mark.asyncio
async def test_redirect_is_not_followed_with_credentials():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(
            302, headers={"Location": "https://foreign.example/credential"}
        )

    http = client(handler)
    try:
        with pytest.raises(SnapshotError):
            await http.request(ROUTE, ReadBudget(100))
        assert len(seen) == 1
    finally:
        await http.close()


@pytest.mark.asyncio
async def test_gitlab_route_identity_query_on_single_versions_page():
    requests = []
    route = "/projects/1265/merge_requests/728/versions"
    query = "id=1265&merge_request_iid=728&page=1&per_page=100"

    def handler(request):
        requests.append(request)
        return httpx.Response(
            200,
            json=[{"id": 17}],
            headers={
                "X-Page": "1",
                "X-Per-Page": "100",
                "X-Total": "1",
                "X-Total-Pages": "1",
                "X-Next-Page": "",
                "X-Prev-Page": "",
                "Link": (
                    f'<{ROOT}/api/v4{route}?{query}>; rel="first", '
                    f'<{ROOT}/api/v4{route}?{query}>; rel="last"'
                ),
            },
        )

    http = client(handler)
    try:
        assert await http.items(route, ReadBudget(1000)) == [{"id": 17}]
        assert len(requests) == 1
    finally:
        await http.close()


@pytest.mark.parametrize("prefix", ["", "/gitlab"])
@pytest.mark.parametrize("relative", [False, True])
@pytest.mark.parametrize(
    "endpoint",
    [
        "versions",
        "discussions",
        "pipelines",
        "labels",
        "discussions-noteable",
        "labels-defaults",
    ],
)
@pytest.mark.asyncio
async def test_matching_route_identity_query_collects_complete_pages(
    prefix, relative, endpoint
):
    requests = []
    route = f"/projects/17/merge_requests/728/{endpoint}"
    identity = "id=17&merge_request_iid=728"
    if endpoint in {"labels", "labels-defaults"}:
        route = "/projects/17/labels"
        identity = "id=17"
    if endpoint == "labels-defaults":
        identity += "&include_ancestor_groups=true&with_counts=false"
    if endpoint == "discussions-noteable":
        route = "/projects/17/merge_requests/728/discussions"
        identity = "id=17&noteable_id=728"
    base = ROOT + prefix

    def link(page):
        url = "" if relative else f"{base}/api/v4{route}"
        return f"{url}?{identity}&page={page}&per_page=100"

    def handler(request):
        requests.append(request)
        first = request.url.params["page"] == "1"
        page = 1 if first else 2
        headers = {
            "X-Page": str(page),
            "X-Per-Page": "100",
            "X-Total": "101",
            "X-Total-Pages": "2",
            "X-Next-Page": "2" if first else "",
            "Link": f'<{link(2)}>; rel="last"',
        }
        if first:
            headers["Link"] += f', <{link(2)}>; rel="next"'
        rows = [{"id": i} for i in range(1, 101)] if first else [{"id": 101}]
        return httpx.Response(200, json=rows, headers=headers)

    http = GitLabHttp(
        GitLabConfig(base, "SYNTHETIC_TOKEN"),
        transport=httpx.MockTransport(handler),
        token="synthetic",
    )
    try:
        assert await http.items(route, ReadBudget(10000)) == [
            {"id": i} for i in range(1, 102)
        ]
        assert len(requests) == 2
        assert requests[1].url.params["id"] == "17"
        assert requests[1].url.path == requests[0].url.path
        if endpoint == "labels-defaults":
            assert requests[1].url.params["include_ancestor_groups"] == "true"
            assert requests[1].url.params["with_counts"] == "false"
        if endpoint not in {"labels", "labels-defaults"}:
            assert (
                requests[1].url.params[
                    (
                        "noteable_id"
                        if endpoint == "discussions-noteable"
                        else "merge_request_iid"
                    )
                ]
                == "728"
            )
    finally:
        await http.close()


@pytest.mark.parametrize("discussions", [False, True])
@pytest.mark.parametrize("relation", ["next", "last"])
@pytest.mark.parametrize(
    "variant",
    [
        "project",
        "mr",
        "duplicate_project",
        "duplicate_mr",
        "blank_project",
        "blank_mr",
        "project_leading_zero",
        "unknown_query",
        "duplicate_page",
        "duplicate_per_page",
        "foreign_origin",
        "foreign_port",
        "http_origin",
        "userinfo",
        "fragment",
        "wrong_project_path",
        "wrong_mr_path",
        "encoded_path",
    ],
)
@pytest.mark.asyncio
async def test_identity_link_cannot_change_route_or_query_authority(
    relation, variant, discussions
):
    requests = []
    route = "/projects/17/merge_requests/728/versions"
    if discussions:
        route = "/projects/17/merge_requests/728/discussions"
    page = "2" if relation == "next" else "1"
    query = f"id=17&merge_request_iid=728&page={page}&per_page=100"
    replacement = {
        "project": ("id=17", "id=18"),
        "mr": ("merge_request_iid=728", "merge_request_iid=729"),
        "duplicate_project": ("id=17&", "id=17&id=17&"),
        "duplicate_mr": (
            "merge_request_iid=728&",
            "merge_request_iid=728&merge_request_iid=728&",
        ),
        "blank_project": ("id=17&", "id=&"),
        "blank_mr": ("merge_request_iid=728&", "merge_request_iid=&"),
        "project_leading_zero": ("id=17&", "id=017&"),
        "unknown_query": ("id=17&", "id=17&scope=all&"),
        "duplicate_page": (f"page={page}&", f"page={page}&page={page}&"),
        "duplicate_per_page": ("per_page=100", "per_page=100&per_page=100"),
    }
    if variant in replacement:
        query = query.replace(*replacement[variant])
    if discussions:
        query = query.replace("merge_request_iid", "noteable_id")
    url = f"{ROOT}/api/v4{route}?{query}"
    replacements = {
        "foreign_origin": (ROOT, "https://foreign.example"),
        "foreign_port": (ROOT, ROOT + ":444"),
        "http_origin": ("https://", "http://"),
        "userinfo": ("https://", "https://user@"),
        "wrong_project_path": ("/projects/17/", "/projects/18/"),
        "wrong_mr_path": ("/merge_requests/728/", "/merge_requests/729/"),
        "encoded_path": ("/projects/17/", "/projects/%31%38/"),
    }
    if variant in replacements:
        url = url.replace(*replacements[variant])
    if variant == "fragment":
        url += "#other"

    def handler(request):
        requests.append(request)
        return httpx.Response(
            200, json=[{"id": 1}], headers={"Link": f'<{url}>; rel="{relation}"'}
        )

    http = client(handler)
    try:
        with pytest.raises(SnapshotError, match="invalid_pagination"):
            await http.items(route, ReadBudget(1000))
        assert len(requests) == 1
    finally:
        await http.close()


@pytest.mark.parametrize(
    "route,query",
    [
        ("/projects/17/labels", "id=17&merge_request_iid=728"),
        ("/projects/17/issues", "id=17"),
        ("/projects/group%2Frepo/labels", "id=17"),
    ],
)
@pytest.mark.asyncio
async def test_identity_query_requires_a_supported_numeric_route(route, query):
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(
            200,
            json=[{"id": 1}],
            headers={
                "Link": f'<{ROOT}/api/v4{route}?{query}&page=2&per_page=100>; rel="next"'
            },
        )

    http = client(handler)
    try:
        with pytest.raises(SnapshotError, match="invalid_pagination"):
            await http.items(route, ReadBudget(1000))
        assert len(requests) == 1
    finally:
        await http.close()


@pytest.mark.parametrize(
    "variant",
    [
        "duplicate",
        "total_changed",
        "last_changed",
        "page_skip",
        "page_repeat",
        "empty_next",
        "page_budget",
        "byte_budget",
        "per_page_mismatch",
        "zero_total_nonempty",
    ],
)
@pytest.mark.asyncio
async def test_identity_query_keeps_pagination_counts_order_and_budgets(variant):
    requests = []
    route = "/projects/17/merge_requests/728/versions"

    def handler(request):
        requests.append(request)
        first = request.url.params["page"] == "1"
        following = {"page_skip": "3", "page_repeat": "1"}.get(variant, "2")
        query = f"id=17&merge_request_iid=728&page={following}&per_page=100"
        headers = {
            "X-Page": "1" if first else "2",
            "X-Per-Page": "50" if variant == "per_page_mismatch" else "100",
            "X-Total": "102" if not first and variant == "total_changed" else "101",
            "X-Total-Pages": "3" if not first and variant == "last_changed" else "2",
            "X-Next-Page": following if first else "",
        }
        if first:
            headers["Link"] = f'<{ROOT}/api/v4{route}?{query}>; rel="next"'
        rows = [{"id": i} for i in range(1, 101)] if first else [{"id": 101}]
        if first and variant == "empty_next":
            rows = []
        if not first and variant == "duplicate":
            rows = [{"id": 1}]
        if first and variant == "zero_total_nonempty":
            headers["X-Total"] = "0"
            headers["X-Total-Pages"] = "0"
        return httpx.Response(200, json=rows, headers=headers)

    http = client(handler, max_pages=1 if variant == "page_budget" else 200)
    try:
        with pytest.raises(SnapshotError):
            await http.items(
                route, ReadBudget(5 if variant == "byte_budget" else 10000)
            )
        assert len(requests) == (
            2 if variant in {"duplicate", "total_changed", "last_changed"} else 1
        )
    finally:
        await http.close()


@pytest.mark.asyncio
async def test_discussions_noteable_id_is_path_iid():
    requests = []
    route = "/projects/1265/merge_requests/728/discussions"
    query = "id=1265&noteable_id=728&page=1&per_page=100"

    def handler(request):
        requests.append(request)
        return httpx.Response(
            200,
            json=[],
            headers={
                "X-Page": "1",
                "X-Per-Page": "100",
                "X-Total": "0",
                "X-Total-Pages": "1",
                "X-Next-Page": "",
                "X-Prev-Page": "",
                "Link": f'<{ROOT}/api/v4{route}?{query}>; rel="first", <{ROOT}/api/v4{route}?{query}>; rel="last"',
            },
        )

    http = client(handler)
    try:
        assert await http.items(route, ReadBudget(1000)) == []
        assert len(requests) == 1
    finally:
        await http.close()


@pytest.mark.asyncio
async def test_empty_first_page_zero_total_one_last_without_next():
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(
            200,
            json=[],
            headers={
                "X-Page": "1",
                "X-Per-Page": "100",
                "X-Total": "0",
                "X-Total-Pages": "1",
                "X-Next-Page": "",
                "X-Prev-Page": "",
            },
        )

    http = client(handler)
    try:
        assert (
            await http.items(
                "/projects/1265/merge_requests/728/discussions", ReadBudget(1000)
            )
            == []
        )
        assert len(requests) == 1
    finally:
        await http.close()


@pytest.mark.parametrize("relation", ["next", "last"])
@pytest.mark.parametrize(
    "variant",
    [
        "global_id",
        "versions",
        "pipelines",
        "labels",
        "conflicting_alias",
        "unknown_alias",
    ],
)
@pytest.mark.asyncio
async def test_noteable_identity_does_not_take_global_id_or_other_routes(
    relation, variant
):
    requests = []
    route = "/projects/1265/merge_requests/728/discussions"
    if variant in {"versions", "pipelines"}:
        route = f"/projects/1265/merge_requests/728/{variant}"
    if variant == "labels":
        route = "/projects/1265/labels"
    alias = "noteable_id=41474" if variant == "global_id" else "noteable_id=728"
    if variant == "conflicting_alias":
        alias += "&merge_request_iid=729"
    if variant == "unknown_alias":
        alias = "notable_id=728"
    page = "2" if relation == "next" else "1"
    query = f"id=1265&{alias}&page={page}&per_page=100"

    def handler(request):
        requests.append(request)
        return httpx.Response(
            200,
            json=[{"id": 1}],
            headers={"Link": f'<{ROOT}/api/v4{route}?{query}>; rel="{relation}"'},
        )

    http = client(handler)
    try:
        with pytest.raises(SnapshotError, match="invalid_pagination"):
            await http.items(route, ReadBudget(1000))
        assert len(requests) == 1
    finally:
        await http.close()


@pytest.mark.parametrize("last,link", [(0, False), (1, False), (1, True)])
@pytest.mark.parametrize("next_header", [None, ""])
@pytest.mark.asyncio
async def test_empty_first_page_zero_total_representations(last, link, next_header):
    requests = []
    route = "/projects/1265/merge_requests/728/discussions"

    def handler(request):
        requests.append(request)
        headers = {
            "X-Page": "1",
            "X-Per-Page": "100",
            "X-Total": "0",
            "X-Total-Pages": str(last),
        }
        if next_header is not None:
            headers["X-Next-Page"] = next_header
        if link:
            headers["Link"] = (
                f'<{ROOT}/api/v4{route}?id=1265&noteable_id=728&page=1&per_page=100>; rel="last"'
            )
        return httpx.Response(200, json=[], headers=headers)

    http = client(handler)
    try:
        assert await http.items(route, ReadBudget(1000)) == []
        assert len(requests) == 1
    finally:
        await http.close()


@pytest.mark.parametrize(
    "variant",
    [
        "nonempty",
        "nonzero_total",
        "last_two",
        "last_disagreement",
        "negative_total",
        "blank_total",
        "blank_last",
        "next_header_two",
        "next_header_zero",
        "next_header_space",
        "next_link_two",
        "next_link_one",
        "next_link_empty",
    ],
)
@pytest.mark.asyncio
async def test_empty_zero_total_one_last_does_not_hide_other_pages_or_inconsistency(
    variant,
):
    requests = []
    route = "/projects/1265/merge_requests/728/discussions"
    url = f"{ROOT}/api/v4{route}?id=1265&noteable_id=728&per_page=100&page="

    def handler(request):
        requests.append(request)
        headers = {
            "X-Page": "1",
            "X-Per-Page": "100",
            "X-Total": "0",
            "X-Total-Pages": "1",
            "X-Next-Page": "",
            "Link": f'<{url}1>; rel="last"',
        }
        rows = []
        if variant == "nonempty":
            rows = [{"id": 1}]
        if variant == "nonzero_total":
            headers["X-Total"] = "1"
        if variant == "last_two":
            headers["X-Total-Pages"] = "2"
            headers["Link"] = f'<{url}2>; rel="last"'
        if variant == "last_disagreement":
            headers["Link"] = f'<{url}2>; rel="last"'
        if variant == "negative_total":
            headers["X-Total"] = "-1"
        if variant == "blank_total":
            headers["X-Total"] = ""
        if variant == "blank_last":
            headers["X-Total-Pages"] = ""
        next_header = {
            "next_header_two": "2",
            "next_header_zero": "0",
            "next_header_space": " ",
        }.get(variant)
        if next_header is not None:
            headers["X-Next-Page"] = next_header
        if variant in {"next_link_two", "next_link_one", "next_link_empty"}:
            following = (
                ""
                if variant == "next_link_empty"
                else url + ("2" if variant == "next_link_two" else "1")
            )
            headers["Link"] += f', <{following}>; rel="next"'
        return httpx.Response(200, json=rows, headers=headers)

    http = client(handler)
    try:
        with pytest.raises(SnapshotError):
            await http.items(route, ReadBudget(1000))
        assert len(requests) == 1
    finally:
        await http.close()


@pytest.mark.asyncio
async def test_zero_total_one_last_on_later_empty_page_is_not_terminal_success():
    requests = []
    route = "/projects/1265/merge_requests/728/discussions"

    def handler(request):
        requests.append(request)
        if len(requests) == 1:
            return httpx.Response(200, json=[{"id": 1}], headers={"X-Next-Page": "2"})
        return httpx.Response(
            200,
            json=[],
            headers={
                "X-Page": "2",
                "X-Per-Page": "100",
                "X-Total": "0",
                "X-Total-Pages": "1",
                "X-Next-Page": "",
            },
        )

    http = client(handler)
    try:
        with pytest.raises(SnapshotError):
            await http.items(route, ReadBudget(1000))
        assert len(requests) == 2
    finally:
        await http.close()


@pytest.mark.parametrize("limit", ["pages", "bytes"])
@pytest.mark.asyncio
async def test_empty_zero_total_one_last_still_consumes_budgets(limit):
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(
            200,
            json=[],
            headers={
                "X-Page": "1",
                "X-Per-Page": "100",
                "X-Total": "0",
                "X-Total-Pages": "1",
                "X-Next-Page": "",
            },
        )

    http = client(handler, max_pages=1)
    try:
        budget = ReadBudget(1 if limit == "bytes" else 1000)
        budget.pages = 1 if limit == "pages" else 0
        with pytest.raises(
            SnapshotError,
            match="pagination_limit" if limit == "pages" else "snapshot_too_large",
        ):
            await http.items("/projects/1265/merge_requests/728/discussions", budget)
        assert len(requests) == (0 if limit == "pages" else 1)
    finally:
        await http.close()


@pytest.mark.asyncio
async def test_gitlab_labels_default_query_flags_on_single_page():
    requests = []
    route = "/projects/1265/labels"
    query = "id=1265&include_ancestor_groups=true&with_counts=false&page=1&per_page=100"

    def handler(request):
        requests.append(request)
        return httpx.Response(
            200,
            json=[{"id": 17}],
            headers={
                "X-Page": "1",
                "X-Per-Page": "100",
                "X-Total": "1",
                "X-Total-Pages": "1",
                "X-Next-Page": "",
                "X-Prev-Page": "",
                "Link": f'<{ROOT}/api/v4{route}?{query}>; rel="first", <{ROOT}/api/v4{route}?{query}>; rel="last"',
            },
        )

    http = client(handler)
    try:
        assert await http.items(route, ReadBudget(1000)) == [{"id": 17}]
        assert len(requests) == 1
    finally:
        await http.close()


@pytest.mark.parametrize("flag", ["include_ancestor_groups=true", "with_counts=false"])
@pytest.mark.asyncio
async def test_labels_default_flags_are_individually_optional(flag):
    requests = []
    route = "/projects/1265/labels"

    def handler(request):
        requests.append(request)
        return httpx.Response(
            200,
            json=[{"id": 1}],
            headers={
                "Link": f'<{ROOT}/api/v4{route}?id=1265&{flag}&page=1&per_page=100>; rel="last"'
            },
        )

    http = client(handler)
    try:
        assert await http.items(route, ReadBudget(1000)) == [{"id": 1}]
        assert len(requests) == 1
    finally:
        await http.close()


@pytest.mark.parametrize("relation", ["next", "last"])
@pytest.mark.parametrize(
    "variant",
    [
        "ancestor_false",
        "counts_true",
        "duplicate_ancestor",
        "duplicate_counts",
        "blank_ancestor",
        "blank_counts",
        "unknown_filter",
        "versions",
        "discussions",
        "pipelines",
        "wrong_project",
        "duplicate_project",
        "duplicate_page",
        "duplicate_per_page",
    ],
)
@pytest.mark.asyncio
async def test_label_defaults_cannot_change_filters_or_other_routes(relation, variant):
    requests = []
    route = "/projects/1265/labels"
    if variant in {"versions", "discussions", "pipelines"}:
        route = f"/projects/1265/merge_requests/728/{variant}"
    page = "2" if relation == "next" else "1"
    query = f"id=1265&include_ancestor_groups=true&with_counts=false&page={page}&per_page=100"
    replacement = {
        "ancestor_false": (
            "include_ancestor_groups=true",
            "include_ancestor_groups=false",
        ),
        "counts_true": ("with_counts=false", "with_counts=true"),
        "duplicate_ancestor": (
            "include_ancestor_groups=true",
            "include_ancestor_groups=true&include_ancestor_groups=true",
        ),
        "duplicate_counts": (
            "with_counts=false",
            "with_counts=false&with_counts=false",
        ),
        "blank_ancestor": ("include_ancestor_groups=true", "include_ancestor_groups="),
        "blank_counts": ("with_counts=false", "with_counts="),
        "unknown_filter": ("id=1265&", "id=1265&search=other&"),
        "wrong_project": ("id=1265&", "id=1266&"),
        "duplicate_project": ("id=1265&", "id=1265&id=1265&"),
        "duplicate_page": (f"page={page}&", f"page={page}&page={page}&"),
        "duplicate_per_page": ("per_page=100", "per_page=100&per_page=100"),
    }
    if variant in replacement:
        query = query.replace(*replacement[variant])

    def handler(request):
        requests.append(request)
        return httpx.Response(
            200,
            json=[{"id": 1}],
            headers={"Link": f'<{ROOT}/api/v4{route}?{query}>; rel="{relation}"'},
        )

    http = client(handler)
    try:
        with pytest.raises(SnapshotError, match="invalid_pagination"):
            await http.items(route, ReadBudget(1000))
        assert len(requests) == 1
    finally:
        await http.close()
