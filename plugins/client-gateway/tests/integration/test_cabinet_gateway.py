from __future__ import annotations

import asyncio
import json
from dataclasses import asdict
from pathlib import Path

import pytest
from serafima_gitlab.connection import ManagedConnectionStore

from serafima_client_gateway.plugin import create_ui_text_cabinet
from serafima_client_gateway.ui_wire import UiSession, build_ui_hello

from harness_env import EPHEMERAL_CERT_FILE, TOKEN, build_ui, make_ui_text_config
from test_wire import FakeWebSocket
from ws_client import UI_PROTOCOL, UI_WS_PATH, ws_connect

CANARY = "CAB-WS-SYNTHETIC-SECRET-37"
CERT = EPHEMERAL_CERT_FILE


def replacement():
    return {
        "request_id": "replace-1",
        "expected_resource_revision": "g1",
        "base_url": "https://gitlab.test",
        "token": CANARY,
    }


def frame(payload=None, instance_id="gitlab", op="gitlab.credentials.replace"):
    return {
        "rpc_id": "rpc-1",
        "op": op,
        "input": {
            "instance_id": instance_id,
            "input": replacement() if payload is None else payload,
        },
    }


def cabinet(tmp_path, monkeypatch):
    _, env, _ = build_ui(tmp_path, monkeypatch, text=True, outcomes=True)
    config = asdict(make_ui_text_config())
    config["conversations"] = list(config["conversations"])
    config.update(
        connection_dir_env="SYNTHETIC_CONNECTION_DIR", credential_instance_id="gitlab"
    )
    monkeypatch.setenv("SYNTHETIC_CONNECTION_DIR", str(tmp_path / "connection"))
    instance = create_ui_text_cabinet(config, env)
    env.bind_plugin(instance)
    calls = []
    original = env.call

    async def call(alias, payload, context=None):
        calls.append((alias, payload))
        return await original(alias, payload, context)

    env.call = call
    return instance, env, calls


async def start(instance):
    await instance.open()
    task = asyncio.create_task(instance.run())
    async with asyncio.timeout(5):
        while not instance._server.transport_listening:
            if task.done():
                await task
            await asyncio.sleep(0.005)
    return task


async def stop(instance, env, task):
    await instance.close()
    await env.cancel_spawned()
    await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), 5)


@pytest.mark.asyncio
async def test_credentials_use_authenticated_tls_callback_without_host_calls(
    tmp_path, monkeypatch
):
    instance, env, calls = cabinet(tmp_path, monkeypatch)
    task = await start(instance)
    try:
        client = await ws_connect(
            instance._server.port,
            token=TOKEN,
            subprotocols=(UI_PROTOCOL,),
            target=UI_WS_PATH,
            ca_file=CERT,
        )
        hello = json.loads((await client.receive()).data)
        assert hello["features"] == ["catalog.v1", "text.v2", "gitlab.credentials.v1"]
        await client.send_text(json.dumps(frame()))
        reply = json.loads((await client.receive()).data)
        assert reply == {
            "rpc_id": "rpc-1",
            "ok": True,
            "result": {
                "request_id": "replace-1",
                "changed": True,
                "configured": True,
                "instance_url": "https://gitlab.test",
                "resource_revision": "g2",
            },
        }
        assert CANARY not in json.dumps(reply)
        assert [alias for alias, _ in calls] == ["assistant_ensure", "assistant_ensure"]
        assert CANARY not in json.dumps(calls)
        assert all(
            CANARY.encode() not in p.read_bytes()
            for p in env.state_dir.rglob("*")
            if p.is_file()
        )
        await client.close()
    finally:
        await stop(instance, env, task)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "token,origin", [("wrong-bearer", None), (TOKEN, "https://untrusted.test")]
)
async def test_auth_or_origin_failure_cannot_initialize_credential_store(
    tmp_path, monkeypatch, token, origin
):
    instance, env, calls = cabinet(tmp_path, monkeypatch)
    task = await start(instance)
    try:
        client = await ws_connect(
            instance._server.port,
            token=token,
            origin=origin,
            subprotocols=(UI_PROTOCOL,),
            target=UI_WS_PATH,
            ca_file=CERT,
        )
        assert client.accepted is False
        assert calls == [] and not (tmp_path / "connection").exists()
    finally:
        await stop(instance, env, task)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "payload,instance_id,error",
    [(None, "different", "unavailable"), ({"token": CANARY}, "gitlab", "bad_request")],
)
async def test_wrong_binding_or_malformed_input_does_not_mutate_store(
    tmp_path, monkeypatch, payload, instance_id, error
):
    instance, env, calls = cabinet(tmp_path, monkeypatch)
    await instance.open()
    try:
        ws = FakeWebSocket([FakeWebSocket.frame(frame(payload, instance_id))], env=env)
        session = UiSession(
            ws,
            env,
            build_ui_hello("ui-gw-test", None),
            credential_handler=instance._credential_command,
        )
        await session.run()
        reply = json.loads(ws.sent[1])
        assert reply["ok"] is False and reply["error"]["code"] == error
        assert CANARY not in json.dumps(reply) and calls == []
        assert (
            ManagedConnectionStore(tmp_path / "connection").status()[
                "resource_revision"
            ]
            == "g1"
        )
    finally:
        await instance.close()
        await env.cancel_spawned()


@pytest.mark.asyncio
async def test_legacy_gateway_has_no_traced_credential_fallback(tmp_path, monkeypatch):
    instance, env, _ = build_ui(tmp_path, monkeypatch, text=True, outcomes=True)
    await instance.open()
    calls = []

    async def call(*args):
        calls.append(args)
        raise AssertionError("Credential must not use ordinary service call")

    env.call = call
    try:
        ws = FakeWebSocket([FakeWebSocket.frame(frame())], env=env)
        await UiSession(ws, env, build_ui_hello("ui-gw-test", None)).run()
        reply = json.loads(ws.sent[1])
        assert reply["error"]["code"] == "unsupported" and calls == []
        assert CANARY not in json.dumps(reply)
    finally:
        await instance.close()
        await env.cancel_spawned()


@pytest.mark.asyncio
async def test_lost_reply_keeps_safe_receipt_after_disconnect(tmp_path, monkeypatch):
    instance, env, _ = cabinet(tmp_path, monkeypatch)
    committed, release = asyncio.Event(), asyncio.Event()
    original = instance._credential_command

    async def held(op, payload):
        result = await original(op, payload)
        committed.set()
        await release.wait()
        return result

    instance._credential_command = held
    task = await start(instance)
    client = None
    try:
        client = await ws_connect(
            instance._server.port,
            token=TOKEN,
            subprotocols=(UI_PROTOCOL,),
            target=UI_WS_PATH,
            ca_file=CERT,
        )
        await client.receive()
        await client.send_text(json.dumps(frame()))
        await asyncio.wait_for(committed.wait(), 3)
        await client.close()
        receipt = ManagedConnectionStore(tmp_path / "connection").connection_request(
            "replace-1"
        )
        assert (
            receipt["status"] == "done"
            and receipt["receipt"]["resource_revision"] == "g2"
        )
        assert CANARY not in json.dumps(receipt)
    finally:
        release.set()
        if client is not None:
            await client.close()
        await stop(instance, env, task)
