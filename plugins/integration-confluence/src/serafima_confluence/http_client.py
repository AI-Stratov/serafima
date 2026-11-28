"""Read-only HTTP client for Confluence Server / Data Center REST API."""

from __future__ import annotations

from html.parser import HTMLParser
from typing import cast

import httpx
from serafima_plugin_api import JsonObject, ServiceError
from serafima_plugin_sdk.http_pool import RotatingBearerJsonClient

from serafima_confluence.contracts import ConfluenceConfig


class _HtmlTextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style"):
            self._skip += 1
        elif tag in ("p", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "div"):
            self._parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style") and self._skip > 0:
            self._skip -= 1

    def handle_data(self, data: str) -> None:
        if self._skip == 0 and data:
            self._parts.append(data)

    def text(self) -> str:
        joined = "".join(self._parts)
        lines = [" ".join(line.split()) for line in joined.splitlines()]
        return "\n".join(line for line in lines if line).replace("\u2014", "-")


def _strip_html(raw: object, limit: int) -> str:
    if not isinstance(raw, str) or not raw.strip():
        return ""
    parser = _HtmlTextExtractor()
    parser.feed(raw)
    parser.close()
    cleaned = parser.text().strip()
    if len(cleaned) <= limit:
        return cleaned
    if limit <= 3:
        return cleaned[:limit]
    return f"{cleaned[: limit - 3].rstrip()}..."


def _escape_cql(raw: str) -> str:
    return raw.replace("\\", "\\\\").replace('"', '\\"')


def _normalize_page(raw: object, config: ConfluenceConfig, base_url: str) -> JsonObject:
    if not isinstance(raw, dict):
        raise ServiceError(
            "confluence_bad_response",
            "Ответ Confluence по странице не является объектом",
            {},
        )
    page_id = raw.get("id")
    title = raw.get("title")
    if not isinstance(page_id, str) or not page_id.strip():
        raise ServiceError(
            "confluence_bad_response", "В ответе Confluence отсутствует id", {}
        )
    space_obj = raw.get("space")
    space_key = (
        cast(str, space_obj.get("key")).strip()
        if isinstance(space_obj, dict) and isinstance(space_obj.get("key"), str)
        else None
    )
    version_obj = raw.get("version")
    updated = (
        cast(str, version_obj.get("when")).strip()
        if isinstance(version_obj, dict) and isinstance(version_obj.get("when"), str)
        else ""
    )
    body_obj = raw.get("body")
    storage_obj = body_obj.get("storage") if isinstance(body_obj, dict) else None
    storage_val = storage_obj.get("value") if isinstance(storage_obj, dict) else ""
    links = raw.get("_links")
    webui = (
        cast(str, links.get("webui"))
        if isinstance(links, dict) and isinstance(links.get("webui"), str)
        else f"/pages/viewpage.action?pageId={page_id.strip()}"
    )
    if not webui.startswith("/"):
        webui = f"/{webui}"
    return {
        "page_id": page_id.strip(),
        "title": title.strip() if isinstance(title, str) else "",
        "space": space_key,
        "updated": updated,
        "url": f"{base_url}{webui}",
        "text": _strip_html(storage_val, config.max_page_chars),
    }


class ConfluenceHttpClient(RotatingBearerJsonClient):
    def __init__(
        self,
        config: ConfluenceConfig,
        token: str | None,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        super().__init__(
            error_prefix="confluence",
            service_label="Confluence",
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
        raw, base_url = await self._get_json("/rest/api/user/current")
        account = None
        for field in ("displayName", "username", "userKey"):
            val = raw.get(field)
            if isinstance(val, str) and val.strip():
                account = val.strip()
                break
        return {
            "ok": True,
            "account": account or "Пользователь Confluence",
            "base_url": base_url,
        }

    async def get_page(self, page_id: str) -> JsonObject:
        raw, base_url = await self._get_json(
            f"/rest/api/content/{page_id}",
            params={"expand": "body.storage,space,version"},
        )
        return _normalize_page(raw, self._config, base_url)

    async def search(
        self, query: str, *, space: str | None = None, limit: int = 5
    ) -> list[JsonObject]:
        cql_parts = [f'text ~ "{_escape_cql(query)}"', 'type = "page"']
        if space:
            cql_parts.append(f'space = "{space}"')
        cql = " AND ".join(cql_parts)
        raw, base_url = await self._get_json(
            "/rest/api/content/search",
            params={
                "cql": cql,
                "limit": min(limit, self._config.max_search_results),
                "expand": "space,version",
            },
        )
        results = raw.get("results")
        if not isinstance(results, list):
            raise ServiceError(
                "confluence_bad_response",
                "В ответе Confluence search отсутствует список results",
                {},
            )
        return [_normalize_page(item, self._config, base_url) for item in results]
