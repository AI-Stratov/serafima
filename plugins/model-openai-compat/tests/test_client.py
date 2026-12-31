from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import AsyncIterable, AsyncIterator, Callable, Coroutine
from dataclasses import replace
from typing import Any, cast

import httpx
import pytest
from serafima_plugin_api import ServiceError
from serafima_plugin_api.context import JsonObject

from serafima_model_openai_compat.client import CallResult, OpenAICompatClient
from serafima_model_openai_compat.config import ModelConfig

from conftest import (
    ALIAS,
    CR_DONE_PREFIX_BYTES,
    CR_DONE_PREFIX_HASH,
    TEXT_STOP_OUTPUT,
    assemble_sse,
    data_bytes,
    done_wire,
    text_input,
)

TOKEN = "secret-token-value-123"

CONFIG = ModelConfig(
    endpoint_url="https://gateway.example.invalid/v1/chat/completions",
    model_alias=ALIAS,
    credential_env="SERAFIMA_GLM_TOKEN",
    ca_file=None,
    connect_timeout_seconds=15.0,
    read_idle_timeout_seconds=120.0,
    request_deadline_seconds=300.0,
    max_concurrent_requests=2,
    max_request_bytes=900000,
    max_response_bytes=4194304,
    max_retries=0,
)

DONE_MARKER = b"data: [DONE]\n\n"

Handler = (
    Callable[[httpx.Request], httpx.Response]
    | Callable[[httpx.Request], Coroutine[Any, Any, httpx.Response]]
)

StreamBody = bytes | AsyncIterable[bytes]


def make_client(handler: Handler, **overrides: Any) -> OpenAICompatClient:
    config = replace(CONFIG, **overrides) if overrides else CONFIG
    return OpenAICompatClient(config, TOKEN, transport=httpx.MockTransport(handler))


def sse_response(
    handler_body: StreamBody, headers: dict[str, str] | None = None
) -> httpx.Response:
    return httpx.Response(
        200, headers={"x-request-id": "req-1", **(headers or {})}, content=handler_body
    )


def done_prefix(wire: bytes) -> bytes:
    return wire[: wire.index(DONE_MARKER) + len(DONE_MARKER)]


@pytest.mark.asyncio
async def test_end_to_end_text_stop() -> None:
    seen: list[httpx.Request] = []
    wire = data_bytes("text_stop.sse")

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return sse_response(wire)

    events: list[tuple[str, JsonObject]] = []

    async def emit(kind: str, payload: JsonObject) -> None:
        events.append((kind, payload))

    client = make_client(handler)
    try:
        result = await client.complete(text_input(), emit=emit)
    finally:
        await client.close()

    assert result.output == assemble_sse(wire).output
    assert result.output["finish_reason"] == "stop"
    assert len(seen) == 1
    request = seen[0]
    assert request.headers["Authorization"] == f"Bearer {TOKEN}"
    assert request.headers["Content-Type"] == "application/json"
    assert request.headers["Accept"] == "text/event-stream, application/json"
    assert (
        hashlib.sha256(request.content).hexdigest() == result.diagnostics.request_sha256
    )

    diag = result.diagnostics
    assert diag.status == 200
    assert diag.stream_complete is True
    assert diag.http_attempt_started == 1
    assert diag.provider_request_id == "req-1"
    assert diag.observed_model == "glm-5.3"
    assert diag.finish_reason == "stop"
    assert diag.usage is not None and diag.usage["total_tokens"] == 14
    assert diag.response_bytes == len(done_prefix(wire))
    assert diag.response_sha256 == hashlib.sha256(done_prefix(wire)).hexdigest()
    assert diag.queue_wait_ms is not None
    assert diag.first_event_ms is not None
    assert diag.first_content_ms is not None
    assert diag.total_ms is not None
    assert diag.request_elapsed_ms is not None
    assert diag.error_code is None
    assert [kind for kind, _ in events] == ["model.request", "model.response"]
    assert set(events[0][1]) == {
        "endpoint_url",
        "requested_alias",
        "wire_body",
        "request_sha256",
        "queue_wait_ms",
    }
    assert events[0][1]["wire_body"]["model"] == ALIAS


