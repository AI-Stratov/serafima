from __future__ import annotations

import asyncio
import hashlib
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import cast

import httpx

from serafima_plugin_api import ServiceError
from serafima_plugin_api.context import JsonObject

from .config import ModelConfig
from .diagnostics import (
    MAX_REQUEST_ID_LENGTH,
    CallDiagnostics,
    request_event,
    response_event,
)
from .request import build_request
from .response import AssemblyResult, ResponseAssembler
from .sse import SseEvent, SseFramer

Emit = Callable[[str, JsonObject], Awaitable[None]]

_ERROR_PHASE: tuple[tuple[type[httpx.HTTPError], str], ...] = (
    (httpx.ConnectTimeout, "connect"),
    (httpx.ReadTimeout, "read"),
    (httpx.WriteTimeout, "write"),
    (httpx.PoolTimeout, "pool"),
    (httpx.ConnectError, "connect"),
    (httpx.ReadError, "read"),
    (httpx.WriteError, "write"),
    (httpx.CloseError, "read"),
    (httpx.RemoteProtocolError, "read"),
    (httpx.DecodingError, "read"),
)

_STATUS_ERRORS: dict[int, tuple[str, str]] = {
    401: ("model_auth_failed", "неверные учётные данные для модели"),
    403: ("model_auth_failed", "доступ к модели запрещён"),
    404: ("model_unavailable", "endpoint модели не найден"),
    408: ("model_timeout", "провайдер ответил таймаутом"),
    413: ("model_request_rejected", "запрос отклонён провайдером"),
    429: ("model_rate_limited", "превышен лимит запросов провайдера"),
}


@dataclass(frozen=True)
class CallResult:
    output: JsonObject
    diagnostics: CallDiagnostics


