"""OpenAI-compatible model client backed by the official openai.AsyncOpenAI SDK."""

from __future__ import annotations

import asyncio
import contextvars
import hashlib
import json
import math
import random
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, cast

import httpx
import openai

from serafima_plugin_api import ServiceError
from serafima_plugin_api.context import JsonObject, JsonValue

from .config import ModelConfig
from .diagnostics import (
    MAX_REQUEST_ID_LENGTH,
    CallDiagnostics,
    request_event,
    response_event,
)
from .request import build_request
from .response import AssemblyResult, ResponseAssembler, assemble_json_completion
from .sse import SseEvent, SseFramer

Emit = Callable[[str, JsonObject], Awaitable[None]]
OnDelta = Callable[[str], Awaitable[None]]

_CAPTURE_SHA256: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "serafima_openai_request_sha256", default=None
)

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
    400: ("model_request_rejected", "запрос отклонён провайдером"),
    401: ("model_auth_failed", "неверные учётные данные для модели"),
    403: ("model_auth_failed", "доступ к модели запрещён"),
    404: ("model_unavailable", "endpoint модели не найден"),
    408: ("model_timeout", "провайдер ответил таймаутом"),
    413: ("model_request_rejected", "запрос отклонён провайдером"),
    422: ("model_request_rejected", "запрос отклонён провайдером"),
    429: ("model_rate_limited", "превышен лимит запросов провайдера"),
}
_RETRYABLE_HTTP_STATUSES = frozenset({429, 502, 503, 504})
_MAX_RETRY_DELAY_SECONDS = 30.0


@dataclass(frozen=True)
class CallResult:
    output: JsonObject
    diagnostics: CallDiagnostics


