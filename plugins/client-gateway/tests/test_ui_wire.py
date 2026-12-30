import asyncio
import json

import pytest

from serafima_client_gateway.ui_wire import (
    CATALOG_CAP,
    MAX_INFLIGHT,
    UiSession,
    build_ui_hello,
    d_hello,
)

from harness_env import build_ui, make_ui_text_config, make_ui_text_d_config
from test_wire import FakeWebSocket


def gated_catalog(env, blocked: asyncio.Event, state: dict) -> None:
    original = env._services["catalog_read"]

    async def gated_read(payload, context):
        state["started"] = True
        await blocked.wait()
        return await original(payload, context)

    env._services["catalog_read"] = gated_read


def text_hello():
    return build_ui_hello("ui-gw-test", d_hello(make_ui_text_d_config()))


@pytest.mark.asyncio
async def test_hello_ui_only(tmp_path, monkeypatch):
    plugin, env, _ = build_ui(tmp_path, monkeypatch)
    await plugin.open()
    ws = FakeWebSocket([], env=env)
    session = UiSession(ws, env, build_ui_hello("ui-gw-test", None))
    try:
        await session.run()
        hello = json.loads(ws.sent[0])
        assert hello == {
            "type": "hello",
            "protocol": "serafima.ui.v1",
            "server_id": "ui-gw-test",
            "features": ["catalog.v1", "settings.schema.v1"],
            "text_hello": None,
        }
    finally:
        await plugin.close()
        await env.cancel_spawned()


@pytest.mark.asyncio
async def test_hello_text_pair_and_ensure(tmp_path, monkeypatch):
    plugin, env, assistant = build_ui(tmp_path, monkeypatch, text=True)
    await plugin.open()
    ws = FakeWebSocket([], env=env)
    session = UiSession(
        ws,
        env,
        text_hello(),
        dispatch_alias="self_dispatch",
        ensure_alias="assistant_ensure",
        conversations=make_ui_text_config().conversations,
    )
    try:
        await session.run()
        hello = json.loads(ws.sent[0])
        assert hello["features"] == ["catalog.v1", "settings.schema.v1", "text.v1"]
        assert hello["text_hello"]["server_id"] == "ui-gw-test"
        assert hello["text_hello"]["default_conversation_id"] == "c1"
        assert assistant.ensure_count == 2
    finally:
        await plugin.close()
        await env.cancel_spawned()


@pytest.mark.asyncio
async def test_catalog_get_passthrough(tmp_path, monkeypatch):
    snapshot = {
        "ui_catalog_revision": "rev-1",
        "instances": [{"instance_id": "formatter", "state": "ready"}],
    }
    calls = []

    async def catalog_read(payload, context=None):
        calls.append(("catalog_read", payload))
        return snapshot

    plugin, env, _ = build_ui(
        tmp_path, monkeypatch, handlers={"catalog_read": catalog_read}
    )
    await plugin.open()
    ws = FakeWebSocket(
        [FakeWebSocket.frame({"rpc_id": "r1", "op": "catalog.get", "input": {}})],
        env=env,
    )
    session = UiSession(ws, env, build_ui_hello("ui-gw-test", None))
    try:
        await session.run()
        response = json.loads(ws.sent[1])
        assert response == {
            "rpc_id": "r1",
            "ok": True,
            "result": {**snapshot, "server_id": "ui-gw-test"},
        }
        assert calls == [("catalog_read", {})]
    finally:
        await plugin.close()
        await env.cancel_spawned()