@pytest.mark.parametrize(
    ("status", "code"),
    [
        (401, "model_auth_failed"),
        (403, "model_auth_failed"),
        (404, "model_unavailable"),
        (408, "model_timeout"),
        (413, "model_request_rejected"),
        (429, "model_rate_limited"),
        (500, "model_unavailable"),
        (503, "model_unavailable"),
        (302, "model_http_error"),
    ],
)
@pytest.mark.asyncio
async def test_status_mapping(status: int, code: str) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, content=b'{"error":"BAD-TOKEN-BODY"}')

    client = make_client(handler)
    try:
        with pytest.raises(ServiceError) as exc_info:
            await client.complete(text_input())
    finally:
        await client.close()

    exc = exc_info.value
    assert exc.code == code
    assert exc.details.get("status") == status
    if status == 408:
        assert exc.details == {"phase": "http_status", "status": 408}
    assert "BAD-TOKEN-BODY" not in exc.message
    assert "BAD-TOKEN-BODY" not in json.dumps(exc.details)


@pytest.mark.parametrize(
    ("error", "code", "phase"),
    [
        (httpx.ConnectError("connection refused"), "model_transport_error", "connect"),
        (httpx.ConnectTimeout("timed out"), "model_timeout", "connect"),
        (httpx.ReadTimeout("idle"), "model_timeout", "read"),
        (httpx.WriteError("broken pipe"), "model_transport_error", "write"),
        (httpx.PoolTimeout("pool"), "model_timeout", "pool"),
        (httpx.RemoteProtocolError("reset"), "model_transport_error", "read"),
    ],
)
@pytest.mark.asyncio
async def test_network_errors(error: httpx.HTTPError, code: str, phase: str) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise error

    client = make_client(handler)
    try:
        with pytest.raises(ServiceError) as exc_info:
            await client.complete(text_input())
    finally:
        await client.close()

    exc = exc_info.value
    assert exc.code == code
    assert exc.details == {"phase": phase}
    assert TOKEN not in exc.message
    assert "connection refused" not in exc.message


@pytest.mark.asyncio
async def test_cancel_mid_stream_closes_response_and_frees_slot() -> None:
    consumed = asyncio.Event()
    closed = False
    mode = {"first": True}

    async def body() -> AsyncIterator[bytes]:
        nonlocal closed
        try:
            yield b'data: {"id":"c","model":"glm-5.3","choices":[{"index":0,"delta":{"content":"hi"},"finish_reason":null}]}\n\n'
            consumed.set()
            await asyncio.sleep(10)
        finally:
            closed = True

    def handler(request: httpx.Request) -> httpx.Response:
        if mode["first"]:
            mode["first"] = False
            return sse_response(body())
        return sse_response(data_bytes("text_stop.sse"))

    client = make_client(handler)
    try:
        task = asyncio.create_task(client.complete(text_input()))
        await asyncio.wait_for(consumed.wait(), 2)
        await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert closed

        follow = await asyncio.wait_for(client.complete(text_input()), 2)
        assert follow.output["finish_reason"] == "stop"
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_deadline_during_stream() -> None:
    closed = False

    async def body() -> AsyncIterator[bytes]:
        nonlocal closed
        try:
            yield b'data: {"id":"c","model":"glm-5.3","choices":[{"index":0,"delta":{"content":"hi"},"finish_reason":null}]}\n\n'
            await asyncio.sleep(10)
        finally:
            closed = True

    def handler(request: httpx.Request) -> httpx.Response:
        return sse_response(body())

    events: list[tuple[str, JsonObject]] = []

    async def emit(kind: str, payload: JsonObject) -> None:
        events.append((kind, payload))

    client = make_client(handler, request_deadline_seconds=0.15)
    try:
        with pytest.raises(ServiceError) as exc_info:
            await client.complete(text_input(), emit=emit)
    finally:
        await client.close()

    assert exc_info.value.code == "model_deadline"
    assert exc_info.value.details == {"phase": "request"}
    assert closed
    assert [kind for kind, _ in events] == ["model.request", "model.failure"]
    failure = events[-1][1]
    assert failure["error_code"] == "model_deadline"
    assert failure["http_attempt_started"] == 1
    assert failure["stream_complete"] is False
    assert failure["response_sha256"] is None
    assert failure["response_bytes"] > 0


