import asyncio
import json

import pytest
from starlette.websockets import WebSocketDisconnect

from serafima_client_gateway.receive_budget import (
    CLOSE_TOO_BIG,
    CLOSE_UNSUPPORTED_DATA,
    REQUEST_CAP,
)
from serafima_client_gateway.wire import (
    CLOSE_PROTOCOL_ERROR,
    MAX_INFLIGHT,
    TextSession,
)

from harness_env import build, make_config


class FakeWebSocket:
    def __init__(self, incoming: list[dict], env=None) -> None:
        self._incoming = list(incoming)
        self._env = env
        self.sent: list[str] = []
        self.closed: tuple[int, str] | None = None

    async def receive(self) -> dict:
        if not self._incoming:
            if self.closed is None and self._env is not None and self._env.spawned:
                await asyncio.gather(*self._env.spawned, return_exceptions=True)
            raise WebSocketDisconnect(code=1000)
        return self._incoming.pop(0)

    async def send_text(self, data: str) -> None:
        self.sent.append(data)

    async def close(self, code: int = 1000, reason: str = "") -> None:
        if self.closed is None:
            self.closed = (code, reason)

    @staticmethod
    def frame(payload: dict) -> dict:
        return {
            "type": "websocket.receive",
            "text": json.dumps(payload, ensure_ascii=False),
        }


async def build_session(tmp_path, monkeypatch, incoming, assistant_setup=None):
    plugin, env, assistant = build(tmp_path, monkeypatch)
    if assistant_setup is not None:
        assistant_setup(assistant, env)
    await plugin.open()
    websocket = FakeWebSocket(incoming, env=env)
    session = TextSession(
        websocket, env, make_config(), "self_dispatch", "assistant_ensure"
    )
    return session, websocket, assistant, env, plugin


@pytest.mark.asyncio
async def test_hello_after_ensure(tmp_path, monkeypatch):
    session, ws, assistant, env, plugin = await build_session(tmp_path, monkeypatch, [])
    try:
        await session.run()
        hello = json.loads(ws.sent[0])
        assert hello == {
            "type": "hello",
            "protocol": "serafima.text.v1",
            "server_id": "gw-test",
            "conversations": [
                {"conversation_id": "c1", "title": "Основной"},
                {"conversation_id": "c2", "title": "Второй"},
            ],
            "default_conversation_id": "c1",
        }
        assert assistant.ensure_count == 2
    finally:
        await plugin.close()
        await env.cancel_spawned()


@pytest.mark.asyncio
async def test_request_roundtrip(tmp_path, monkeypatch):
    request = {
        "request_id": "req-1",
        "op": "submit",
        "conversation_id": "c1",
        "input_id": "in-1",
        "text": "привет",
        "mode": "queued",
    }
    session, ws, assistant, env, plugin = await build_session(
        tmp_path, monkeypatch, [FakeWebSocket.frame(request)]
    )
    try:
        await session.run()
        response = json.loads(ws.sent[1])
        assert response == {
            "request_id": "req-1",
            "ok": True,
            "result": {
                "conversation_id": "c1",
                "input_id": "in-1",
                "turn_id": "turn-1",
                "accepted_seq": 1,
                "requested_mode": "queued",
                "effective_mode": "queued",
                "target_turn_id": None,
                "result": "queued",
            },
        }
    finally:
        await plugin.close()
        await env.cancel_spawned()


@pytest.mark.asyncio
async def test_fragmented_text_frame_joined(tmp_path, monkeypatch):
    request = {
        "request_id": "req-1",
        "op": "get",
        "conversation_id": "c1",
        "turn_id": "turn-1",
    }
    text = json.dumps(request, ensure_ascii=False)
    half = len(text) // 2
    frame = {"type": "websocket.receive", "text": [text[:half], text[half:]]}
    session, ws, assistant, env, plugin = await build_session(
        tmp_path, monkeypatch, [frame]
    )
    try:
        await session.run()
        response = json.loads(ws.sent[1])
        assert response["request_id"] == "req-1"
        assert response["ok"] is True
        assert response["result"]["turn_id"] == "turn-1"
    finally:
        await plugin.close()
        await env.cancel_spawned()