@pytest.mark.asyncio
async def test_query_envelope_passthrough(tmp_path, monkeypatch):
    envelope = {
        "request_id": "req-ui-1",
        "host_epoch": 1,
        "catalog_revision": "rev-1",
        "instance_id": "formatter",
        "query_id": "history",
        "input": {"limit": 5},
    }
    calls = []

    async def catalog_query(payload, context=None):
        calls.append(("catalog_query", payload))
        return {"request_id": "req-ui-1", "result": {"rows": []}}

    plugin, env, _ = build_ui(
        tmp_path, monkeypatch, handlers={"catalog_query": catalog_query}
    )
    await plugin.open()
    ws = FakeWebSocket(
        [
            FakeWebSocket.frame(
                {"rpc_id": "r2", "op": "catalog.query", "input": envelope}
            )
        ],
        env=env,
    )
    session = UiSession(ws, env, build_ui_hello("ui-gw-test", None))
    try:
        await session.run()
        response = json.loads(ws.sent[1])
        assert response == {
            "rpc_id": "r2",
            "ok": True,
            "result": {"request_id": "req-ui-1", "result": {"rows": []}},
        }
        assert calls == [("catalog_query", envelope)]
    finally:
        await plugin.close()
        await env.cancel_spawned()


@pytest.mark.asyncio
async def test_service_error_maps_to_rpc_error(tmp_path, monkeypatch):
    from serafima_plugin_api import ServiceError

    async def catalog_command(payload, context=None):
        raise ServiceError(
            "unsupported", "command_id не входит в каталог экземпляра", {}
        )

    plugin, env, _ = build_ui(
        tmp_path, monkeypatch, handlers={"catalog_command": catalog_command}
    )
    await plugin.open()
    ws = FakeWebSocket(
        [
            FakeWebSocket.frame(
                {
                    "rpc_id": "r3",
                    "op": "catalog.command",
                    "input": {
                        "command_id": "nope",
                        "instance_id": "formatter",
                        "input": {},
                    },
                }
            )
        ],
        env=env,
    )
    session = UiSession(ws, env, build_ui_hello("ui-gw-test", None))
    try:
        await session.run()
        response = json.loads(ws.sent[1])
        assert response == {
            "rpc_id": "r3",
            "ok": False,
            "error": {
                "code": "unsupported",
                "message": "command_id не входит в каталог экземпляра",
            },
        }
        assert ws.closed is None
    finally:
        await plugin.close()
        await env.cancel_spawned()


@pytest.mark.asyncio
async def test_unknown_op_unsupported(tmp_path, monkeypatch):
    plugin, env, _ = build_ui(tmp_path, monkeypatch)
    await plugin.open()
    ws = FakeWebSocket(
        [FakeWebSocket.frame({"rpc_id": "r4", "op": "catalog.set", "input": {}})],
        env=env,
    )
    session = UiSession(ws, env, build_ui_hello("ui-gw-test", None))
    try:
        await session.run()
        response = json.loads(ws.sent[1])
        assert response["rpc_id"] == "r4"
        assert response["ok"] is False
        assert response["error"]["code"] == "unsupported"
        assert ws.closed is None
    finally:
        await plugin.close()
        await env.cancel_spawned()


@pytest.mark.asyncio
async def test_text_op_rejected_on_ui_only(tmp_path, monkeypatch):
    plugin, env, _ = build_ui(tmp_path, monkeypatch)
    await plugin.open()
    ws = FakeWebSocket(
        [
            FakeWebSocket.frame(
                {"rpc_id": "r5", "op": "text", "input": {"op": "submit"}}
            )
        ],
        env=env,
    )
    session = UiSession(ws, env, build_ui_hello("ui-gw-test", None))
    try:
        await session.run()
        response = json.loads(ws.sent[1])
        assert response["ok"] is False
        assert response["error"]["code"] == "unsupported"
        assert "text group" in response["error"]["message"]
    finally:
        await plugin.close()
        await env.cancel_spawned()


