"""Bounded project discovery with fixed filters and canonical GitLab identities."""

from __future__ import annotations

import re
from dataclasses import asdict
from urllib.parse import parse_qs, quote, unquote, urljoin, urlsplit

import httpx
from pydantic import Field
from serafima_plugin_api import JsonObject, ServiceError

from .domain.models import Revision
from .domain.ports import SnapshotError
from .infrastructure.dto import (
    ApiModel,
    DiffRefs,
    Identifier,
    MergeRequestData,
    MrParticipants,
    Sha,
)
from .infrastructure.http import ReadBudget, origin
from .infrastructure.reader import GitLabSnapshotReader, validated, version_matches
from .watch_contracts import (
    WatchRelation,
    bad,
    canonical_sha256,
    identifier,
    project_ref,
    revision,
    text,
)

LINK_DEFAULTS = {"with_labels_details": "false", "with_merge_status_recheck": "false"}
FILTERS = {
    "state": "opened",
    "scope": "all",
    "order_by": "created_at",
    "sort": "asc",
    "per_page": "100",
}


class ProjectIdentity(ApiModel):
    id: Identifier
    path_with_namespace: str = Field(min_length=1, max_length=512)
    web_url: str = Field(min_length=1, max_length=2048)


class ListedMr(MrParticipants):
    id: Identifier
    iid: Identifier
    project_id: Identifier
    state: str
    target_project_id: Identifier | None = None
    source_project_id: Identifier | None = None
    sha: Sha | None = None
    diff_refs: DiffRefs | None = None
    title: str = ""
    web_url: str | None = None
    updated_at: str | None = None


