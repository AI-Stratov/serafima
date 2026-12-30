"""Refcounted rotating Bearer JSON HTTP client with strict TLS and redirect guards."""

from __future__ import annotations

import asyncio
import json
import ssl
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from http import HTTPStatus
from typing import TYPE_CHECKING, Any, cast

from serafima_plugin_api import JsonObject, ServiceError

from .contracts.action_gate import ActionNotAppliedError

if TYPE_CHECKING:
    import httpx


class RotatingBearerJsonClient:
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
        transport: Any = None,
    ) -> None:
        self._prefix = error_prefix
        self._label = service_label
        self._base_url = base_url
        self._token = token
        self._ca_file = ca_file
        self._connect_timeout_seconds = connect_timeout_seconds
        self._request_timeout_seconds = request_timeout_seconds
        self._max_response_bytes = max_response_bytes
        self._transport = transport
        self._client: httpx.AsyncClient | None = None
        self._client_key: tuple[str, str | None] | None = None
        self._inflight: dict[httpx.AsyncClient, int] = {}
        self._retired: set[httpx.AsyncClient] = set()
        self._client_lock = asyncio.Lock()
        self._opened = False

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
        return httpx.AsyncClient(
            base_url=base_url,
            timeout=timeout,
            verify=verify,
            transport=self._transport,
            headers={"Accept": "application/json"},
            follow_redirects=False,
            trust_env=False,
        )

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
    async def _lease_client(
        self,
    ) -> AsyncIterator[tuple[httpx.AsyncClient, str, str]]:
        to_close: list[httpx.AsyncClient] = []
        async with self._client_lock:
            if not self._opened:
                raise ActionNotAppliedError(
                    f"{self._prefix}_unavailable",
                    f"Клиент {self._label} не запущен",
                    {},
                )
            if not self._base_url or not self._token:
                raise ActionNotAppliedError(
                    f"{self._prefix}_not_configured",
                    f"Сначала задай адрес {self._label} и токен доступа",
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
            token = self._token
            base_url = self._base_url
            self._inflight[client] = self._inflight.get(client, 0) + 1
        try:
            yield client, token, base_url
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

    async def _request_json(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, str | int] | None = None,
        json_body: JsonObject | None = None,
    ) -> tuple[JsonObject, str]:
        import httpx

        raw_buf = bytearray()
        try:
            async with self._lease_client() as (client, token, base_url):
                async with client.stream(
                    method,
                    path,
                    params=params,
                    json=json_body,
                    headers={"Authorization": f"Bearer {token}"},
                ) as response:
                    status = response.status_code
                    if 300 <= status < 400:
                        raise ServiceError(
                            f"{self._prefix}_auth_redirect",
                            f"Сервер {self._label} вернул перенаправление",
                            {},
                        )
                    if status == 401:
                        raise ActionNotAppliedError(
                            f"{self._prefix}_auth_failed",
                            f"Сервер {self._label} не принял токен доступа",
                            {"http_status": status},
                        )
                    if status == 403:
                        raise ActionNotAppliedError(
                            f"{self._prefix}_access_denied",
                            f"Нет доступа к ресурсу {self._label}",
                            {"http_status": status},
                        )
                    if status == 404:
                        raise ActionNotAppliedError(
                            f"{self._prefix}_not_found",
                            f"Ресурс {self._label} не найден",
                            {"http_status": status},
                        )
                    if status == 429:
                        raise ActionNotAppliedError(
                            f"{self._prefix}_rate_limited",
                            f"Сервер {self._label} ограничил частоту запросов",
                            {"http_status": status},
                        )
                    if status >= 400:
                        error_type = (
                            ActionNotAppliedError
                            if status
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
                            {"http_status": status},
                        )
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
        except ServiceError:
            raise
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout) as exc:
            raise ActionNotAppliedError(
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
            parsed = json.loads(bytes(raw_buf).decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise ServiceError(
                f"{self._prefix}_bad_response",
                f"Сервер {self._label} вернул некорректный JSON",
                {},
            ) from exc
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