@pytest.mark.asyncio
async def test_text_op_routes_to_dispatch(tmp_path, monkeypatch):
    calls = []

    async def self_dispatch(payload, context=None):
        calls.append(payload)
        return {"conversation_id": "c1", "input_id": "in-1", "turn_id": "t1"}

    plugin, env, assistant = build_ui(
        tmp_path, monkeypatch, text=True, handlers={"self_dispatch": self_dispatch}
    )
    await plugin.open()
    ws = FakeWebSocket(
        [
            FakeWebSocket.frame(
                {
                    "rpc_id": "r6",
                    "op": "text",
                    "input": {
                        "request_id": "req-1",
                        "op": "submit",
                        "conversation_id": "c1",
                        "input_id": "in-1",
                        "text": "привет",
                        "mode": "queued",
                    },
                }
            )
        ],
        env=env,
    )
    session = UiSession(
        ws,
        env,
        text_hello(),
        dispatch_alias="self_dispatch",
        ensure_alias="assistant_ensure",
        conversations=make_ui_text_config().conversations,
    )
    try:
        await session.run()
        response = json.loads(ws.sent[1])
        assert response["rpc_id"] == "r6"
        assert response["ok"] is True

        assert response["result"]["turn_id"] == "turn-1"
    finally:
        await plugin.close()
        await env.cancel_spawned()


@pytest.mark.asyncio
async def test_catalog_get_too_large(tmp_path, monkeypatch):
    async def catalog_read(payload, context=None):
        return {"blob": "x" * (CATALOG_CAP + 16)}

    plugin, env, _ = build_ui(
        tmp_path, monkeypatch, handlers={"catalog_read": catalog_read}
    )
    await plugin.open()
    ws = FakeWebSocket(
        [FakeWebSocket.frame({"rpc_id": "r7", "op": "catalog.get", "input": {}})],
        env=env,
    )
    session = UiSession(ws, env, build_ui_hello("ui-gw-test", None))
    try:
        await session.run()
        response = json.loads(ws.sent[1])
        assert response["ok"] is False
        assert response["error"]["code"] == "catalog_too_large"
    finally:
        await plugin.close()
        await env.cancel_spawned()


@pytest.mark.asyncio
async def test_oversized_other_response_entry_too_large(tmp_path, monkeypatch):
    async def catalog_docs_read(payload, context=None):
        return {"text": "x" * (CATALOG_CAP + 16)}

    plugin, env, _ = build_ui(
        tmp_path, monkeypatch, handlers={"catalog_docs_read": catalog_docs_read}
    )
    await plugin.open()
    ws = FakeWebSocket(
        [FakeWebSocket.frame({"rpc_id": "r8", "op": "catalog.docs_read", "input": {}})],
        env=env,
    )
    session = UiSession(ws, env, build_ui_hello("ui-gw-test", None))
    try:
        await session.run()
        response = json.loads(ws.sent[1])
        assert response["error"]["code"] == "entry_too_large"
    finally:
        await plugin.close()
        await env.cancel_spawned()


@pytest.mark.asyncio
async def test_settings_schema_rpc_and_hello_feature(tmp_path, monkeypatch):
    async def catalog_settings_schema(payload, context=None):
        return {"schema_version": 1, "sources": [{"instance_id": "suggestions"}]}

    plugin, env, _ = build_ui(
        tmp_path,
        monkeypatch,
        handlers={"catalog_settings_schema": catalog_settings_schema},
    )
    await plugin.open()
    ws = FakeWebSocket(
        [FakeWebSocket.frame({"rpc_id": "r-ss", "op": "settings.schema", "input": {}})],
        env=env,
    )
    session = UiSession(ws, env, build_ui_hello("ui-gw-test", None))
    try:
        await session.run()
        hello = json.loads(ws.sent[0])
        assert "settings.schema.v1" in hello["features"]
        response = json.loads(ws.sent[1])
        assert response["ok"] is True
        assert response["result"] == {
            "schema_version": 1,
            "sources": [{"instance_id": "suggestions"}],
        }
    finally:
        await plugin.close()
        await env.cancel_spawned()