@pytest.mark.asyncio
async def test_deadline_while_waiting_for_slot() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return sse_response(data_bytes("text_stop.sse"))

    client = make_client(
        handler, max_concurrent_requests=1, request_deadline_seconds=0.2
    )
    try:
        await client._semaphore.acquire()
        try:
            with pytest.raises(ServiceError) as exc_info:
                await client.complete(text_input())
        finally:
            client._semaphore.release()
    finally:
        await client.close()

    assert exc_info.value.code == "model_deadline"
    assert exc_info.value.details == {"phase": "queue"}


@pytest.mark.asyncio
async def test_max_response_bytes_on_read() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return sse_response(data_bytes("text_stop.sse"))

    client = make_client(handler, max_response_bytes=64)
    try:
        with pytest.raises(ServiceError) as exc_info:
            await client.complete(text_input())
    finally:
        await client.close()

    exc = exc_info.value
    assert exc.code == "model_response_too_large"
    assert exc.details["limit"] == 64
    assert exc.details["measured_bytes"] > 64


READ_AHEAD = b'data: {"junk":1' + b"x" * 64


@pytest.mark.asyncio
async def test_read_ahead_after_done_excluded_from_limit_and_digest() -> None:
    wire = data_bytes("text_stop.sse")
    prefix = done_prefix(wire)

    def handler(request: httpx.Request) -> httpx.Response:
        return sse_response(prefix + READ_AHEAD)

    client = make_client(handler, max_response_bytes=len(prefix))
    try:
        result = await client.complete(text_input())
    finally:
        await client.close()

    assert result.output["finish_reason"] == "stop"
    diag = result.diagnostics
    assert diag.response_bytes == len(prefix)
    assert diag.response_sha256 == hashlib.sha256(prefix).hexdigest()


@pytest.mark.asyncio
async def test_read_ahead_invalid_utf8_excluded() -> None:
    wire = data_bytes("text_stop.sse")
    prefix = done_prefix(wire)

    def handler(request: httpx.Request) -> httpx.Response:
        return sse_response(prefix + b"\xff\xfe data: {broken}" + b"z" * 64)

    client = make_client(handler, max_response_bytes=len(prefix))
    try:
        result = await client.complete(text_input())
    finally:
        await client.close()

    assert result.output["finish_reason"] == "stop"
    diag = result.diagnostics
    assert diag.response_bytes == len(prefix)
    assert diag.response_sha256 == hashlib.sha256(prefix).hexdigest()


@pytest.mark.asyncio
async def test_prefix_over_limit_rejected_even_when_done_in_same_chunk() -> None:
    wire = data_bytes("text_stop.sse")
    prefix = done_prefix(wire)

    def handler(request: httpx.Request) -> httpx.Response:
        return sse_response(prefix + READ_AHEAD)

    client = make_client(handler, max_response_bytes=len(prefix) - 1)
    try:
        with pytest.raises(ServiceError) as exc_info:
            await client.complete(text_input())
    finally:
        await client.close()

    assert exc_info.value.code == "model_response_too_large"
    assert exc_info.value.details == {
        "measured_bytes": len(prefix),
        "limit": len(prefix) - 1,
    }


CHUNK = 1024 * 1024


@pytest.mark.parametrize("tail", [b"\xff", b": ignored\r\rZ"])
@pytest.mark.parametrize("split", ["whole", "213+11", "byte"])
@pytest.mark.asyncio
async def test_done_tail_after_cr_done_identical_across_splits(
    tail: bytes, split: str
) -> None:
    wire = done_wire(eol=b"\r", tail=tail)
    if split == "whole":
        pieces = [wire]
    elif split == "213+11":
        pieces = [wire[:213], wire[213:]]
    else:
        pieces = [wire[index : index + 1] for index in range(len(wire))]

    async def body() -> AsyncIterator[bytes]:
        for piece in pieces:
            if piece:
                yield piece

    def handler(request: httpx.Request) -> httpx.Response:
        return sse_response(body())

    client = make_client(handler)
    try:
        result = await client.complete(text_input())
    finally:
        await client.close()

    assert result.output == TEXT_STOP_OUTPUT
    diag = result.diagnostics
    assert diag.stream_complete is True
    assert diag.response_bytes == CR_DONE_PREFIX_BYTES
    assert diag.response_sha256 == CR_DONE_PREFIX_HASH