@pytest.mark.asyncio
async def test_service_error_frame(tmp_path, monkeypatch):
    request = {
        "request_id": "req-1",
        "op": "submit",
        "conversation_id": "c-foreign",
        "input_id": "in-1",
        "text": "привет",
        "mode": "queued",
    }
    session, ws, assistant, env, plugin = await build_session(
        tmp_path, monkeypatch, [FakeWebSocket.frame(request)]
    )
    try:
        await session.run()
        response = json.loads(ws.sent[1])
        assert response["ok"] is False
        assert response["error"]["code"] == "not_found"
    finally:
        await plugin.close()
        await env.cancel_spawned()


@pytest.mark.asyncio
async def test_unexpected_exception_generic_failed(tmp_path, monkeypatch):
    session, ws, assistant, env, plugin = await build_session(tmp_path, monkeypatch, [])

    async def boom(payload, context):
        raise RuntimeError("секретная деталь traceback")

    env._services["self_dispatch"] = boom
    request = {
        "request_id": "req-1",
        "op": "get",
        "conversation_id": "c1",
        "turn_id": "t",
    }
    try:
        ws._incoming.append(FakeWebSocket.frame(request))
        await session.run()
        response = json.loads(ws.sent[1])
        assert response["ok"] is False
        assert response["error"]["code"] == "failed"
        assert "секретная" not in response["error"]["message"]
    finally:
        await plugin.close()
        await env.cancel_spawned()


@pytest.mark.asyncio
async def test_response_over_8mib_refused_without_truncation(tmp_path, monkeypatch):
    session, ws, assistant, env, plugin = await build_session(tmp_path, monkeypatch, [])
    try:
        await session._respond(
            {
                "request_id": "req-big",
                "ok": True,
                "result": {"blob": "x" * (8 * 1024 * 1024)},
            }
        )
        assert len(ws.sent) == 1
        assert json.loads(ws.sent[0]) == {
            "request_id": "req-big",
            "ok": False,
            "error": {
                "code": "entry_too_large",
                "message": "ответ превышает предел 8MiB без усечения",
            },
        }
        assert "blob" not in ws.sent[0]
    finally:
        await plugin.close()
        await env.cancel_spawned()


@pytest.mark.asyncio
async def test_request_cap_close(tmp_path, monkeypatch):
    big = {
        "request_id": "req-1",
        "op": "get",
        "conversation_id": "c1",
        "turn_id": "turn-1",
        "pad": "x" * (REQUEST_CAP + 10),
    }
    text = json.dumps(big, ensure_ascii=False)
    assert len(text.encode()) > REQUEST_CAP
    session, ws, assistant, env, plugin = await build_session(
        tmp_path, monkeypatch, [{"type": "websocket.receive", "text": text}]
    )
    try:
        await session.run()
        assert ws.closed is not None
        assert ws.closed[0] == CLOSE_TOO_BIG
        assert len(ws.sent) == 1
    finally:
        await plugin.close()
        await env.cancel_spawned()


@pytest.mark.asyncio
async def test_malformed_frame_close(tmp_path, monkeypatch):
    session, ws, assistant, env, plugin = await build_session(
        tmp_path, monkeypatch, [{"type": "websocket.receive", "text": "{не json"}]
    )
    try:
        await session.run()
        assert ws.closed is not None and ws.closed[0] == CLOSE_PROTOCOL_ERROR
    finally:
        await plugin.close()
        await env.cancel_spawned()