class GlmClient:
    def __init__(
        self,
        config: ModelConfig,
        token: str,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._config = config
        if transport is None:
            transport = httpx.AsyncHTTPTransport(
                retries=0,
                verify=config.ca_file if config.ca_file else True,
                limits=httpx.Limits(max_connections=config.max_concurrent_requests),
                trust_env=False,
            )
        self._client = httpx.AsyncClient(
            transport=transport,
            headers={"Authorization": f"Bearer {token}"},
            timeout=httpx.Timeout(
                connect=config.connect_timeout_seconds,
                read=config.read_idle_timeout_seconds,
                write=config.connect_timeout_seconds,
                pool=config.connect_timeout_seconds,
            ),
            limits=httpx.Limits(max_connections=config.max_concurrent_requests),
            follow_redirects=False,
            trust_env=False,
        )
        self._semaphore = asyncio.Semaphore(config.max_concurrent_requests)

    async def close(self) -> None:
        await self._client.aclose()

    async def complete(
        self, payload: JsonObject, emit: Emit | None = None
    ) -> CallResult:
        config = self._config
        started = time.monotonic()
        diag = CallDiagnostics(
            endpoint_url=config.endpoint_url,
            requested_alias=config.model_alias,
            wire_body={},
            request_sha256="",
        )
        acquired = False
        send_started: float | None = None
        try:
            async with asyncio.timeout(config.request_deadline_seconds):
                wire = build_request(
                    payload,
                    model_alias=config.model_alias,
                    max_request_bytes=config.max_request_bytes,
                )
                diag.wire_body = wire.body
                diag.request_sha256 = wire.sha256
                async with self._semaphore:
                    acquired = True
                    diag.queue_wait_ms = _ms(time.monotonic() - started)
                    if emit is not None:
                        await emit("model.request", request_event(diag))
                    diag.http_attempt_started = 1
                    send_started = time.monotonic()
                    async with self._client.stream(
                        "POST",
                        config.endpoint_url,
                        headers={
                            "Content-Type": "application/json",
                            "Accept": "text/event-stream",
                        },
                        content=wire.payload,
                    ) as response:
                        diag.status = response.status_code
                        diag.provider_request_id = _request_id(response)
                        if response.status_code != 200:
                            raise _status_error(response.status_code)
                        result = await self._read_stream(response, diag, send_started)
        except httpx.HTTPError as exc:
            _durations(diag, started, send_started)
            error = _network_error(exc)
            diag.error_code = error.code
            await self._fail(emit, diag)
            raise error from None
        except TimeoutError:
            _durations(diag, started, send_started)
            diag.error_code = "model_deadline"
            await self._fail(emit, diag)
            raise ServiceError(
                "model_deadline",
                "истёк общий дедлайн вызова модели",
                {"phase": "queue" if not acquired else "request"},
            ) from None
        except ServiceError as exc:
            _durations(diag, started, send_started)
            diag.error_code = exc.code
            await self._fail(emit, diag)
            raise
        diag.observed_model = result.observed_model
        diag.system_fingerprint = result.system_fingerprint
        diag.usage = result.usage
        diag.finish_reason = cast(str, result.output["finish_reason"])
        diag.reasoning_seen = result.reasoning_seen
        diag.discarded_partial_calls = result.discarded_partial_calls
        _durations(diag, started, send_started)
        if emit is not None:
            await emit("model.response", response_event(diag))
        return CallResult(output=result.output, diagnostics=diag)

    async def _fail(self, emit: Emit | None, diag: CallDiagnostics) -> None:
        if emit is None:
            return
        await emit("model.failure", response_event(diag))

    async def _read_stream(
        self,
        response: httpx.Response,
        diag: CallDiagnostics,
        send_started: float,
    ) -> AssemblyResult:
        limit = self._config.max_response_bytes
        framer = SseFramer()
        assembler = ResponseAssembler()
        digest = hashlib.sha256()
        pending = bytearray()
        hashed = 0
        total = 0
        done = False

        def consume(events: list[SseEvent]) -> bool:
            nonlocal hashed, done
            for event in events:
                elapsed = _ms(time.monotonic() - send_started)
                if diag.first_event_ms is None:
                    diag.first_event_ms = elapsed
                assembler.feed(event.data)
                if diag.first_content_ms is None and assembler.content_seen:
                    diag.first_content_ms = elapsed
                if event.data == "[DONE]":
                    done = True
                    break
            take = framer.boundary_offset - hashed
            if take > 0:
                digest.update(pending[:take])
                del pending[:take]
                hashed += take
            return done

        async for chunk in response.aiter_bytes():
            total += len(chunk)
            diag.response_bytes = total
            pending += chunk
            consume(framer.feed(chunk))
            if framer.boundary_offset > limit:
                raise ServiceError(
                    "model_response_too_large",
                    "размер ответа превышает лимит",
                    {"measured_bytes": framer.boundary_offset, "limit": limit},
                )
            if done:
                break
            if total > limit:
                raise ServiceError(
                    "model_response_too_large",
                    "размер ответа превышает лимит",
                    {"measured_bytes": total, "limit": limit},
                )
        if not done:
            consume(framer.finish())
        result = assembler.finish()
        diag.response_bytes = hashed
        diag.response_sha256 = digest.hexdigest()
        diag.stream_complete = True
        return result


def _status_error(status: int) -> ServiceError:
    if 500 <= status <= 599:
        return ServiceError(
            "model_unavailable", "модель недоступна", {"status": status}
        )
    if status == 408:
        return ServiceError(
            "model_timeout",
            "провайдер ответил таймаутом",
            {"phase": "http_status", "status": status},
        )
    code, message = _STATUS_ERRORS.get(
        status, ("model_http_error", f"неподдерживаемый статус ответа: {status}")
    )
    return ServiceError(code, message, {"status": status})


def _network_error(exc: httpx.HTTPError) -> ServiceError:
    phase = "request"
    for cls, name in _ERROR_PHASE:
        if isinstance(exc, cls):
            phase = name
            break
    if isinstance(exc, httpx.TimeoutException):
        return ServiceError(
            "model_timeout", "таймаут при обращении к провайдеру", {"phase": phase}
        )
    return ServiceError(
        "model_transport_error",
        "ошибка сети при обращении к провайдеру",
        {"phase": phase},
    )


def _request_id(response: httpx.Response) -> str | None:
    value = response.headers.get("x-request-id")
    if not value:
        return None
    return value[:MAX_REQUEST_ID_LENGTH]


def _durations(
    diag: CallDiagnostics, started: float, send_started: float | None
) -> None:
    now = time.monotonic()
    diag.total_ms = _ms(now - started)
    if send_started is not None:
        diag.request_elapsed_ms = _ms(now - send_started)


def _ms(seconds: float) -> float:
    return round(seconds * 1000, 3)