@pytest.mark.asyncio
async def test_stream_without_newlines_capped_at_raw_total() -> None:
    limit = 2 * CHUNK

    async def body() -> AsyncIterator[bytes]:
        for _ in range(8):
            yield b"x" * CHUNK

    def handler(request: httpx.Request) -> httpx.Response:
        return sse_response(body())

    events: list[tuple[str, JsonObject]] = []

    async def emit(kind: str, payload: JsonObject) -> None:
        events.append((kind, payload))

    client = make_client(handler, max_response_bytes=limit)
    try:
        with pytest.raises(ServiceError) as exc_info:
            await client.complete(text_input(), emit=emit)
    finally:
        await client.close()

    exc = exc_info.value
    assert exc.code == "model_response_too_large"
    assert exc.details == {"measured_bytes": limit + CHUNK, "limit": limit}
    failure = events[-1][1]
    assert failure["response_bytes"] == limit + CHUNK


@pytest.mark.asyncio
async def test_multichunk_done_with_junk_still_within_prefix_limit() -> None:
    wire = data_bytes("text_stop.sse")
    prefix = done_prefix(wire)
    split = len(prefix) // 2

    async def body() -> AsyncIterator[bytes]:
        yield prefix[:split]
        yield prefix[split:] + READ_AHEAD

    def handler(request: httpx.Request) -> httpx.Response:
        return sse_response(body())

    client = make_client(handler, max_response_bytes=len(prefix))
    try:
        result = await client.complete(text_input())
    finally:
        await client.close()

    assert result.output["finish_reason"] == "stop"
    diag = result.diagnostics
    assert diag.response_bytes == len(prefix)
    assert diag.response_sha256 == hashlib.sha256(prefix).hexdigest()


@pytest.mark.asyncio
async def test_default_transport_pool_limits_and_no_env_ca() -> None:
    client = OpenAICompatClient(CONFIG, TOKEN)
    try:
        pool = cast(Any, cast(Any, client._http._transport)._pool)
        assert pool._max_connections == CONFIG.max_concurrent_requests

        def handler(request: httpx.Request) -> httpx.Response:
            return sse_response(data_bytes("text_stop.sse"))

        client._http._transport = httpx.MockTransport(handler)
        result = await client.complete(text_input())
    finally:
        await client.close()

    assert result.output["finish_reason"] == "stop"


@pytest.mark.asyncio
async def test_default_transport_ignores_ssl_cert_env(monkeypatch: Any) -> None:
    monkeypatch.setenv("SSL_CERT_FILE", "/nonexistent/ca.pem")
    client = OpenAICompatClient(CONFIG, TOKEN)
    try:
        assert client._http._transport is not None
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_semaphore_limits_to_two_concurrent() -> None:
    active = 0
    peak = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.05)
        active -= 1
        return sse_response(data_bytes("text_stop.sse"))

    client = make_client(handler)
    try:
        results = await asyncio.gather(
            *(client.complete(text_input()) for _ in range(3))
        )
    finally:
        await client.close()

    assert len(results) == 3
    assert peak == 2
    assert all(isinstance(result, CallResult) for result in results)