@pytest.mark.asyncio
async def test_binary_frame_close(tmp_path, monkeypatch):
    session, ws, assistant, env, plugin = await build_session(
        tmp_path, monkeypatch, [{"type": "websocket.receive", "bytes": b"\x00\x01"}]
    )
    try:
        await session.run()
        assert ws.closed is not None and ws.closed[0] == CLOSE_UNSUPPORTED_DATA
    finally:
        await plugin.close()
        await env.cancel_spawned()


@pytest.mark.asyncio
async def test_schema_violation_with_request_id_gives_bad_request(
    tmp_path, monkeypatch
):
    session, ws, assistant, env, plugin = await build_session(
        tmp_path,
        monkeypatch,
        [FakeWebSocket.frame({"request_id": "r1", "junk": 1})],
    )
    try:
        await session.run()
        response = json.loads(ws.sent[1])
        assert response["request_id"] == "r1"
        assert response["ok"] is False
        assert response["error"]["code"] == "bad_request"
        assert ws.closed is None
    finally:
        await plugin.close()
        await env.cancel_spawned()


@pytest.mark.asyncio
async def test_schema_violation_without_request_id_closes(tmp_path, monkeypatch):
    session, ws, assistant, env, plugin = await build_session(
        tmp_path, monkeypatch, [FakeWebSocket.frame({"junk": 1})]
    )
    try:
        await session.run()
        assert ws.closed is not None and ws.closed[0] == CLOSE_PROTOCOL_ERROR
    finally:
        await plugin.close()
        await env.cancel_spawned()


def gated_submit(env, blocked: asyncio.Event, state: dict) -> None:
    original = env._services["assistant_submit"]

    async def gated(payload, context):
        state["started"] = True
        await blocked.wait()
        return await original(payload, context)

    env._services["assistant_submit"] = gated


@pytest.mark.asyncio
async def test_duplicate_inflight_request_id_closes(tmp_path, monkeypatch):
    request = {
        "request_id": "req-1",
        "op": "submit",
        "conversation_id": "c1",
        "input_id": "in-1",
        "text": "привет",
        "mode": "queued",
    }
    blocked = asyncio.Event()
    state: dict = {"started": False}
    session, ws, assistant, env, plugin = await build_session(
        tmp_path,
        monkeypatch,
        [FakeWebSocket.frame(request), FakeWebSocket.frame(request)],
        lambda assistant, env: gated_submit(env, blocked, state),
    )
    try:
        run_task = asyncio.create_task(session.run())
        while ws.closed is None:
            await asyncio.sleep(0.001)
        assert ws.closed[0] == CLOSE_PROTOCOL_ERROR
        blocked.set()
        await asyncio.wait_for(run_task, 5)
    finally:
        blocked.set()
        await plugin.close()
        await env.cancel_spawned()


@pytest.mark.asyncio
async def test_more_than_eight_concurrent_rejected(tmp_path, monkeypatch):
    request = {
        "request_id": "req",
        "op": "submit",
        "conversation_id": "c1",
        "input_id": "in-1",
        "text": "привет",
        "mode": "queued",
    }
    blocked = asyncio.Event()
    state: dict = {"started": False}
    incoming = [
        FakeWebSocket.frame({**request, "request_id": f"r{i:02d}"})
        for i in range(MAX_INFLIGHT)
    ]
    incoming.append(FakeWebSocket.frame({**request, "request_id": "r99"}))
    session, ws, assistant, env, plugin = await build_session(
        tmp_path,
        monkeypatch,
        incoming,
        lambda assistant, env: gated_submit(env, blocked, state),
    )
    try:
        run_task = asyncio.create_task(session.run())
        while not state["started"]:
            await asyncio.sleep(0.001)
        await asyncio.sleep(0.02)
        responses = [json.loads(item) for item in ws.sent[1:]]
        rejected = [item for item in responses if item.get("request_id") == "r99"]
        assert rejected and rejected[0]["error"]["code"] == "bad_request"
        assert ws.closed is None
        blocked.set()
        await asyncio.wait_for(run_task, 5)
    finally:
        blocked.set()
        await plugin.close()
        await env.cancel_spawned()
