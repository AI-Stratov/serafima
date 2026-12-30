from __future__ import annotations

import asyncio
import hashlib
import json
import math
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import cast

import httpx

from serafima_plugin_api import ServiceError
from serafima_plugin_api.context import JsonObject, JsonValue
from serafima_plugin_sdk import validate_complete_output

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

_FINISH_MAP = {
    "stop": "stop",
    "tool_calls": "tool_calls",
    "length": "length",
    "content_filter": "filtered",
}


@dataclass(frozen=True)
class CallResult:
    output: JsonObject
    diagnostics: CallDiagnostics


def _assemble_json_completion(raw_bytes: bytes, diag: CallDiagnostics) -> AssemblyResult:
    try:
        parsed = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise ServiceError(
            "model_protocol_error", "ответ JSON не удалось разобрать", {}
        ) from exc
    if not isinstance(parsed, dict):
        raise ServiceError(
            "model_protocol_error", "ответ должен быть JSON-объектом", {}
        )
    if "error" in parsed:
        raise ServiceError(
            "model_provider_error", "провайдер вернул ошибку в ответе", {}
        )
    choices = parsed.get("choices")
    if not isinstance(choices, list) or len(choices) != 1:
        raise ServiceError(
            "model_protocol_error", "choices должен содержать ровно один элемент", {}
        )
    choice = choices[0]
    if not isinstance(choice, dict):
        raise ServiceError("model_protocol_error", "choice должен быть объектом", {})
    msg = choice.get("message")
    if not isinstance(msg, dict):
        raise ServiceError(
            "model_protocol_error", "choice.message должен быть объектом", {}
        )
    raw_finish = choice.get("finish_reason")
    if not isinstance(raw_finish, str) or not raw_finish:
        raise ServiceError(
            "model_protocol_error", "finish_reason должен быть непустой строкой", {}
        )
    finish_reason = _FINISH_MAP.get(raw_finish, "other")
    content = msg.get("content")
    if content is not None and not isinstance(content, str):
        raise ServiceError(
            "model_protocol_error", "message.content должен быть строкой или null", {}
        )
    tool_calls_out: list[JsonObject] = []
    raw_tools = msg.get("tool_calls") or []
    if not isinstance(raw_tools, list):
        raise ServiceError(
            "model_protocol_error", "message.tool_calls должен быть массивом", {}
        )
    for item in raw_tools:
        if not isinstance(item, dict):
            raise ServiceError(
                "model_protocol_error", "tool_call должен быть объектом", {}
            )
        fn = item.get("function")
        if not isinstance(fn, dict):
            raise ServiceError(
                "model_protocol_error", "tool_call.function должен быть объектом", {}
            )
        call_id = item.get("id")
        name = fn.get("name")
        args_raw = fn.get("arguments", "{}")
        if (
            not isinstance(call_id, str)
            or not call_id
            or not isinstance(name, str)
            or not name
        ):
            raise ServiceError(
                "model_protocol_error", "tool_call требует id и function.name", {}
            )
        if isinstance(args_raw, str):
            try:
                args_obj = json.loads(args_raw)
            except ValueError as exc:
                raise ServiceError(
                    "model_protocol_error", "arguments не является JSON", {}
                ) from exc
        elif isinstance(args_raw, dict):
            args_obj = args_raw
        else:
            raise ServiceError(
                "model_protocol_error", "arguments должен быть JSON-строкой или объектом", {}
            )
        if not isinstance(args_obj, dict):
            raise ServiceError(
                "model_protocol_error", "arguments должен быть JSON-объектом", {}
            )
        tool_calls_out.append(
            {"id": call_id, "name": name, "arguments": cast(JsonObject, args_obj)}
        )
    output: JsonObject = {
        "message": {
            "role": "assistant",
            "content": content,
            "tool_calls": cast(list[JsonValue], tool_calls_out),
        },
        "finish_reason": finish_reason,
    }
    validate_complete_output(output, "output")
    usage_raw = parsed.get("usage")
    usage: JsonObject | None = None
    if isinstance(usage_raw, dict):
        usage = {
            "prompt_tokens": _opt_int(usage_raw.get("prompt_tokens")),
            "completion_tokens": _opt_int(usage_raw.get("completion_tokens")),
            "total_tokens": _opt_int(usage_raw.get("total_tokens")),
            "cached_prompt_tokens": None,
            "reasoning_tokens": None,
        }
    model = parsed.get("model") if isinstance(parsed.get("model"), str) else None
    fp = (
        parsed.get("system_fingerprint")
        if isinstance(parsed.get("system_fingerprint"), str)
        else None
    )
    diag.response_bytes = len(raw_bytes)
    diag.response_sha256 = hashlib.sha256(raw_bytes).hexdigest()
    diag.stream_complete = False
    return AssemblyResult(
        output=output,
        usage=usage,
        observed_model=model,
        system_fingerprint=fp,
        reasoning_seen=False,
        provider_finish_reason=raw_finish,
        discarded_partial_calls=0,
    )


def _opt_int(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


class OpenAICompatClient:
    def __init__(
        self,
        config: ModelConfig,
        token: str | None = None,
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
        headers: dict[str, str] = {}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        self._client = httpx.AsyncClient(
            transport=transport,
            headers=headers,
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
                        chat_url,
                        headers={
                            "Content-Type": "application/json",
                            "Accept": "text/event-stream, application/json",
                        },
                        content=wire.payload,
                    ) as response:
                        diag.status = response.status_code
                        diag.provider_request_id = _request_id(response)
                        if response.status_code != 200:
                            raise _status_error(response.status_code)
                        content_type = (
                            response.headers.get("content-type", "").lower()
                        )
                        if "application/json" in content_type:
                            raw_bytes = await self._read_json_bytes(response)
                            elapsed = _ms(time.monotonic() - send_started)
                            diag.first_event_ms = elapsed
                            diag.first_content_ms = elapsed
                            result = _assemble_json_completion(raw_bytes, diag)
                        else:
                            result = await self._read_stream(
                                response, diag, send_started
                            )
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

    async def embed(
        self, payload: JsonObject, emit: Emit | None = None
    ) -> JsonObject:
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
        url = config.embeddings_endpoint_url
        started = time.monotonic()
        try:
            async with asyncio.timeout(config.request_deadline_seconds):
                async with self._semaphore:
                    response = await self._client.post(
                        url,
                        headers={
                            "Content-Type": "application/json",
                            "Accept": "application/json",
                        },
                        content=body_bytes,
                    )
                    if response.status_code != 200:
                        raise _status_error(response.status_code)
                    if len(response.content) > config.max_response_bytes:
                        raise ServiceError(
                            "model_response_too_large",
                            "размер ответа эмбеддингов превышает лимит",
                            {
                                "measured_bytes": len(response.content),
                                "limit": config.max_response_bytes,
                            },
                        )
                    parsed = json.loads(response.content.decode("utf-8"))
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
        ordered = sorted(
            data,
            key=lambda item: (
                item.get("index", 0) if isinstance(item, dict) else 0
            ),
        )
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
                    "model_protocol_error", "вектор эмбеддинга не должен быть пустым", {}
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

    async def _read_json_bytes(self, response: httpx.Response) -> bytes:
        limit = self._config.max_response_bytes
        buf = bytearray()
        async for chunk in response.aiter_bytes():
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