@pytest.mark.asyncio
async def test_diagnostics_never_contain_token() -> None:
    events: list[tuple[str, JsonObject]] = []

    async def emit(kind: str, payload: JsonObject) -> None:
        events.append((kind, payload))

    def ok_handler(request: httpx.Request) -> httpx.Response:
        return sse_response(data_bytes("text_stop.sse"))

    def denied_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, content=b"unauthorized")

    def broken_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    client = make_client(ok_handler)
    try:
        await client.complete(text_input(), emit=emit)
    finally:
        await client.close()
    client = make_client(denied_handler)
    try:
        with pytest.raises(ServiceError):
            await client.complete(text_input(), emit=emit)
    finally:
        await client.close()
    client = make_client(broken_handler)
    try:
        with pytest.raises(ServiceError):
            await client.complete(text_input(), emit=emit)
    finally:
        await client.close()

    rendered = json.dumps([payload for _, payload in events], ensure_ascii=False)
    assert TOKEN not in rendered
    assert "Authorization" not in rendered
    assert "Bearer" not in rendered
    assert len(events) == 6
    assert [kind for kind, _ in events] == [
        "model.request",
        "model.response",
        "model.request",
        "model.failure",
        "model.request",
        "model.failure",
    ]
    assert events[3][1]["error_code"] == "model_auth_failed"
    assert events[5][1]["error_code"] == "model_transport_error"


@pytest.mark.asyncio
async def test_trace_failure_before_http() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return sse_response(data_bytes("text_stop.sse"))

    async def emit(kind: str, payload: JsonObject) -> None:
        raise ServiceError("trace_failed", "trace недоступен", {})

    client = make_client(handler)
    try:
        with pytest.raises(ServiceError) as exc_info:
            await client.complete(text_input(), emit=emit)
    finally:
        await client.close()

    assert seen == []
    assert exc_info.value.code == "trace_failed"


@pytest.mark.asyncio
async def test_request_id_bounded_to_256() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return sse_response(
            data_bytes("text_stop.sse"), headers={"x-request-id": "r" * 300}
        )

    client = make_client(handler)
    try:
        result = await client.complete(text_input())
    finally:
        await client.close()

    assert result.diagnostics.provider_request_id == "r" * 256


@pytest.mark.asyncio
async def test_stream_on_delta_emits_incremental_chunks() -> None:
    chunks: list[str] = []

    async def body() -> AsyncIterator[bytes]:
        yield b'data: {"id":"c","model":"glm-5.3","choices":[{"index":0,"delta":{"role":"assistant","content":"Hello "},"finish_reason":null}]}\n\n'
        yield b'data: {"id":"c","model":"glm-5.3","choices":[{"index":0,"delta":{"content":"world!"},"finish_reason":null}]}\n\n'
        yield b'data: {"id":"c","model":"glm-5.3","choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}\n\n'
        yield b"data: [DONE]\n\n"

    async def on_delta(text: str) -> None:
        chunks.append(text)

    client = make_client(lambda _req: sse_response(body()))
    try:
        result = await client.complete(text_input(), on_delta=on_delta)
    finally:
        await client.close()

    assert chunks == ["Hello ", "world!"]
    assert result.output["message"]["content"] == "Hello world!"


def test_parse_json_completion_extracts_cached_and_reasoning_tokens() -> None:
    from serafima_model_openai_compat.response import assemble_json_completion

    raw = json.dumps(
        {
            "model": "gpt-test",
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": "ok"},
                    "finish_reason": "stop",
                }
            ],
            "usage": {
                "prompt_tokens": 100,
                "completion_tokens": 40,
                "total_tokens": 140,
                "prompt_tokens_details": {"cached_tokens": 30},
                "completion_tokens_details": {"reasoning_tokens": 15},
            },
        }
    ).encode("utf-8")
    res = assemble_json_completion(raw)
    assert res.usage == {
        "prompt_tokens": 100,
        "completion_tokens": 40,
        "total_tokens": 140,
        "cached_prompt_tokens": 30,
        "reasoning_tokens": 15,
    }