@pytest.mark.asyncio
async def test_oversized_request_frame_closes(tmp_path, monkeypatch):
    plugin, env, _ = build_ui(tmp_path, monkeypatch)
    await plugin.open()
    big = json.dumps(
        {"rpc_id": "r9", "op": "catalog.get", "input": {"blob": "x" * 100000}}
    )
    ws = FakeWebSocket([{"type": "websocket.receive", "text": big}], env=env)
    session = UiSession(ws, env, build_ui_hello("ui-gw-test", None))
    try:
        await session.run()
        assert ws.closed is not None and ws.closed[0] == 1009
    finally:
        await plugin.close()
        await env.cancel_spawned()


@pytest.mark.asyncio
async def test_malformed_frame_closes(tmp_path, monkeypatch):
    plugin, env, _ = build_ui(tmp_path, monkeypatch)
    await plugin.open()
    ws = FakeWebSocket([FakeWebSocket.frame({"rpc_id": "r10", "junk": 1})], env=env)
    session = UiSession(ws, env, build_ui_hello("ui-gw-test", None))
    try:
        await session.run()
        assert ws.closed is not None and ws.closed[0] == 1002
    finally:
        await plugin.close()
        await env.cancel_spawned()


@pytest.mark.asyncio
async def test_bad_rpc_id_or_binary_close(tmp_path, monkeypatch):
    plugin, env, _ = build_ui(tmp_path, monkeypatch)
    await plugin.open()
    ws = FakeWebSocket([{"type": "websocket.receive", "bytes": b"\x00\x01"}], env=env)
    session = UiSession(ws, env, build_ui_hello("ui-gw-test", None))
    try:
        await session.run()
        assert ws.closed is not None and ws.closed[0] == 1003
    finally:
        await plugin.close()
        await env.cancel_spawned()


@pytest.mark.asyncio
async def test_duplicate_rpc_id_closes(tmp_path, monkeypatch):
    blocked = asyncio.Event()
    state: dict = {"started": False}
    plugin, env, _ = build_ui(tmp_path, monkeypatch)
    gated_catalog(env, blocked, state)
    await plugin.open()
    frame = FakeWebSocket.frame({"rpc_id": "dup", "op": "catalog.get", "input": {}})
    ws = FakeWebSocket([frame, frame], env=env)
    session = UiSession(ws, env, build_ui_hello("ui-gw-test", None))
    try:
        run_task = asyncio.create_task(session.run())
        while ws.closed is None:
            await asyncio.sleep(0.001)
        assert ws.closed[0] == 1002
        blocked.set()
        await asyncio.wait_for(run_task, 5)
    finally:
        blocked.set()
        await plugin.close()
        await env.cancel_spawned()


@pytest.mark.asyncio
async def test_more_than_eight_concurrent_rejected(tmp_path, monkeypatch):
    blocked = asyncio.Event()
    state: dict = {"started": False}
    plugin, env, _ = build_ui(tmp_path, monkeypatch)
    gated_catalog(env, blocked, state)
    await plugin.open()
    incoming = [
        FakeWebSocket.frame({"rpc_id": f"r{i:02d}", "op": "catalog.get", "input": {}})
        for i in range(MAX_INFLIGHT)
    ]
    incoming.append(
        FakeWebSocket.frame({"rpc_id": "r99", "op": "catalog.get", "input": {}})
    )
    ws = FakeWebSocket(incoming, env=env)
    session = UiSession(ws, env, build_ui_hello("ui-gw-test", None))
    try:
        run_task = asyncio.create_task(session.run())
        async with asyncio.timeout(5):
            while not any(
                json.loads(frame).get("rpc_id") == "r99" for frame in ws.sent
            ):
                await asyncio.sleep(0.001)
        rejected = next(
            item for item in map(json.loads, ws.sent) if item.get("rpc_id") == "r99"
        )
        assert rejected["error"]["code"] == "bad_request"
        assert ws.closed is None
        blocked.set()
        await asyncio.wait_for(run_task, 5)
    finally:
        blocked.set()
        await plugin.close()
        await env.cancel_spawned()
