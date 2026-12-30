"""HTTP client for Sentry REST API v0 with honest scope probe and redirect guard."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import cast

import httpx
from serafima_plugin_api import JsonObject, JsonValue, ServiceError
from serafima_plugin_sdk.contracts.action_gate import ActionNotAppliedError
from serafima_plugin_sdk.http_pool import RotatingBearerJsonClient

from serafima_sentry.contracts import SentryConfig


def _as_dict(value: object) -> dict[str, object]:
    return cast(dict[str, object], value) if isinstance(value, dict) else {}


def _as_list(value: object) -> list[object]:
    return cast(list[object], value) if isinstance(value, list) else []


def _truncate(text: object, limit: int) -> str:
    if not isinstance(text, str):
        return ""
    cleaned = text.replace("\u2014", "-").replace("\u2013", "-").strip()
    if len(cleaned) <= limit:
        return cleaned
    if limit <= 3:
        return cleaned[:limit]
    return f"{cleaned[: limit - 3].rstrip()}..."


def _safe_int(value: object) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return 0


def _user_name(raw: object) -> str | None:
    if not isinstance(raw, dict):
        return None
    for field in ("name", "username", "email", "id"):
        value = raw.get(field)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _normalize_issue(raw: object, config: SentryConfig, base_url: str) -> JsonObject:
    if not isinstance(raw, dict):
        raise ServiceError(
            "sentry_bad_response", "Ответ Sentry по issue не является объектом", {}
        )
    raw_id = raw.get("id")
    if isinstance(raw_id, int) and not isinstance(raw_id, bool):
        issue_id = str(raw_id)
    elif isinstance(raw_id, str) and raw_id.strip():
        issue_id = raw_id.strip()
    else:
        raise ServiceError(
            "sentry_bad_response", "В ответе Sentry отсутствует id issue", {}
        )

    project_obj = _as_dict(raw.get("project"))
    project_slug = (
        cast(str, project_obj.get("slug")).strip()
        if isinstance(project_obj.get("slug"), str)
        and cast(str, project_obj.get("slug")).strip()
        else ""
    )
    project_name = (
        cast(str, project_obj.get("name")).strip()
        if isinstance(project_obj.get("name"), str)
        and cast(str, project_obj.get("name")).strip()
        else project_slug
    )

    short_id = (
        cast(str, raw.get("shortId")).strip()
        if isinstance(raw.get("shortId"), str) and cast(str, raw.get("shortId")).strip()
        else issue_id
    )
    permalink = (
        cast(str, raw.get("permalink")).strip()
        if isinstance(raw.get("permalink"), str)
        and cast(str, raw.get("permalink")).strip()
        else f"{base_url}/issues/{issue_id}/"
    )

    metadata_raw = _as_dict(raw.get("metadata"))
    metadata: JsonObject = {}
    for key in ("type", "value", "filename", "function"):
        val = metadata_raw.get(key)
        if isinstance(val, str) and val.strip():
            metadata[key] = _truncate(val, config.max_text_chars)

    status_details_raw = _as_dict(raw.get("statusDetails"))
    status_details: JsonObject = {}
    for key, val in status_details_raw.items():
        if isinstance(val, (str, int, float, bool)) or val is None:
            status_details[key] = val

    return {
        "issue_id": issue_id,
        "short_id": short_id,
        "title": _truncate(raw.get("title"), 300),
        "culprit": _truncate(raw.get("culprit"), 300),
        "level": (
            cast(str, raw.get("level")).strip().lower()
            if isinstance(raw.get("level"), str)
            else ""
        ),
        "status": (
            cast(str, raw.get("status")).strip().lower()
            if isinstance(raw.get("status"), str)
            else ""
        ),
        "substatus": (
            cast(str, raw.get("substatus")).strip().lower()
            if isinstance(raw.get("substatus"), str)
            else ""
        ),
        "is_unhandled": bool(raw.get("isUnhandled", False)),
        "is_bookmarked": bool(raw.get("isBookmarked", False)),
        "is_public": bool(raw.get("isPublic", False)),
        "has_seen": bool(raw.get("hasSeen", False)),
        "count": _safe_int(raw.get("count")),
        "user_count": _safe_int(raw.get("userCount")),
        "first_seen": (
            cast(str, raw.get("firstSeen")).strip()
            if isinstance(raw.get("firstSeen"), str)
            else ""
        ),
        "last_seen": (
            cast(str, raw.get("lastSeen")).strip()
            if isinstance(raw.get("lastSeen"), str)
            else ""
        ),
        "project_slug": project_slug,
        "project_name": project_name,
        "assigned_to": _user_name(raw.get("assignedTo")),
        "permalink": permalink,
        "metadata": metadata,
        "status_details": status_details,
    }


def _normalize_event(raw: object, issue_id: str, config: SentryConfig) -> JsonObject:
    if not isinstance(raw, dict):
        raise ServiceError(
            "sentry_bad_response", "Ответ Sentry по событию не является объектом", {}
        )
    event_id = raw.get("eventID") or raw.get("id") or ""
    event_id_str = str(event_id).strip() if event_id is not None else ""

    release_raw = raw.get("release")
    if isinstance(release_raw, dict):
        release = (
            cast(str, release_raw.get("version")).strip()
            if isinstance(release_raw.get("version"), str)
            else ""
        )
    elif isinstance(release_raw, str):
        release = release_raw.strip()
    else:
        release = ""

    tags_out: list[JsonValue] = []
    environment = ""
    for tag in _as_list(raw.get("tags"))[:40]:
        if not isinstance(tag, dict):
            continue
        key = tag.get("key")
        val = tag.get("value")
        if isinstance(key, str) and isinstance(val, str):
            clean_key = key.strip()
            clean_val = _truncate(val, 200)
            if clean_key == "environment" and not environment:
                environment = clean_val
            tags_out.append({"key": clean_key, "value": clean_val})

    exceptions_out: list[JsonValue] = []
    breadcrumbs_out: list[JsonValue] = []
    for entry in _as_list(raw.get("entries")):
        if not isinstance(entry, dict):
            continue
        entry_type = entry.get("type")
        data = _as_dict(entry.get("data"))
        if entry_type == "exception":
            for exc in _as_list(data.get("values"))[:5]:
                if not isinstance(exc, dict):
                    continue
                st = _as_dict(exc.get("stacktrace"))
                raw_frames = _as_list(st.get("frames"))[-config.max_event_frames :]
                frames_out: list[JsonValue] = []
                for frame in raw_frames:
                    if not isinstance(frame, dict):
                        continue
                    frames_out.append(
                        {
                            "filename": _truncate(
                                frame.get("filename") or frame.get("absPath"), 200
                            ),
                            "function": _truncate(frame.get("function"), 120),
                            "line_no": (
                                frame.get("lineNo")
                                if isinstance(frame.get("lineNo"), int)
                                else None
                            ),
                            "in_app": bool(frame.get("inApp", False)),
                        }
                    )
                exceptions_out.append(
                    {
                        "type": _truncate(exc.get("type"), 200),
                        "value": _truncate(exc.get("value"), config.max_text_chars),
                        "frames": frames_out,
                    }
                )
        elif entry_type == "breadcrumbs" and config.max_event_breadcrumbs > 0:
            raw_crumbs = _as_list(data.get("values"))[-config.max_event_breadcrumbs :]
            for crumb in raw_crumbs:
                if not isinstance(crumb, dict):
                    continue
                breadcrumbs_out.append(
                    {
                        "timestamp": (
                            cast(str, crumb.get("timestamp")).strip()
                            if isinstance(crumb.get("timestamp"), str)
                            else ""
                        ),
                        "category": _truncate(crumb.get("category"), 80),
                        "level": _truncate(crumb.get("level"), 32),
                        "message": _truncate(crumb.get("message"), 300),
                    }
                )

    return {
        "event_id": event_id_str,
        "issue_id": issue_id,
        "title": _truncate(raw.get("title"), 300),
        "message": _truncate(raw.get("message"), config.max_text_chars),
        "date_created": (
            cast(str, raw.get("dateCreated")).strip()
            if isinstance(raw.get("dateCreated"), str)
            else ""
        ),
        "platform": _truncate(raw.get("platform"), 64),
        "release": _truncate(release, 160),
        "environment": environment,
        "tags": tags_out,
        "exceptions": exceptions_out,
        "breadcrumbs": breadcrumbs_out,
    }


@dataclass(frozen=True)
class IssuePage:
    issues: list[JsonObject]
    complete: bool
    next_cursor: str | None


class SentryHttpClient(RotatingBearerJsonClient):
    def __init__(
        self,
        config: SentryConfig,
        token: str | None,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        super().__init__(
            error_prefix="sentry",
            service_label="Sentry",
            base_url=config.base_url,
            token=token,
            ca_file=config.ca_file,
            connect_timeout_seconds=config.connect_timeout_seconds,
            request_timeout_seconds=config.request_timeout_seconds,
            max_response_bytes=config.max_response_bytes,
            transport=transport,
        )
        self._config = config

    async def _get_json_list(
        self, path: str, *, params: dict[str, str | int] | None = None
    ) -> tuple[list[object], str, dict[str, str] | None]:
        raw_buf = bytearray()
        try:
            async with self._lease_client() as (client, token, base_url):
                async with client.stream(
                    "GET",
                    path,
                    params=params,
                    headers={"Authorization": f"Bearer {token}"},
                ) as response:
                    status = response.status_code
                    if 300 <= status < 400:
                        raise ServiceError(
                            "sentry_auth_redirect",
                            "Сервер Sentry вернул перенаправление",
                            {},
                        )
                    if status == 401:
                        raise ServiceError(
                            "sentry_auth_failed",
                            "Сервер Sentry не принял токен доступа",
                            {},
                        )
                    if status == 403:
                        raise ServiceError(
                            "sentry_access_denied",
                            "Нет доступа к ресурсу Sentry",
                            {},
                        )
                    if status == 404:
                        raise ServiceError(
                            "sentry_not_found",
                            "Ресурс Sentry не найден",
                            {},
                        )
                    if status == 429:
                        raise ServiceError(
                            "sentry_rate_limited",
                            "Сервер Sentry ограничил частоту запросов",
                            {},
                        )
                    if status >= 400:
                        raise ServiceError(
                            "sentry_unavailable",
                            f"Сервер Sentry вернул HTTP {status}",
                            {},
                        )
                    content_length = response.headers.get("content-length")
                    if content_length is not None and content_length.isdigit():
                        if int(content_length) > self._max_response_bytes:
                            raise ServiceError(
                                "sentry_response_too_large",
                                "Ответ Sentry превышает лимит размера",
                                {},
                            )
                    async for chunk in response.aiter_bytes():
                        if len(raw_buf) + len(chunk) > self._max_response_bytes:
                            raise ServiceError(
                                "sentry_response_too_large",
                                "Ответ Sentry превышает лимит размера",
                                {},
                            )
                        raw_buf.extend(chunk)
        except ServiceError:
            raise
        except httpx.TimeoutException as exc:
            raise ServiceError(
                "sentry_timeout",
                "Превышено время ожидания ответа от Sentry",
                {},
            ) from exc
        except (httpx.HTTPError, RuntimeError) as exc:
            raise ServiceError(
                "sentry_unavailable",
                "Не удалось выполнить запрос к Sentry",
                {},
            ) from exc

        try:
            parsed = json.loads(bytes(raw_buf).decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise ServiceError(
                "sentry_bad_response",
                "Сервер Sentry вернул некорректный JSON",
                {},
            ) from exc
        if not isinstance(parsed, list):
            raise ServiceError(
                "sentry_bad_response",
                "Ответ Sentry должен быть JSON-массивом",
                {},
            )
        return cast(list[object], parsed), base_url, response.links.get("next")

    async def probe(self) -> JsonObject:
        raw, base_url = await self._get_json("/api/0/")
        account = _user_name(raw.get("user")) or "Пользователь Sentry"
        version = raw.get("version") if isinstance(raw.get("version"), str) else ""

        auth = raw.get("auth")
        raw_scopes = auth.get("scopes") if isinstance(auth, dict) else None
        if isinstance(raw_scopes, list) and all(
            isinstance(item, str) for item in raw_scopes
        ):
            scopes = sorted(
                {item.strip() for item in cast(list[str], raw_scopes) if item.strip()}
            )
            scopes_known = True
            has_event_read: bool | None = any(
                scope in scopes
                for scope in ("event:read", "event:write", "event:admin")
            )
            has_event_write: bool | None = any(
                scope in scopes for scope in ("event:write", "event:admin")
            )
            if has_event_write:
                scopes_message = (
                    "Токен подтверждён: доступны права чтения и записи событий"
                    " (event:write/event:admin)."
                )
            elif has_event_read:
                scopes_message = (
                    "Токен подтверждён: доступно чтение событий (event:read),"
                    " право event:write отсутствует."
                )
            else:
                scopes_message = (
                    "Токен подтверждён, но в auth.scopes отсутствуют"
                    " event:read и event:write."
                )
        else:
            scopes = []
            scopes_known = False
            has_event_read = None
            has_event_write = None
            scopes_message = (
                "Sentry не вернул список auth.scopes - права токена не установлены."
            )

        return {
            "ok": True,
            "account": account,
            "base_url": base_url,
            "version": version,
            "scopes": cast(list[JsonValue], scopes),
            "scopes_known": scopes_known,
            "has_event_read": has_event_read,
            "has_event_write": has_event_write,
            "scopes_message": scopes_message,
        }

    async def list_issues(
        self,
        organization: str,
        *,
        project: str | None = None,
        query: str | None = None,
        limit: int = 20,
    ) -> list[JsonObject]:
        return (
            await self.issues_page(
                organization, project=project, query=query, limit=limit
            )
        ).issues

    async def issues_page(
        self,
        organization: str,
        *,
        project: str | None,
        query: str | None,
        limit: int,
        cursor: str | None = None,
    ) -> IssuePage:
        path = (
            f"/api/0/projects/{organization}/{project}/issues/"
            if project
            else f"/api/0/organizations/{organization}/issues/"
        )
        params: dict[str, str | int] = {"limit": limit}
        if query:
            params["query"] = query
        if cursor is not None:
            params["cursor"] = cursor
        raw_items, base_url, next_link = await self._get_json_list(path, params=params)
        issues = [_normalize_issue(item, self._config, base_url) for item in raw_items]
        if next_link is None:
            return IssuePage(issues, len(issues) < limit, None)
        if next_link.get("results") == "false":
            return IssuePage(issues, True, None)
        next_cursor = next_link.get("cursor")
        if not next_cursor:
            raw_next_url = next_link.get("url", "")
            try:
                next_cursor = httpx.URL(raw_next_url).params.get("cursor")
            except httpx.InvalidURL:
                next_cursor = None
        return IssuePage(issues, False, next_cursor)

    async def get_issue(self, issue_id: str) -> JsonObject:
        raw, base_url = await self._get_json(f"/api/0/issues/{issue_id}/")
        return _normalize_issue(raw, self._config, base_url)

    async def get_latest_event(self, issue_id: str) -> JsonObject:
        raw, _ = await self._get_json(f"/api/0/issues/{issue_id}/events/latest/")
        return _normalize_event(raw, issue_id, self._config)

    async def update_issue(self, issue_id: str, payload: JsonObject) -> JsonObject:
        try:
            raw, base_url = await self._request_json(
                "PUT",
                f"/api/0/issues/{issue_id}/",
                json_body=payload,
            )
        except ServiceError as exc:
            if exc.code == "sentry_access_denied":
                raise ActionNotAppliedError(
                    "sentry_access_denied",
                    "Sentry отклонил изменение issue (HTTP 403): возможно,"
                    " у токена отсутствует scope event:write или недостаточно"
                    " прав на проект. Выполните проверку подключения.",
                    {"http_status": 403},
                ) from exc
            raise
        return _normalize_issue(raw, self._config, base_url)