class WatchReader:
    def __init__(self, reader: GitLabSnapshotReader) -> None:
        self.reader = reader
        self.http = reader.http

    async def account(self) -> JsonObject:
        return self.checked_account(await self.reader.check_connection())

    @staticmethod
    def checked_account(user: JsonObject) -> JsonObject:
        try:
            return {
                "user_id": identifier(user["user_id"]),
                "username": text(user["username"], 255),
            }
        except ServiceError as exc:
            raise SnapshotError("invalid_response") from exc

    async def configure(self, url: str) -> tuple[JsonObject, int | None]:
        parsed = urlsplit(url)
        base = str(httpx.URL(self.reader.config.base_url)).rstrip("/")
        prefix = urlsplit(base).path.rstrip("/")
        if (
            parsed.scheme != "https"
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
            or origin(url) != origin(base)
            or not parsed.path.startswith(prefix + "/")
        ):
            raise bad()
        relative = unquote(parsed.path[len(prefix) :]).rstrip("/")
        match = re.fullmatch(r"/(.+?)(?:/-/merge_requests/([1-9][0-9]*))?", relative)
        if match is None:
            raise bad()
        candidate = project_ref(
            {"instance_url": base, "project_id": 1, "path_with_namespace": match[1]}
        )
        raw, _ = await self.http.json(
            "/projects/" + quote(match[1], safe=""), ReadBudget(2 * 1024 * 1024)
        )
        project = validated(ProjectIdentity, raw)
        if (
            project.path_with_namespace != match[1]
            or project.web_url != base + "/" + match[1]
        ):
            raise SnapshotError("identity_mismatch")
        candidate["project_id"] = identifier(project.id)
        seed = identifier(int(match[2])) if match[2] else None
        if seed is not None:
            mr = await self.reader._mr(project.id, seed, ReadBudget(2 * 1024 * 1024))
            if (
                mr.web_url != project.web_url + f"/-/merge_requests/{seed}"
                or mr.state != "opened"
            ):
                raise SnapshotError("identity_mismatch")
        return candidate, seed

    @staticmethod
    def projection(project: JsonObject, mr: MergeRequestData | ListedMr) -> dict:
        expected_url = (
            str(project["instance_url"])
            + "/"
            + str(project["path_with_namespace"])
            + f"/-/merge_requests/{mr.iid}"
        )
        if (
            mr.project_id != project["project_id"]
            or mr.target_project_id not in (None, project["project_id"])
            or mr.web_url not in (None, expected_url)
            or mr.state != "opened"
        ):
            raise SnapshotError("identity_mismatch")
        try:
            mr.title.encode("utf-8")
            identifier(mr.id)
            identifier(mr.iid)
            if len(mr.title) > 500:
                raise ValueError("title limit")
        except (UnicodeError, ValueError, ServiceError) as exc:
            raise SnapshotError("invalid_response") from exc
        refs = mr.diff_refs.model_dump() if mr.diff_refs else None
        head = mr.sha
        if refs is not None and head is not None and refs["head_sha"] != head:
            head, refs = None, None
        identity = {
            "project_id": mr.project_id,
            "mr_iid": mr.iid,
            "source_project_id": mr.source_project_id,
            "target_project_id": project["project_id"],
            "head_sha": head,
            "diff_refs": refs,
        }
        updated = getattr(mr, "updated_at", None)
        if updated is not None and len(updated) > 128:
            raise SnapshotError("invalid_response")
        return {
            "mr_iid": mr.iid,
            "mr_url": expected_url,
            "title": mr.title or f"MR !{mr.iid}",
            "fingerprint": canonical_sha256(identity),
            "head_sha": head,
            "diff_refs": refs,
            "updated_at": updated,
        }

    def _link(
        self,
        current: str,
        link: str,
        path: str,
        project_id: int | None,
        filters: dict[str, str] | None = None,
    ) -> tuple[str, int]:
        url = self.http._checked_url(urljoin(current, link), path)
        filters = filters if filters is not None else FILTERS
        values = parse_qs(urlsplit(url).query, keep_blank_values=True)
        if (
            set(values) - {*filters, *LINK_DEFAULTS, "page", "id"}
            or any(values.get(key) != [value] for key, value in filters.items())
            or any(
                values[key] != [expected]
                for key, expected in LINK_DEFAULTS.items()
                if key in values
            )
            or (
                "id" in values
                and (project_id is None or values["id"] != [str(project_id)])
            )
            or len(values.get("page", [])) != 1
            or not values["page"][0].isdecimal()
        ):
            raise SnapshotError("invalid_pagination")
        page = int(values["page"][0])
        if not 1 <= page <= 10:
            raise SnapshotError("pagination_limit")
        return url, page

    async def list_open(self, project: JsonObject) -> list[dict]:
        project = project_ref(project)
        route = f"/projects/{project['project_id']}/merge_requests"
        return await self._list(route, FILTERS, project)

    @staticmethod
    def relation(mr: MrParticipants, user_id: int) -> WatchRelation | None:
        if mr.author is not None and mr.author.id == user_id:
            return WatchRelation.AUTHOR
        if any(actor.id == user_id for actor in (*mr.assignees, *mr.reviewers)):
            return WatchRelation.ASSIGNED
        return None

    async def list_scope(self, policy: dict) -> list[dict]:
        merged: dict[tuple[int, int], dict] = {}
        for project in policy["projects"]:
            for row in await self.list_open(project):
                merged[(project["project_id"], row["mr_iid"])] = {
                    **row,
                    "project": project,
                    "relation": WatchRelation.PROJECT,
                }
        if policy["discover_account"]:
            for row in await self.list_account(policy["account"]["user_id"]):
                merged.setdefault((row["project"]["project_id"], row["mr_iid"]), row)
        if len(merged) > 1000:
            raise SnapshotError("pagination_limit")
        return list(merged.values())

    async def list_account(self, user_id: int) -> list[dict]:
        rows: dict[tuple[int, int], dict] = {}
        for field in ("author_id", "assignee_id", "reviewer_id"):
            for row in await self._list(
                "/merge_requests", {**FILTERS, field: str(user_id)}, None, user_id
            ):
                key = (row["project"]["project_id"], row["mr_iid"])
                if key in rows and rows[key]["fingerprint"] != row["fingerprint"]:
                    raise SnapshotError("pagination_changed")
                rows[key] = row
        return list(rows.values())

    async def _list(
        self,
        route: str,
        filters: dict[str, str],
        project: JsonObject | None,
        user_id: int | None = None,
    ) -> list[dict]:

        def page_url(number: int) -> str:
            return (
                self.http.api_url
                + route
                + "?"
                + str(httpx.QueryParams({**filters, "page": str(number)}))
            )

        url = page_url(1)
        path = httpx.URL(url).path
        budget = ReadBudget(min(self.reader.config.max_snapshot_bytes, 2 * 1024 * 1024))
        rows: list[dict] = []
        seen: set[tuple[int, int]] = set()
        total: int | None = None
        last: int | None = None
        for page in range(1, min(self.reader.config.max_pages, 10) + 1):
            value, headers = await self.http.json(url, budget, absolute=True)
            if not isinstance(value, list) or len(value) > 100:
                raise SnapshotError("invalid_response")
            for raw in value:
                mr = validated(ListedMr, raw)
                key = (mr.project_id, mr.iid)
                if key in seen:
                    raise SnapshotError("pagination_changed")
                seen.add(key)
                if project is not None:
                    rows.append(self.projection(project, mr))
                    continue
                base = str(httpx.URL(self.reader.config.base_url)).rstrip("/")
                prefix = base + "/"
                suffix = f"/-/merge_requests/{mr.iid}"
                if (
                    not mr.web_url
                    or not mr.web_url.startswith(prefix)
                    or not mr.web_url.endswith(suffix)
                ):
                    raise SnapshotError("identity_mismatch")
                target = project_ref(
                    {
                        "instance_url": base,
                        "project_id": mr.project_id,
                        "path_with_namespace": mr.web_url[len(prefix) : -len(suffix)],
                    }
                )
                relation = self.relation(mr, identifier(user_id))
                if relation is None:
                    raise SnapshotError("identity_mismatch")
                rows.append(
                    {
                        **self.projection(target, mr),
                        "project": target,
                        "relation": relation,
                    }
                )
            links: dict[str, tuple[str, int]] = {}
            header = headers.get("link", "")
            if len(header) > 8192:
                raise SnapshotError("invalid_pagination")
            for part in header.split(",") if header else []:
                match = re.fullmatch(
                    r'\s*<([^>]+)>\s*;\s*rel="?(first|prev|next|last)"?\s*', part
                )
                if match is None or match[2] in links:
                    raise SnapshotError("invalid_pagination")
                links[match[2]] = self._link(
                    url,
                    match[1],
                    path,
                    identifier(project["project_id"]) if project is not None else None,
                    filters,
                )

            def number(name: str) -> int | None:
                return self.http._page_header(headers, name)

            if number("x-page") not in (None, page) or number("x-per-page") not in (
                None,
                100,
            ):
                raise SnapshotError("invalid_pagination")
            next_total = number("x-total")
            next_last = number("x-total-pages")
            if "last" in links:
                if next_last not in (None, links["last"][1]):
                    raise SnapshotError("invalid_pagination")
                next_last = links["last"][1]
            if next_total is not None:
                if total not in (None, next_total):
                    raise SnapshotError("pagination_changed")
                total = next_total
            if next_last is not None:
                if last not in (None, next_last):
                    raise SnapshotError("pagination_changed")
                last = next_last
            if total is not None and total > 1000 or last is not None and last > 10:
                raise SnapshotError("pagination_limit")
            empty_first = (
                page == 1
                and not rows
                and total == 0
                and last in (0, 1)
                and "next" not in links
                and headers.get("x-next-page") in (None, "")
            )
            if (
                total is not None
                and last is not None
                and last != (total + 99) // 100
                and not empty_first
            ):
                raise SnapshotError("invalid_pagination")
            following = headers.get("x-next-page")
            if "next" in links:
                url, next_page = links["next"]
                if following is not None and following != str(next_page):
                    raise SnapshotError("invalid_pagination")
            elif following:
                following_page = number("x-next-page")
                if following_page is None:
                    raise SnapshotError("invalid_pagination")
                next_page = following_page
                url = page_url(next_page)
            else:
                if following is None and total is None and last is None:
                    raise SnapshotError("incomplete_listing")
                if (
                    total is not None
                    and total != len(rows)
                    or last is not None
                    and last not in ((0, 1) if not rows else (page,))
                ):
                    raise SnapshotError("pagination_changed")
                return rows
            if (
                next_page != page + 1
                or not value
                or last is not None
                and next_page > last
            ):
                raise SnapshotError("invalid_pagination")
        raise SnapshotError("pagination_limit")

    async def verify_target(self, item: dict, policy: dict) -> None:
        project = item["project"]
        pin = item["revision"]
        user_id = policy["account"]["user_id"]
        if (await self.account())["user_id"] != user_id:
            raise SnapshotError("account_changed")
        budget = ReadBudget(min(self.reader.config.max_snapshot_bytes, 2 * 1024 * 1024))
        mr = await self.reader._mr(project["project_id"], item["mr_iid"], budget)
        current = self.projection(project, mr)
        if (
            current["mr_url"] != item["mr_url"]
            or current["head_sha"] != pin["head_sha"]
            or current["diff_refs"]
            != {key: pin[key] for key in ("base_sha", "start_sha", "head_sha")}
            or mr.source_project_id != pin["source_project_id"]
        ):
            raise SnapshotError("revision_changed")
        versions = await self.reader._versions(mr.project_id, mr.iid, budget)
        observed = next((v for v in versions if version_matches(mr, v)), None)
        if observed is None or observed.id != pin["version_id"]:
            raise SnapshotError("revision_changed")
        if project in policy["projects"]:
            return
        relation = self.relation(mr, user_id)
        if not policy["discover_account"] or not (
            relation == WatchRelation.AUTHOR
            or relation == WatchRelation.ASSIGNED
            and item.get("approved_by_owner")
        ):
            raise SnapshotError("watch_changed")

    async def resolve(self, project: JsonObject, expected: dict) -> JsonObject:
        budget = ReadBudget(min(self.reader.config.max_snapshot_bytes, 2 * 1024 * 1024))
        mr = await self.reader._mr(
            identifier(project["project_id"]), expected["mr_iid"], budget
        )
        observed = self.projection(project, mr)
        if (
            expected["head_sha"] is not None
            and observed["head_sha"] != expected["head_sha"]
            or expected["diff_refs"] is not None
            and observed["diff_refs"] != expected["diff_refs"]
        ):
            raise SnapshotError("revision_changed")
        versions = await self.reader._versions(mr.project_id, mr.iid, budget)
        selected = next((v for v in versions if version_matches(mr, v)), None)
        if selected is None or mr.diff_refs is None:
            raise SnapshotError("revision_unavailable")
        try:
            return revision(
                asdict(
                    Revision(
                        mr.project_id,
                        mr.iid,
                        mr.source_project_id,
                        mr.target_project_id,
                        selected.id,
                        mr.diff_refs.base_sha,
                        mr.diff_refs.start_sha,
                        mr.diff_refs.head_sha,
                    )
                )
            )
        except ServiceError as exc:
            raise SnapshotError("invalid_response") from exc
