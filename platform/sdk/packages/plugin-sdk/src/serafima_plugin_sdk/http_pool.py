"""Refcounted rotating HTTP and Bearer JSON clients with strict TLS and redirect guards."""

from __future__ import annotations

import asyncio
import json
import ssl
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from http import HTTPStatus
from typing import TYPE_CHECKING, cast

from serafima_plugin_api import JsonObject, ServiceError

from .contracts.action_gate import ActionNotAppliedError

if TYPE_CHECKING:
    import httpx


class RotatingHttpClient:
    def __init__(
        self,
        *,
        error_prefix: str,
        service_label: str,
        base_url: str | None,
        ca_file: str | None,
        connect_timeout_seconds: float,
        request_timeout_seconds: float,
        max_response_bytes: int,
        default_headers: Mapping[str, str] | None = None,
        use_base_url: bool = True,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._prefix = error_prefix
        self._label = service_label
        self._base_url = base_url
        self._ca_file = ca_file
        self._connect_timeout_seconds = connect_timeout_seconds
        self._request_timeout_seconds = request_timeout_seconds
        self._max_response_bytes = max_response_bytes
        self._default_headers = dict(default_headers or {})
        self._use_base_url = use_base_url
        self._transport = transport
        self._client: httpx.AsyncClient | None = None
        self._client_key: tuple[str, str | None] | None = None
        self._inflight: dict[httpx.AsyncClient, int] = {}
        self._retired: set[httpx.AsyncClient] = set()
        self._client_lock = asyncio.Lock()
        self._opened = False

    def _has_credentials(self) -> bool:
        return bool(self._base_url)

    def _not_configured_message(self) -> str:
        return f"Сначала задай адрес {self._label}"

    def _build_async_client(
        self, base_url: str, ca_file: str | None
    ) -> httpx.AsyncClient:
        import httpx

        verify: bool | ssl.SSLContext = True
        if ca_file is not None:
            try:
                verify = ssl.create_default_context(cafile=ca_file)
            except (OSError, ssl.SSLError, ValueError) as exc:
                raise ActionNotAppliedError(
                    f"{self._prefix}_tls_config",
                    f"Не удалось загрузить сертификат CA для {self._label}",
                    {},
                ) from exc
        timeout = httpx.Timeout(
            connect=self._connect_timeout_seconds,
            read=self._request_timeout_seconds,
            write=self._connect_timeout_seconds,
            pool=self._connect_timeout_seconds,
        )
        transport = (
            self._transport
            if self._transport is not None
            else httpx.AsyncHTTPTransport(retries=0, verify=verify)
        )
        kwargs: dict[str, object] = {
            "timeout": timeout,
            "verify": verify,
            "transport": transport,
            "follow_redirects": False,
            "trust_env": False,
        }
        if self._use_base_url:
            kwargs["base_url"] = base_url
        if self._default_headers:
            kwargs["headers"] = self._default_headers
        return httpx.AsyncClient(**kwargs)  # type: ignore[arg-type]

    async def open(self) -> None:
        self._opened = True
        if self._base_url is not None and self._client is None:
            try:
                self._client = self._build_async_client(self._base_url, self._ca_file)
                self._client_key = (self._base_url, self._ca_file)
            except ServiceError:
                pass

    @staticmethod
    async def _aclose_all(clients: list[httpx.AsyncClient]) -> None:
        first_exc: BaseException | None = None
        for item in clients:
            try:
                await item.aclose()
            except BaseException as exc:
                if first_exc is None:
                    first_exc = exc
        if first_exc is not None:
            raise first_exc

    async def close(self) -> None:
        to_close: list[httpx.AsyncClient] = []
        async with self._client_lock:
            self._opened = False
            self._client_key = None
            client = self._client
            if client is not None:
                self._client = None
                if self._inflight.get(client, 0) > 0:
                    self._retired.add(client)
                else:
                    to_close.append(client)
            for retired in list(self._retired):
                if self._inflight.get(retired, 0) <= 0:
                    self._retired.discard(retired)
                    to_close.append(retired)
        await self._aclose_all(to_close)

    @asynccontextmanager
    async def _lease_raw_client(
        self,
    ) -> AsyncIterator[tuple[httpx.AsyncClient, str]]:
        to_close: list[httpx.AsyncClient] = []
        async with self._client_lock:
            if not self._opened:
                raise ActionNotAppliedError(
                    f"{self._prefix}_unavailable",
                    f"Клиент {self._label} не запущен",
                    {},
                )
            if not self._base_url or not self._has_credentials():
                raise ActionNotAppliedError(
                    f"{self._prefix}_not_configured",
                    self._not_configured_message(),
                    {},
                )
            desired = (self._base_url, self._ca_file)
            if self._client is None or self._client_key != desired:
                built = self._build_async_client(self._base_url, self._ca_file)
                old = self._client
                if old is not None:
                    if self._inflight.get(old, 0) > 0:
                        self._retired.add(old)
                    else:
                        to_close.append(old)
                self._client = built
                self._client_key = desired
            client = self._client
            base_url = self._base_url
            self._inflight[client] = self._inflight.get(client, 0) + 1
        try:
            yield client, base_url
        finally:
            async with self._client_lock:
                remaining = self._inflight.get(client, 1) - 1
                if remaining <= 0:
                    self._inflight.pop(client, None)
                    if client in self._retired:
                        self._retired.discard(client)
                        to_close.append(client)
                else:
                    self._inflight[client] = remaining
            if to_close:
                await self._aclose_all(to_close)

    def _raise_for_status(
        self,
        status: int,
        *,
        allowed_error_statuses: frozenset[int] = frozenset(),
        auth_message: str | None = None,
        access_message: str | None = None,
        not_found_message: str | None = None,
        use_action_not_applied: bool = True,
    ) -> None:
        if status in allowed_error_statuses:
            return
        err_cls = ActionNotAppliedError if use_action_not_applied else ServiceError
        if 300 <= status < 400:
            raise ServiceError(
                f"{self._prefix}_auth_redirect",
                f"Сервер {self._label} вернул перенаправление",
                {},
            )
        if status == 401:
            raise err_cls(
                f"{self._prefix}_auth_failed",
                auth_message or f"Сервер {self._label} не принял токен доступа",
                {"http_status": status} if use_action_not_applied else {},
            )
        if status == 403:
            raise err_cls(
                f"{self._prefix}_access_denied",
                access_message or f"Нет доступа к ресурсу {self._label}",
                {"http_status": status} if use_action_not_applied else {},
            )
        if status == 404:
            raise err_cls(
                f"{self._prefix}_not_found",
                not_found_message or f"Ресурс {self._label} не найден",
                {"http_status": status} if use_action_not_applied else {},
            )
        if status == 429:
            raise err_cls(
                f"{self._prefix}_rate_limited",
                f"Сервер {self._label} ограничил частоту запросов",
                {"http_status": status} if use_action_not_applied else {},
            )
        if status >= 400:
            error_type = (
                ActionNotAppliedError
                if use_action_not_applied
                and status
                in (
                    HTTPStatus.BAD_REQUEST,
                    HTTPStatus.METHOD_NOT_ALLOWED,
                    HTTPStatus.CONFLICT,
                    HTTPStatus.PRECONDITION_FAILED,
                    HTTPStatus.UNPROCESSABLE_ENTITY,
                )
                else ServiceError
            )
            raise error_type(
                f"{self._prefix}_unavailable",
                f"Сервер {self._label} вернул HTTP {status}",
                {"http_status": status} if use_action_not_applied else {},
            )

    async def _read_bounded_bytes(self, response: httpx.Response) -> bytes:
        raw_buf = bytearray()
        content_length = response.headers.get("content-length")
        if content_length is not None and content_length.isdigit():
            if int(content_length) > self._max_response_bytes:
                raise ServiceError(
                    f"{self._prefix}_response_too_large",
                    f"Ответ {self._label} превышает лимит размера",
                    {},
                )
        async for chunk in response.aiter_bytes():
            if len(raw_buf) + len(chunk) > self._max_response_bytes:
                raise ServiceError(
                    f"{self._prefix}_response_too_large",
                    f"Ответ {self._label} превышает лимит размера",
                    {},
                )
            raw_buf.extend(chunk)
        return bytes(raw_buf)


class RotatingBearerJsonClient(RotatingHttpClient):
    def __init__(
        self,
        *,
        error_prefix: str,
        service_label: str,
        base_url: str | None,
        token: str | None,
        ca_file: str | None,
        connect_timeout_seconds: float,
        request_timeout_seconds: float,
        max_response_bytes: int,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        super().__init__(
            error_prefix=error_prefix,
            service_label=service_label,
            base_url=base_url,
            ca_file=ca_file,
            connect_timeout_seconds=connect_timeout_seconds,
            request_timeout_seconds=request_timeout_seconds,
            max_response_bytes=max_response_bytes,
            default_headers={"Accept": "application/json"},
            use_base_url=True,
            transport=transport,
        )
        self._token = token

    def _has_credentials(self) -> bool:
        return bool(self._base_url and self._token)

    def _not_configured_message(self) -> str:
        return f"Сначала задай адрес {self._label} и токен доступа"

    @property
    def has_token(self) -> bool:
        return bool(self._token)

    def set_token(self, token: str | None) -> None:
        self._token = token

    def configure_runtime(
        self, base_url: str | None, token: str | None, ca_file: str | None
    ) -> None:
        self._base_url = base_url
        self._token = token
        self._ca_file = ca_file

    @asynccontextmanager
    async def _lease_client(
        self,
    ) -> AsyncIterator[tuple[httpx.AsyncClient, str, str]]:
        async with self._lease_raw_client() as (client, base_url):
            yield client, cast(str, self._token), base_url

    async def _request_raw(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, str | int] | None = None,
        json_body: JsonObject | None = None,
        use_action_not_applied: bool = True,
    ) -> tuple[object, str, Mapping[str, dict[str, str]]]:
        import httpx

        try:
            async with self._lease_client() as (client, token, base_url):
                async with client.stream(
                    method,
                    path,
                    params=params,
                    json=json_body,
                    headers={"Authorization": f"Bearer {token}"},
                ) as response:
                    self._raise_for_status(
                        response.status_code,
                        use_action_not_applied=use_action_not_applied,
                    )
                    raw_bytes = await self._read_bounded_bytes(response)
                    links = dict(response.links)
        except ServiceError:
            raise
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout) as exc:
            err_cls = ActionNotAppliedError if use_action_not_applied else ServiceError
            raise err_cls(
                (
                    f"{self._prefix}_timeout"
                    if isinstance(exc, httpx.TimeoutException)
                    else f"{self._prefix}_unavailable"
                ),
                f"Не удалось установить соединение с {self._label}",
                {},
            ) from exc
        except httpx.TimeoutException as exc:
            raise ServiceError(
                f"{self._prefix}_timeout",
                f"Превышено время ожидания ответа от {self._label}",
                {},
            ) from exc
        except (httpx.HTTPError, RuntimeError) as exc:
            raise ServiceError(
                f"{self._prefix}_unavailable",
                f"Не удалось выполнить запрос к {self._label}",
                {},
            ) from exc

        try:
            parsed = json.loads(raw_bytes.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise ServiceError(
                f"{self._prefix}_bad_response",
                f"Сервер {self._label} вернул некорректный JSON",
                {},
            ) from exc
        return parsed, base_url, links

    async def _request_json(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, str | int] | None = None,
        json_body: JsonObject | None = None,
    ) -> tuple[JsonObject, str]:
        parsed, base_url, _ = await self._request_raw(
            method, path, params=params, json_body=json_body
        )
        if not isinstance(parsed, dict):
            raise ServiceError(
                f"{self._prefix}_bad_response",
                f"Ответ {self._label} должен быть JSON-объектом",
                {},
            )
        return cast(JsonObject, parsed), base_url

    async def _get_json(
        self, path: str, *, params: dict[str, str | int] | None = None
    ) -> tuple[JsonObject, str]:
        return await self._request_json("GET", path, params=params)

    async def _get_json_list(
        self, path: str, *, params: dict[str, str | int] | None = None
    ) -> tuple[list[object], str, dict[str, str] | None]:
        parsed, base_url, links = await self._request_raw(
            "GET", path, params=params, use_action_not_applied=False
        )
        if not isinstance(parsed, list):
            raise ServiceError(
                f"{self._prefix}_bad_response",
                f"Ответ {self._label} должен быть JSON-массивом",
                {},
            )
        return cast(list[object], parsed), base_url, links.get("next")