@pytest.mark.asyncio
async def test_non_stream_request_sets_stream_false_and_no_stream_options() -> None:
    seen_bodies: list[dict[str, Any]] = []
    seen_accept: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_bodies.append(json.loads(request.content.decode("utf-8")))
        seen_accept.append(request.headers.get("accept", ""))
        return httpx.Response(
            200,
            headers={"content-type": "application/json"},
            content=json.dumps(
                {
                    "model": ALIAS,
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": "ok"},
                            "finish_reason": "stop",
                        }
                    ],
                }
            ).encode("utf-8"),
        )

    client = make_client(handler, stream=False, include_stream_usage=True)
    try:
        result = await client.complete(text_input())
    finally:
        await client.close()

    assert result.output["message"]["content"] == "ok"
    assert seen_bodies[0]["stream"] is False
    assert "stream_options" not in seen_bodies[0]
    assert seen_accept[0] == "application/json"


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [429, 502, 503, 504])
async def test_retry_succeeds_on_transient_http_statuses(status: int) -> None:
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            headers = {"retry-after": "0"} if status == 429 else {}
            return httpx.Response(status, headers=headers, content=b'{"error":"temp"}')
        return sse_response(data_bytes("text_stop.sse"))

    client = make_client(handler, max_retries=3, retry_base_delay_seconds=0.001)
    try:
        result = await client.complete(text_input())
    finally:
        await client.close()

    assert attempts == 3
    assert result.diagnostics.http_attempt_started == 3
    assert result.output["finish_reason"] == "stop"


@pytest.mark.asyncio
async def test_retry_succeeds_on_network_and_sse_provider_error() -> None:
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise httpx.ConnectError("transient connect")
        if attempts == 2:
            raise httpx.ReadTimeout("transient read")
        if attempts == 3:
            return sse_response(data_bytes("error_event.sse"))
        return sse_response(data_bytes("text_stop.sse"))

    client = make_client(handler, max_retries=3, retry_base_delay_seconds=0.001)
    try:
        result = await client.complete(text_input())
    finally:
        await client.close()

    assert attempts == 4
    assert result.diagnostics.http_attempt_started == 4
    assert result.output["finish_reason"] == "stop"


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [400, 401, 403, 404, 422])
async def test_non_retryable_http_statuses_fail_on_first_attempt(status: int) -> None:
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(status, content=b'{"error":"fatal"}')

    client = make_client(handler, max_retries=3, retry_base_delay_seconds=0.001)
    try:
        with pytest.raises(ServiceError):
            await client.complete(text_input())
    finally:
        await client.close()

    assert attempts == 1


@pytest.mark.asyncio
async def test_request_deadline_none_and_reasoning_seen_without_usage_tokens() -> None:
    events: list[tuple[str, JsonObject]] = []

    async def emit(kind: str, payload: JsonObject) -> None:
        events.append((kind, payload))

    sse_ok = (
        b'data: {"model":"glm-max","choices":[{"index":0,'
        b'"delta":{"role":"assistant","reasoning_content":"thinking"},'
        b'"finish_reason":null}]}\n\n'
        b'data: {"model":"glm-max","choices":[{"index":0,'
        b'"delta":{"content":"done"},"finish_reason":"stop"}],'
        b'"usage":{"prompt_tokens":10,"completion_tokens":5,"total_tokens":15,'
        b'"prompt_tokens_details":{"cached_tokens":0},'
        b'"completion_tokens_details":{"reasoning_tokens":0}}}\n\n'
        b"data: [DONE]\n\n"
    )
    client = make_client(
        lambda _req: sse_response(sse_ok),
        request_deadline_seconds=None,
    )
    try:
        result = await client.complete(text_input(), emit=emit)
    finally:
        await client.close()

    assert result.diagnostics.reasoning_seen is True
    assert result.diagnostics.usage is not None
    assert result.diagnostics.usage["reasoning_tokens"] == 0
    assert result.diagnostics.usage["cached_prompt_tokens"] == 0
    assert events[-1][0] == "model.response"
    assert events[-1][1]["reasoning_seen"] is True

    sse_aborted = (
        b'data: {"model":"glm-max","choices":[{"index":0,'
        b'"delta":{"role":"assistant","reasoning_content":"partial thought"},'
        b'"finish_reason":null}]}\n\n'
        b'data: {"model":"glm-max","choices":[{"index":0,'
        b'"delta":{},"finish_reason":"stop"}]}\n\n'
        b"data: [DONE]\n\n"
    )
    events.clear()
    fail_client = make_client(
        lambda _req: sse_response(sse_aborted),
        request_deadline_seconds=None,
    )
    try:
        with pytest.raises(ServiceError):
            await fail_client.complete(text_input(), emit=emit)
    finally:
        await fail_client.close()

    assert events[-1][0] == "model.failure"
    assert events[-1][1]["reasoning_seen"] is True
