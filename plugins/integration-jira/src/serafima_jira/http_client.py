"""HTTP client for Jira Server / Data Center REST API v2."""

from __future__ import annotations

from dataclasses import dataclass
from typing import cast

import httpx
from serafima_plugin_api import JsonObject, ServiceError
from serafima_plugin_sdk.http_pool import RotatingBearerJsonClient

from serafima_jira.contracts import JiraConfig

_FIELDS = (
    "summary,status,priority,issuetype,assignee,reporter,"
    "labels,components,updated,duedate,description,comment,project"
)


def _user_name(raw: object) -> str | None:
    if not isinstance(raw, dict):
        return None
    for field in ("displayName", "name", "key", "emailAddress"):
        value = raw.get(field)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _truncate(text: object, limit: int) -> str:
    if not isinstance(text, str):
        return ""
    cleaned = text.strip()
    if len(cleaned) <= limit:
        return cleaned
    if limit <= 3:
        return cleaned[:limit]
    return f"{cleaned[: limit - 3].rstrip()}..."


def _as_dict(value: object) -> dict[str, object]:
    return cast(dict[str, object], value) if isinstance(value, dict) else {}


def _as_list(value: object) -> list[object]:
    return cast(list[object], value) if isinstance(value, list) else []


def _normalize_issue(raw: object, config: JiraConfig, base_url: str) -> JsonObject:
    if not isinstance(raw, dict):
        raise ServiceError(
            "jira_bad_response", "Ответ Jira по задаче не является объектом", {}
        )
    key = raw.get("key")
    if not isinstance(key, str) or not key.strip():
        raise ServiceError(
            "jira_bad_response", "В ответе Jira отсутствует key задачи", {}
        )
    fields = _as_dict(raw.get("fields"))

    project = _as_dict(fields.get("project"))
    raw_project_key = project.get("key")
    project_key = (
        raw_project_key.strip()
        if isinstance(raw_project_key, str) and raw_project_key.strip()
        else key.split("-", 1)[0]
    )
    status_obj = _as_dict(fields.get("status"))
    priority_obj = _as_dict(fields.get("priority"))
    type_obj = _as_dict(fields.get("issuetype"))
    labels = [
        item.strip()
        for item in _as_list(fields.get("labels"))
        if isinstance(item, str) and item.strip()
    ]
    components = [
        cast(str, item.get("name")).strip()
        for item in _as_list(fields.get("components"))
        if isinstance(item, dict)
        and isinstance(item.get("name"), str)
        and cast(str, item.get("name")).strip()
    ]

    comments_out: list[JsonObject] = []
    comment_block = _as_dict(fields.get("comment"))
    if config.max_comments_per_issue > 0 and isinstance(
        comment_block.get("comments"), list
    ):
        raw_comments = _as_list(comment_block.get("comments"))[
            -config.max_comments_per_issue :
        ]
        for entry in raw_comments:
            if not isinstance(entry, dict):
                continue
            comments_out.append(
                {
                    "author": _user_name(entry.get("author")) or "Неизвестный автор",
                    "created": (
                        cast(str, entry.get("created"))
                        if isinstance(entry.get("created"), str)
                        else ""
                    ),
                    "body": _truncate(entry.get("body"), config.max_comment_chars),
                }
            )

    issue_key = key.strip()
    return {
        "issue_key": issue_key,
        "project_key": project_key,
        "summary": (
            cast(str, fields.get("summary")).strip()
            if isinstance(fields.get("summary"), str)
            else ""
        ),
        "status": (
            cast(str, status_obj.get("name")).strip()
            if isinstance(status_obj.get("name"), str)
            else ""
        ),
        "priority": (
            cast(str, priority_obj.get("name")).strip()
            if isinstance(priority_obj.get("name"), str)
            else ""
        ),
        "issue_type": (
            cast(str, type_obj.get("name")).strip()
            if isinstance(type_obj.get("name"), str)
            else ""
        ),
        "due_date": (
            cast(str, fields["duedate"])
            if isinstance(fields.get("duedate"), str)
            else None
        ),
        "assignee": _user_name(fields.get("assignee")),
        "reporter": _user_name(fields.get("reporter")),
        "labels": labels,
        "components": components,
        "updated": (
            cast(str, fields.get("updated")).strip()
            if isinstance(fields.get("updated"), str)
            else ""
        ),
        "browse_url": f"{base_url}/browse/{issue_key}",
        "description": _truncate(
            fields.get("description"), config.max_description_chars
        ),
        "comments": comments_out,
    }


