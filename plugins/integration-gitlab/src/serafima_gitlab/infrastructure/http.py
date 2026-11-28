from __future__ import annotations

import json
import os
import re
import ssl
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qs, urljoin, urlsplit

import httpx

from ..config import GitLabConfig
from ..domain.ports import SnapshotError


@dataclass
class ReadBudget:
    maximum: int
    used: int = 0
    pages: int = 0

    def consume(self, count: int) -> None:
        self.used += count
        if self.used > self.maximum:
            raise SnapshotError("snapshot_too_large")


def origin(url: str) -> tuple[str, str | None, int]:
    try:
        parts = urlsplit(url)
        return (
            parts.scheme,
            parts.hostname,
            parts.port or (443 if parts.scheme == "https" else 80),
        )
    except ValueError as exc:
        raise SnapshotError("bad_url") from exc


class GitLabHttp:
    def __init__(
        self,
        config: GitLabConfig,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        token: str | None = None,
    ) -> None:
        self.config = config
        self._transport = transport
        self._token = token
        self._client: httpx.AsyncClient | None = None
        self.api_url = config.base_url + "/api/v4"

    def _url(self, route: str) -> str:
        return self.api_url + route

    def _checked_url(self, url: str, path: str | None = None) -> str:
        try:
            parsed = urlsplit(url)
        except ValueError as exc:
            raise SnapshotError("invalid_pagination") from exc
        if (
            origin(url) != origin(self.config.base_url)
            or parsed.username is not None
            or parsed.password is not None
            or parsed.fragment
            or not parsed.path.startswith(urlsplit(self.api_url).path + "/")
            or (path is not None and httpx.URL(url).path != path)
        ):
            raise SnapshotError("invalid_pagination")
        return url

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            token = self._token
            if token is None:
                token = self._credential()
            if not token:
                raise SnapshotError("not_configured")
            if len(token) > 16384 or any(
                char.isspace() or ord(char) < 32 or ord(char) > 126 for char in token
            ):
                raise SnapshotError("invalid_credential")
            try:
                verify = ssl.create_default_context(cafile=self.config.ca_file)
                self._client = httpx.AsyncClient(
                    headers={"PRIVATE-TOKEN": token, "Accept": "application/json"},
                    timeout=self.config.http_timeout_seconds,
                    verify=verify,
                    transport=self._transport,
                    follow_redirects=False,
                    trust_env=False,
                )
            except (OSError, ssl.SSLError, ValueError) as exc:
                raise SnapshotError("transport_configuration") from exc
        return self._client

    def _credential(self) -> str | None:
        if self.config.credential_env is not None:
            return os.environ.get(self.config.credential_env)
        if self.config.credential_file is None:
            raise SnapshotError("not_configured")
        try:
            with Path(self.config.credential_file).open("rb") as stream:
                content = stream.read(16385)
        except FileNotFoundError as exc:
            raise SnapshotError("not_configured") from exc
        except OSError as exc:
            raise SnapshotError("credential_unavailable") from exc
        if len(content) > 16384:
            raise SnapshotError("invalid_credential")
        try:
            return content.decode("ascii").removesuffix("\n").removesuffix("\r")
        except UnicodeDecodeError as exc:
            raise SnapshotError("invalid_credential") from exc

    async def request(
        self, route: str, budget: ReadBudget, *, absolute: bool = False
    ) -> tuple[bytes, httpx.Headers]:
        url = self._checked_url(route if absolute else self._url(route))
        try:
            async with self._get_client().stream("GET", url) as response:
                if response.status_code != 200:
                    codes = {
                        401: "unauthorized",
                        403: "access_denied",
                        404: "not_found",
                        429: "rate_limited",
                    }
                    raise SnapshotError(
                        codes.get(response.status_code, "gitlab_unavailable")
                    )
                size = response.headers.get("content-length")
                if (
                    size
                    and size.isdecimal()
                    and int(size) > self.config.max_response_bytes
                ):
                    raise SnapshotError("response_too_large")
                data = bytearray()
                async for chunk in response.aiter_bytes():
                    budget.consume(len(chunk))
                    if len(data) + len(chunk) > self.config.max_response_bytes:
                        raise SnapshotError("response_too_large")
                    data.extend(chunk)
                return bytes(data), response.headers
        except httpx.TimeoutException as exc:
            raise SnapshotError("gitlab_timeout") from exc
        except httpx.HTTPError as exc:
            raise SnapshotError("transport_error") from exc

    async def json(
        self, route: str, budget: ReadBudget, *, absolute: bool = False
    ) -> tuple[object, httpx.Headers]:
        data, headers = await self.request(route, budget, absolute=absolute)
        try:
            return json.loads(data), headers
        except (ValueError, UnicodeError) as exc:
            raise SnapshotError("invalid_response") from exc

    async def post_json(
        self, route: str, payload: dict[str, object]
    ) -> dict[str, object]:
        url = self._checked_url(self._url(route))
        try:
            async with self._get_client().stream("POST", url, json=payload) as response:
                if response.status_code not in (200, 201):
                    codes = {
                        401: "unauthorized",
                        403: "access_denied",
                        404: "not_found",
                        429: "rate_limited",
                    }
                    raise SnapshotError(
                        codes.get(response.status_code, "gitlab_unavailable")
                    )
                size = response.headers.get("content-length")
                if (
                    size
                    and size.isdecimal()
                    and int(size) > self.config.max_response_bytes
                ):
                    raise SnapshotError("response_too_large")
                data = bytearray()
                async for chunk in response.aiter_bytes():
                    if len(data) + len(chunk) > self.config.max_response_bytes:
                        raise SnapshotError("response_too_large")
                    data.extend(chunk)
        except httpx.TimeoutException as exc:
            raise SnapshotError("gitlab_timeout") from exc
        except httpx.HTTPError as exc:
            raise SnapshotError("transport_error") from exc
        try:
            parsed = json.loads(data)
        except (ValueError, UnicodeError) as exc:
            raise SnapshotError("invalid_response") from exc
        if not isinstance(parsed, dict):
            raise SnapshotError("invalid_response")
        return parsed

    @staticmethod
    def _page_header(headers: httpx.Headers, name: str) -> int | None:
        value = headers.get(name)
        if value is None:
            return None
        try:
            if not value.isdecimal():
                raise ValueError
            return int(value)
        except ValueError as exc:
            raise SnapshotError("invalid_pagination") from exc

    def _page_link(self, current_url: str, link: str, path: str) -> tuple[str, int]:
        try:
            resolved = urljoin(current_url, link)
        except ValueError as exc:
            raise SnapshotError("invalid_pagination") from exc
        url = self._checked_url(resolved, path)
        params = parse_qs(urlsplit(url).query, keep_blank_values=True)
        route = re.fullmatch(
            re.escape(httpx.URL(self.api_url).path)
            + r"/projects/([1-9][0-9]*)/(?:labels|merge_requests/([1-9][0-9]*)/(?:versions|discussions|pipelines))",
            path,
        )
        identity: dict[str, list[str]] = {}
        if route is not None:
            identity["id"] = [route[1]]
            if route[2] is not None:
                identity["merge_request_iid"] = [route[2]]
                if path.endswith("/discussions"):
                    identity["noteable_id"] = [route[2]]
            elif path.endswith("/labels"):
                identity["include_ancestor_groups"] = ["true"]
                identity["with_counts"] = ["false"]
        pages = params.get("page", [])
        if (
            set(params) - {"page", "per_page", *identity}
            or any(
                params[key] != expected
                for key, expected in identity.items()
                if key in params
            )
            or params.get("per_page") != ["100"]
            or len(pages) != 1
            or not pages[0].isdecimal()
        ):
            raise SnapshotError("invalid_pagination")
        try:
            page = int(pages[0])
        except ValueError as exc:
            raise SnapshotError("invalid_pagination") from exc
        if page < 1:
            raise SnapshotError("invalid_pagination")
        return url, page

    async def items(self, route: str, budget: ReadBudget) -> list[object]:
        url = self._url(route) + "?per_page=100&page=1"
        path = httpx.URL(url).path
        page = 1
        seen_urls: set[str] = set()
        seen_ids: set[object] = set()
        rows: list[object] = []
        known_total: int | None = None
        known_last: int | None = None
        while True:
            budget.pages += 1
            if budget.pages > self.config.max_pages or url in seen_urls:
                raise SnapshotError("pagination_limit")
            seen_urls.add(url)
            value, headers = await self.json(url, budget, absolute=True)
            if not isinstance(value, list):
                raise SnapshotError("invalid_response")
            for item in value:
                if not isinstance(item, dict):
                    raise SnapshotError("invalid_response")
                identity = item.get("id")
                if isinstance(identity, bool) or not isinstance(identity, (str, int)):
                    raise SnapshotError("invalid_response")
                if identity in seen_ids:
                    raise SnapshotError("pagination_changed")
                seen_ids.add(identity)
            rows.extend(value)
            links = httpx.Response(
                200, headers=headers, request=httpx.Request("GET", url)
            ).links
            current = self._page_header(headers, "x-page")
            per_page = self._page_header(headers, "x-per-page")
            total = self._page_header(headers, "x-total")
            last = self._page_header(headers, "x-total-pages")
            if (current is not None and current != page) or (
                per_page is not None and per_page != 100
            ):
                raise SnapshotError("invalid_pagination")
            last_link = links.get("last", {}).get("url")
            if last_link:
                _, linked_last = self._page_link(url, last_link, path)
                if last is not None and last != linked_last:
                    raise SnapshotError("invalid_pagination")
                last = linked_last
            if total is not None:
                if known_total is not None and total != known_total:
                    raise SnapshotError("pagination_changed")
                known_total = total
            if last is not None:
                if known_last is not None and last != known_last:
                    raise SnapshotError("pagination_changed")
                known_last = last
            empty_first_page = (
                page == 1
                and not rows
                and known_total == 0
                and known_last == 1
                and links.get("next") is None
                and headers.get("x-next-page") in (None, "")
            )
            if known_last is not None and (
                (known_last == 0 and (page != 1 or rows))
                or (known_last > 0 and page > known_last)
                or (
                    known_total is not None
                    and known_last != (known_total + 99) // 100
                    and not empty_first_page
                )
            ):
                raise SnapshotError("invalid_pagination")
            next_url = links.get("next", {}).get("url")
            next_page = headers.get("x-next-page")
            if next_url:
                next_url, following = self._page_link(url, next_url, path)
                if next_page is not None and next_page != str(following):
                    raise SnapshotError("invalid_pagination")
            elif next_page:
                following_header = self._page_header(headers, "x-next-page")
                assert following_header is not None
                following = following_header
                next_url = self._url(route) + f"?per_page=100&page={following}"
            else:
                if known_last is not None and page < known_last:
                    raise SnapshotError("invalid_pagination")
                if known_total is not None and known_total != len(rows):
                    raise SnapshotError("pagination_changed")
                return rows
            if (
                following != page + 1
                or not value
                or (known_last is not None and following > known_last)
            ):
                raise SnapshotError("invalid_pagination")
            page, url = following, next_url

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None