class OpenAICompatClient:
    def __init__(
        self,
        config: ModelConfig,
        token: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._config = config
        self._has_token = bool(token)
        if transport is None:
            transport = httpx.AsyncHTTPTransport(
                retries=0,
                verify=config.ca_file if config.ca_file else True,
                limits=httpx.Limits(max_connections=config.max_concurrent_requests),
                trust_env=False,
            )

        async def _on_request(request: httpx.Request) -> None:
            # Strip SDK placeholder Authorization header in keyless local mode.
            if not self._has_token and "authorization" in request.headers:
                del request.headers["authorization"]
            body = request.content
            if body:
                _CAPTURE_SHA256.set(hashlib.sha256(body).hexdigest())

        self._http = httpx.AsyncClient(
            transport=transport,
            timeout=httpx.Timeout(
                connect=config.connect_timeout_seconds,
                read=config.read_idle_timeout_seconds,
                write=config.connect_timeout_seconds,
                pool=config.connect_timeout_seconds,
            ),
            limits=httpx.Limits(max_connections=config.max_concurrent_requests),
            follow_redirects=False,
            trust_env=False,
            event_hooks={"request": [_on_request]},
        )
        sdk_key = token if token else "keyless"
        self._sdk = openai.AsyncOpenAI(
            api_key=sdk_key,
            base_url=config.chat_base_url,
            http_client=self._http,
            max_retries=0,
        )
        if config.embeddings_base_url == config.chat_base_url:
            self._embed_sdk = self._sdk
        else:
            self._embed_sdk = openai.AsyncOpenAI(
                api_key=sdk_key,
                base_url=config.embeddings_base_url,
                http_client=self._http,
                max_retries=0,
            )
        self._semaphore = asyncio.Semaphore(config.max_concurrent_requests)

    async def close(self) -> None:
        await self._http.aclose()

    async def complete(
        self,
        payload: JsonObject,
        emit: Emit | None = None,
        on_delta: OnDelta | None = None,
    ) -> CallResult:
        config = self._config
        chat_url = config.chat_endpoint_url
        started = time.monotonic()
        diag = CallDiagnostics(
            endpoint_url=chat_url,
            requested_alias=config.model_alias,
            wire_body={},
            request_sha256="",
        )
        acquired = False
        send_started: float | None = None
        capture_token = _CAPTURE_SHA256.set(None)
        try:
            async with asyncio.timeout(config.request_deadline_seconds):
                wire = build_request(
                    payload,
                    model_alias=config.model_alias,
                    max_request_bytes=config.max_request_bytes,
                    reasoning_echo=config.reasoning_echo,
                    reasoning_wire_field=config.reasoning_wire_field,
                    include_stream_usage=config.include_stream_usage,
                    temperature=config.temperature,
                    stream=config.stream,
                )
                diag.wire_body = wire.body
                diag.request_sha256 = wire.sha256
                accept_header = (
                    "text/event-stream, application/json"
                    if config.stream
                    else "application/json"
                )
                sdk_kwargs: dict[str, Any] = {
                    "model": config.model_alias,
                    "messages": wire.body["messages"],
                    "max_tokens": wire.body["max_tokens"],
                    "stream": config.stream,
                    "extra_headers": {
                        "Accept": accept_header,
                    },
                }
                if "tools" in wire.body:
                    sdk_kwargs["tools"] = wire.body["tools"]
                if "stream_options" in wire.body:
                    sdk_kwargs["stream_options"] = wire.body["stream_options"]
                if "temperature" in wire.body:
                    sdk_kwargs["temperature"] = wire.body["temperature"]
                async with self._semaphore:
                    acquired = True
                    diag.queue_wait_ms = _ms(time.monotonic() - started)
                    if emit is not None:
                        await emit("model.request", request_event(diag))
                    result: AssemblyResult | None = None
                    for attempt in range(config.max_retries + 1):
                        diag.status = None
                        diag.provider_request_id = None
                        diag.first_event_ms = None
                        diag.first_content_ms = None
                        diag.response_bytes = 0
                        diag.response_sha256 = None
                        diag.stream_complete = False
                        diag.reasoning_seen = False
                        diag.error_code = None
                        diag.http_attempt_started += 1
                        send_started = time.monotonic()
                        emitted_delta = False

                        async def _tracked_delta(text: str) -> None:
                            nonlocal emitted_delta
                            if text:
                                emitted_delta = True
                            if on_delta is not None:
                                await on_delta(text)

                        attempt_on_delta = (
                            _tracked_delta if on_delta is not None else None
                        )
                        try:
                            async with self._sdk.chat.completions.with_streaming_response.create(
                                **sdk_kwargs
                            ) as sdk_resp:
                                response = sdk_resp.http_response
                                wire_sha = _CAPTURE_SHA256.get()
                                if wire_sha:
                                    diag.request_sha256 = wire_sha
                                diag.status = response.status_code
                                diag.provider_request_id = _request_id(response)
                                if response.status_code != 200:
                                    err = _status_error(response.status_code)
                                    retry_after = response.headers.get("retry-after")
                                    if (
                                        response.status_code in _RETRYABLE_HTTP_STATUSES
                                        and attempt < config.max_retries
                                    ):
                                        delay = _retry_delay(
                                            attempt,
                                            config.retry_base_delay_seconds,
                                            retry_after,
                                        )
                                        await asyncio.sleep(delay)
                                        continue
                                    raise err
                                content_type = response.headers.get(
                                    "content-type", ""
                                ).lower()
                                if (
                                    not config.stream
                                    or "application/json" in content_type
                                ):
                                    raw_bytes = await self._read_json_bytes(sdk_resp)
                                    elapsed = _ms(time.monotonic() - send_started)
                                    diag.first_event_ms = elapsed
                                    diag.first_content_ms = elapsed
                                    diag.response_bytes = len(raw_bytes)
                                    diag.response_sha256 = hashlib.sha256(
                                        raw_bytes
                                    ).hexdigest()
                                    diag.stream_complete = False
                                    result = assemble_json_completion(raw_bytes)
                                    content_text = cast(
                                        "str | None",
                                        cast(JsonObject, result.output["message"]).get(
                                            "content"
                                        ),
                                    )
                                    if attempt_on_delta is not None and content_text:
                                        await attempt_on_delta(content_text)
                                else:
                                    result = await self._read_stream(
                                        sdk_resp,
                                        diag,
                                        send_started,
                                        on_delta=attempt_on_delta,
                                    )
                            break
                        except openai.APIStatusError as exc:
                            wire_sha = _CAPTURE_SHA256.get()
                            if wire_sha:
                                diag.request_sha256 = wire_sha
                            diag.status = exc.status_code
                            diag.provider_request_id = _request_id(exc.response)
                            if (
                                exc.status_code in _RETRYABLE_HTTP_STATUSES
                                and attempt < config.max_retries
                            ):
                                delay = _retry_delay(
                                    attempt,
                                    config.retry_base_delay_seconds,
                                    exc.response.headers.get("retry-after"),
                                )
                                await asyncio.sleep(delay)
                                continue
                            raise _status_error(exc.status_code) from None
                        except openai.APITimeoutError as exc:
                            if not emitted_delta and attempt < config.max_retries:
                                delay = _retry_delay(
                                    attempt,
                                    config.retry_base_delay_seconds,
                                    None,
                                )
                                await asyncio.sleep(delay)
                                continue
                            raise _sdk_network_error(exc, timeout=True) from None
                        except openai.APIConnectionError as exc:
                            if not emitted_delta and attempt < config.max_retries:
                                delay = _retry_delay(
                                    attempt,
                                    config.retry_base_delay_seconds,
                                    None,
                                )
                                await asyncio.sleep(delay)
                                continue
                            raise _sdk_network_error(exc, timeout=False) from None
                        except httpx.HTTPError as exc:
                            if not emitted_delta and attempt < config.max_retries:
                                delay = _retry_delay(
                                    attempt,
                                    config.retry_base_delay_seconds,
                                    None,
                                )
                                await asyncio.sleep(delay)
                                continue
                            raise _network_error(exc) from None
                        except ServiceError as exc:
                            if (
                                exc.code == "model_provider_error"
                                and not emitted_delta
                                and attempt < config.max_retries
                            ):
                                delay = _retry_delay(
                                    attempt,
                                    config.retry_base_delay_seconds,
                                    None,
                                )
                                await asyncio.sleep(delay)
                                continue
                            raise
                    assert result is not None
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
        finally:
            _CAPTURE_SHA256.reset(capture_token)
        diag.observed_model = result.observed_model
        diag.system_fingerprint = result.system_fingerprint
        diag.usage = result.usage
        diag.finish_reason = cast(str, result.output["finish_reason"])
        diag.provider_finish_reason = result.provider_finish_reason
        diag.reasoning_seen = result.reasoning_seen
        diag.discarded_partial_calls = result.discarded_partial_calls
        _durations(diag, started, send_started)
        if emit is not None:
            await emit("model.response", response_event(diag))
        return CallResult(output=result.output, diagnostics=diag)

    async def embed(self, payload: JsonObject, emit: Emit | None = None) -> JsonObject:
        config = self._config
        raw_texts = payload.get("input")
        if (
            not isinstance(raw_texts, list)
            or not raw_texts
            or not all(isinstance(item, str) for item in raw_texts)
        ):
            raise ServiceError(
                "bad_request", "input должен быть непустым списком строк", {}
            )
        texts = cast(list[str], raw_texts)
        model_name = payload.get("model")
        if model_name is None:
            resolved_model = config.resolved_embedding_model
        elif isinstance(model_name, str) and model_name.strip():
            resolved_model = model_name.strip()
        else:
            raise ServiceError(
                "bad_request", "model должен быть непустой строкой или null", {}
            )
        body_bytes = json.dumps(
            {"model": resolved_model, "input": texts}, ensure_ascii=False
        ).encode("utf-8")
        if len(body_bytes) > config.max_request_bytes:
            raise ServiceError(
                "model_request_too_large",
                "размер запроса эмбеддингов превышает лимит",
                {"measured_bytes": len(body_bytes), "limit": config.max_request_bytes},
            )
        started = time.monotonic()
        try:
            async with asyncio.timeout(config.request_deadline_seconds):
                async with self._semaphore:
                    raw_resp = (
                        await self._embed_sdk.embeddings.with_raw_response.create(
                            model=resolved_model,
                            input=texts,
                        )
                    )
                    http_resp = raw_resp.http_response
                    if len(http_resp.content) > config.max_response_bytes:
                        raise ServiceError(
                            "model_response_too_large",
                            "размер ответа эмбеддингов превышает лимит",
                            {
                                "measured_bytes": len(http_resp.content),
                                "limit": config.max_response_bytes,
                            },
                        )
                    parsed = json.loads(http_resp.content.decode("utf-8"))
        except openai.APIStatusError as exc:
            raise _status_error(exc.status_code) from None
        except openai.APITimeoutError as exc:
            raise _sdk_network_error(exc, timeout=True) from None
        except openai.APIConnectionError as exc:
            raise _sdk_network_error(exc, timeout=False) from None
        except httpx.HTTPError as exc:
            raise _network_error(exc) from None
        except TimeoutError:
            raise ServiceError(
                "model_deadline",
                "истёк общий дедлайн вызова эмбеддингов",
                {"phase": "request"},
            ) from None
        except (UnicodeDecodeError, ValueError) as exc:
            raise ServiceError(
                "model_protocol_error", "ответ эмбеддингов не является JSON", {}
            ) from exc

        if not isinstance(parsed, dict) or not isinstance(parsed.get("data"), list):
            raise ServiceError(
                "model_protocol_error",
                "ответ эмбеддингов должен содержать массив data",
                {},
            )
        data = parsed["data"]
        if len(data) != len(texts):
            raise ServiceError(
                "model_protocol_error",
                "число эмбеддингов не совпало с размером входа",
                {},
            )
        indices: list[int] = []
        for item in data:
            if not isinstance(item, dict):
                raise ServiceError(
                    "model_protocol_error",
                    "элемент data должен быть объектом",
                    {},
                )
            idx = item.get("index")
            if isinstance(idx, bool) or not isinstance(idx, int):
                raise ServiceError(
                    "model_protocol_error",
                    "элемент data должен содержать целочисленный index",
                    {},
                )
            indices.append(idx)
        if sorted(indices) != list(range(len(texts))):
            raise ServiceError(
                "model_protocol_error",
                "индексы эмбеддингов должны быть перестановкой 0..N-1",
                {},
            )
        ordered = sorted(data, key=lambda item: item["index"])
        embeddings: list[list[float]] = []
        dims: int | None = None
        for row in ordered:
            if not isinstance(row, dict) or not isinstance(row.get("embedding"), list):
                raise ServiceError(
                    "model_protocol_error",
                    "элемент data должен содержать массив embedding",
                    {},
                )
            vec_raw = row["embedding"]
            if not vec_raw:
                raise ServiceError(
                    "model_protocol_error",
                    "вектор эмбеддинга не должен быть пустым",
                    {},
                )
            vec: list[float] = []
            for num in vec_raw:
                if (
                    isinstance(num, bool)
                    or not isinstance(num, (int, float))
                    or not math.isfinite(float(num))
                ):
                    raise ServiceError(
                        "model_protocol_error",
                        "компонента эмбеддинга должна быть конечным числом",
                        {},
                    )
                vec.append(float(num))
            if dims is None:
                dims = len(vec)
            elif dims != len(vec):
                raise ServiceError(
                    "model_protocol_error",
                    "размерность эмбеддингов различается внутри ответа",
                    {},
                )
            embeddings.append(vec)
        observed_model = (
            parsed.get("model")
            if isinstance(parsed.get("model"), str) and parsed.get("model")
            else resolved_model
        )
        if emit is not None:
            await emit(
                "model.embed",
                {
                    "model": observed_model,
                    "count": len(embeddings),
                    "dimensions": dims or 0,
                    "total_ms": _ms(time.monotonic() - started),
                },
            )
        return {
            "embeddings": cast(list[JsonValue], embeddings),
            "model": observed_model,
            "dimensions": dims or 0,
        }

    async def _read_json_bytes(self, sdk_resp: Any) -> bytes:
        limit = self._config.max_response_bytes
        buf = bytearray()
        async for chunk in sdk_resp.iter_bytes():
            buf += chunk
            if len(buf) > limit:
                raise ServiceError(
                    "model_response_too_large",
                    "размер ответа превышает лимит",
                    {"measured_bytes": len(buf), "limit": limit},
                )
        return bytes(buf)

    async def _fail(self, emit: Emit | None, diag: CallDiagnostics) -> None:
        if emit is None:
            return
        await emit("model.failure", response_event(diag))

    async def _read_stream(
        self,
        sdk_resp: Any,
        diag: CallDiagnostics,
        send_started: float,
        *,
        on_delta: OnDelta | None = None,
    ) -> AssemblyResult:
        limit = self._config.max_response_bytes
        framer = SseFramer()
        assembler = ResponseAssembler()
        digest = hashlib.sha256()
        pending = bytearray()
        hashed = 0
        total = 0
        done = False

        async def consume(events: list[SseEvent]) -> bool:
            nonlocal hashed, done
            for event in events:
                elapsed = _ms(time.monotonic() - send_started)
                if diag.first_event_ms is None:
                    diag.first_event_ms = elapsed
                assembler.feed(event.data)
                if assembler.reasoning_seen:
                    diag.reasoning_seen = True
                if diag.first_content_ms is None and assembler.content_seen:
                    diag.first_content_ms = elapsed
                if on_delta is not None and assembler.last_content_delta:
                    await on_delta(assembler.last_content_delta)
                if event.data.strip() == "[DONE]":
                    done = True
                    break
            take = framer.boundary_offset - hashed
            if take > 0:
                digest.update(pending[:take])
                del pending[:take]
                hashed += take
            return done

        chunk_iter = sdk_resp.iter_bytes()
        try:
            async for chunk in chunk_iter:
                total += len(chunk)
                diag.response_bytes = total
                pending += chunk
                events = framer.feed(chunk)
                if framer.boundary_offset > limit:
                    raise ServiceError(
                        "model_response_too_large",
                        "размер ответа превышает лимит",
                        {"measured_bytes": framer.boundary_offset, "limit": limit},
                    )
                await consume(events)
                if done:
                    break
                if total > limit:
                    raise ServiceError(
                        "model_response_too_large",
                        "размер ответа превышает лимит",
                        {"measured_bytes": total, "limit": limit},
                    )
        finally:
            await chunk_iter.aclose()
        if not done:
            await consume(framer.finish())
        result = assembler.finish()
        diag.response_bytes = hashed
        diag.response_sha256 = digest.hexdigest()
        diag.stream_complete = True
        return result


def _parse_retry_after(value: str | None) -> float | None:
    if not value:
        return None
    stripped = value.strip()
    if not stripped:
        return None
    try:
        seconds = float(stripped)
        if math.isfinite(seconds) and seconds >= 0.0:
            return min(seconds, _MAX_RETRY_DELAY_SECONDS)
    except ValueError:
        pass
    try:
        dt = parsedate_to_datetime(stripped)
    except (TypeError, ValueError, IndexError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    delta = (dt - datetime.now(timezone.utc)).total_seconds()
    return min(max(delta, 0.0), _MAX_RETRY_DELAY_SECONDS)


def _retry_delay(attempt: int, base_delay: float, retry_after: str | None) -> float:
    parsed = _parse_retry_after(retry_after)
    if parsed is not None:
        return parsed
    if base_delay <= 0.0:
        return 0.0
    exp_delay = min(base_delay * (2**attempt), _MAX_RETRY_DELAY_SECONDS)
    return random.uniform(0.5 * exp_delay, exp_delay)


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


def _sdk_network_error(exc: BaseException, *, timeout: bool) -> ServiceError:
    cause = exc.__cause__
    if isinstance(cause, httpx.HTTPError):
        return _network_error(cause)
    if timeout:
        return ServiceError(
            "model_timeout", "таймаут при обращении к провайдеру", {"phase": "request"}
        )
    return ServiceError(
        "model_transport_error",
        "ошибка сети при обращении к провайдеру",
        {"phase": "request"},
    )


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