@dataclass(frozen=True)
class JiraSearchPage:
    issues: list[JsonObject]
    next_offset: int | None
    complete: bool


class JiraHttpClient(RotatingBearerJsonClient):
    def __init__(
        self,
        config: JiraConfig,
        token: str | None,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        super().__init__(
            error_prefix="jira",
            service_label="Jira",
            base_url=config.base_url,
            token=token,
            ca_file=config.ca_file,
            connect_timeout_seconds=config.connect_timeout_seconds,
            request_timeout_seconds=config.request_timeout_seconds,
            max_response_bytes=config.max_response_bytes,
            transport=transport,
        )
        self._config = config

    async def check_connection(self) -> JsonObject:
        raw, base_url = await self._get_json("/rest/api/2/myself")
        return {
            "ok": True,
            "account": _user_name(raw) or "Пользователь Jira",
            "base_url": base_url,
        }

    async def get_issue(self, issue_key: str) -> JsonObject:
        raw, base_url = await self._get_json(
            f"/rest/api/2/issue/{issue_key}", params={"fields": _FIELDS}
        )
        return _normalize_issue(raw, self._config, base_url)

    async def add_comment(self, issue_key: str, body: str) -> JsonObject:
        raw, base_url = await self._request_json(
            "POST",
            f"/rest/api/2/issue/{issue_key}/comment",
            json_body={"body": body},
        )
        comment_id = raw.get("id")
        return {
            "status": "ok",
            "issue_key": issue_key,
            "comment_id": str(comment_id) if comment_id is not None else "",
            "url": f"{base_url}/browse/{issue_key}",
        }

    async def search(self, jql: str, *, limit: int) -> list[JsonObject]:
        return (await self.search_page(jql, limit=limit)).issues

    async def search_page(
        self, jql: str, *, limit: int, offset: int = 0
    ) -> JiraSearchPage:
        raw, base_url = await self._get_json(
            "/rest/api/2/search",
            params={
                "jql": jql,
                "startAt": offset,
                "maxResults": limit,
                "fields": _FIELDS,
            },
        )
        issues = raw.get("issues")
        if not isinstance(issues, list):
            raise ServiceError(
                "jira_bad_response",
                "В ответе Jira search отсутствует список issues",
                {},
            )
        total = raw.get("total")
        start = raw.get("startAt", offset)
        if (
            type(start) is not int
            or start != offset
            or (total is not None and (type(total) is not int or total < 0))
        ):
            raise ServiceError(
                "jira_bad_response", "Некорректные границы страницы Jira", {}
            )
        end = offset + len(issues)
        if isinstance(total, int):
            more = end < total
            complete = offset == 0 and end == total
        else:
            # A shorter page alone may be a server-side cap. Without metadata
            # its members can be published, but absences cannot close cards.
            reported_limit = raw.get("maxResults")
            is_last = raw.get("isLast")
            complete = offset == 0 and (
                is_last is True
                or (type(reported_limit) is int and 0 <= len(issues) < reported_limit)
            )
            more = (
                bool(issues)
                and not complete
                and is_last is not True
                and "startAt" in raw
            )
        if more and not issues:
            raise ServiceError(
                "jira_bad_response", "Jira вернула пустую промежуточную страницу", {}
            )
        return JiraSearchPage(
            [_normalize_issue(item, self._config, base_url) for item in issues],
            end if more else None,
            complete,
        )
