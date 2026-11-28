import asyncio
import json
import socket
import sqlite3
from pathlib import Path

import pytest
from dataclasses import replace
from wsproto.events import CloseConnection

from serafima_client_gateway import plugin as plugin_module
from serafima_client_gateway.dispatch import DispatchService
from serafima_client_gateway.plugin import GatewayPlugin
from serafima_client_gateway.receipts import ReceiptStore
from serafima_plugin_api import ConfigError, ServiceError

from harness_env import (
    BEARER_ENV,
    CERT_ENV,
    EPHEMERAL_CERT_FILE,
    EPHEMERAL_KEY_FILE,
    KEY_ENV,
    TOKEN,
    build,
    make_config,
)
from ws_client import TEXT_PROTOCOL, ws_connect

CERT = EPHEMERAL_CERT_FILE
KEY = EPHEMERAL_KEY_FILE


async def start_plugin(tmp_path, monkeypatch, *, config=None):
    plugin, env, assistant = build(tmp_path, monkeypatch, config=config)
    await plugin.open()
    serve_task = asyncio.create_task(plugin.run(), name="gateway-run")
    while not plugin._server.transport_listening and not serve_task.done():
        await asyncio.sleep(0.005)
    return plugin, env, assistant, serve_task


@pytest.mark.asyncio
async def test_open_run_serves_real_listener(tmp_path, monkeypatch):
    plugin, env, assistant, serve_task = await start_plugin(tmp_path, monkeypatch)
    try:
        port = plugin._server.port
        client = await ws_connect(port, token=TOKEN, ca_file=CERT)
        assert client.accepted
        assert client.subprotocol == TEXT_PROTOCOL
        hello = json.loads((await client.receive()).data)
        assert hello["type"] == "hello"
        assert hello["server_id"] == "gw-test"
        await client.close()
    finally:
        await plugin.close()
        await env.cancel_spawned()


@pytest.mark.asyncio
async def test_wrong_bearer_rejected_before_accept(tmp_path, monkeypatch):
    plugin, env, assistant, serve_task = await start_plugin(tmp_path, monkeypatch)
    try:
        client = await ws_connect(plugin._server.port, token="wrong", ca_file=CERT)
        assert not client.accepted
        assert client.status_code == 403
    finally:
        await plugin.close()
        await env.cancel_spawned()


@pytest.mark.asyncio
async def test_browser_origin_rejected_before_accept(tmp_path, monkeypatch):
    plugin, env, assistant, serve_task = await start_plugin(tmp_path, monkeypatch)
    try:
        client = await ws_connect(
            plugin._server.port,
            token=TOKEN,
            origin="https://serafima.example",
            ca_file=CERT,
        )
        assert not client.accepted
    finally:
        await plugin.close()
        await env.cancel_spawned()


@pytest.mark.asyncio
async def test_missing_subprotocol_rejected(tmp_path, monkeypatch):
    plugin, env, assistant, serve_task = await start_plugin(tmp_path, monkeypatch)
    try:
        client = await ws_connect(
            plugin._server.port, token=TOKEN, subprotocols=(), ca_file=CERT
        )
        assert not client.accepted
    finally:
        await plugin.close()
        await env.cancel_spawned()


@pytest.mark.asyncio
async def test_open_refuses_missing_env(monkeypatch, tmp_path):
    monkeypatch.setenv(CERT_ENV, CERT)
    monkeypatch.setenv(KEY_ENV, KEY)
    plugin, env, assistant = build(tmp_path, monkeypatch)
    monkeypatch.delenv(BEARER_ENV, raising=False)
    with pytest.raises(ConfigError) as exc:
        await plugin.open()
    assert BEARER_ENV in str(exc.value)


@pytest.mark.asyncio
async def test_close_stops_admission_and_listener(tmp_path, monkeypatch):
    plugin, env, assistant, serve_task = await start_plugin(tmp_path, monkeypatch)
    port = plugin._server.port
    await plugin.close()
    assert serve_task.done()
    status = await plugin.provides["text.gateway.status.v0"]({}, None)
    assert status["transport_listening"] is False
    with pytest.raises(ServiceError) as exc:
        await plugin.provides["text.dispatch.v0"](
            {
                "request_id": "r",
                "op": "get",
                "conversation_id": "c1",
                "turn_id": "turn-1",
            },
            None,
        )
    assert exc.value.code == "stopping"
    with pytest.raises((ConnectionError, OSError)):
        await ws_connect(port, token=TOKEN, ca_file=CERT)
    await env.cancel_spawned()


@pytest.mark.asyncio
async def test_close_leaves_no_live_tasks(tmp_path, monkeypatch):
    plugin, env, assistant, serve_task = await start_plugin(tmp_path, monkeypatch)
    client = await ws_connect(plugin._server.port, token=TOKEN, ca_file=CERT)
    assert client.accepted
    await client.close()
    await plugin.close()
    await asyncio.sleep(0.2)
    await env.cancel_spawned()
    remaining = {
        task for task in asyncio.all_tasks() if task is not asyncio.current_task()
    }
    assert not remaining


@pytest.mark.asyncio
async def test_rebind_after_close(tmp_path, monkeypatch):
    plugin, env, assistant, serve_task = await start_plugin(tmp_path, monkeypatch)
    port = plugin._server.port
    await plugin.close()
    config = replace(make_config(), port=port)
    rebuilt = GatewayPlugin(config, env)
    monkeypatch.setenv(config.bearer_env, TOKEN)
    monkeypatch.setenv(config.cert_env, CERT)
    monkeypatch.setenv(config.key_env, KEY)
    await rebuilt.open()
    serve_task2 = asyncio.create_task(rebuilt.run())
    try:
        assert rebuilt._server.port == port
        client = await ws_connect(port, token=TOKEN, ca_file=CERT)
        assert client.accepted
        await client.close()
    finally:
        await rebuilt.close()
        await serve_task2
        await env.cancel_spawned()


@pytest.mark.asyncio
async def test_run_cancel_drains_open_session(tmp_path, monkeypatch):
    plugin, env, assistant, serve_task = await start_plugin(tmp_path, monkeypatch)
    client = await ws_connect(plugin._server.port, token=TOKEN, ca_file=CERT)
    try:
        assert client.accepted
        await client.receive()
        serve_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await serve_task
        event = await client.receive(timeout=5)
        assert isinstance(event, CloseConnection)
    finally:
        await client.close()
        await plugin.close()
        await env.cancel_spawned()
    remaining = {
        task for task in asyncio.all_tasks() if task is not asyncio.current_task()
    }
    assert not remaining


@pytest.mark.asyncio
async def test_close_closes_receipts_when_open_failed(tmp_path, monkeypatch):
    plugin, env, assistant = build(tmp_path, monkeypatch)

    def broken_dispatch(self, *args, **kwargs):
        raise OSError("dispatch недоступен")

    monkeypatch.setattr(DispatchService, "__init__", broken_dispatch)
    with pytest.raises(OSError):
        await plugin.open()
    assert plugin._server is None
    await plugin.close()
    with pytest.raises(ServiceError) as exc:
        await plugin.provides["delivery.lookup.v0"]({"message_id": "m1"}, None)
    assert exc.value.code == "failed"
    await env.cancel_spawned()


@pytest.mark.asyncio
async def test_open_failure_closes_receipts_without_host_close(tmp_path, monkeypatch):
    blocker = socket.socket()
    blocker.bind(("127.0.0.1", 0))
    blocker.listen()
    port = blocker.getsockname()[1]
    try:
        real_store = plugin_module.ReceiptStore
        created: list[tuple[ReceiptStore, sqlite3.Connection]] = []

        def tracking_store(*args, **kwargs):
            store = real_store(*args, **kwargs)

            created.append((store, store._conn))
            return store

        monkeypatch.setattr(plugin_module, "ReceiptStore", tracking_store)
        config = replace(make_config(), port=port)
        plugin, env, assistant = build(tmp_path, monkeypatch, config=config)
        with pytest.raises(OSError):
            await plugin.open()
        assert plugin._receipts is None
        assert plugin._dispatch is None
        assert plugin._server is None
        store, conn = created[0]
        assert store._conn is None
        with pytest.raises(sqlite3.ProgrammingError):
            conn.cursor().execute("SELECT 1")
        await env.cancel_spawned()

        reopened, reopened_env, _ = build(tmp_path, monkeypatch)
        try:
            await reopened.open()
            assert reopened._server.port > 0
        finally:
            await reopened.close()
            await reopened_env.cancel_spawned()
    finally:
        blocker.close()


@pytest.mark.asyncio
async def test_transport_exit_before_stop_is_error(tmp_path, monkeypatch):
    plugin, env, assistant = build(tmp_path, monkeypatch)
    await plugin.open()
    plugin._server._socket.close()
    run_task = asyncio.create_task(plugin.run())
    with pytest.raises((RuntimeError, OSError)):
        await asyncio.wait_for(run_task, 10)
    await plugin.close()
    await env.cancel_spawned()


@pytest.mark.asyncio
async def test_status_service_exact_keys(tmp_path, monkeypatch):
    plugin, env, assistant, serve_task = await start_plugin(tmp_path, monkeypatch)
    try:
        status = await plugin.provides["text.gateway.status.v0"]({}, None)
        assert set(status) == {"server_id", "transport_listening", "host", "port"}
        assert status["server_id"] == "gw-test"
        assert status["transport_listening"] is True
        assert status["host"] == "127.0.0.1"
        assert status["port"] == plugin._server.port
        with pytest.raises(ServiceError) as exc:
            await plugin.provides["text.gateway.status.v0"]({"extra": 1}, None)
        assert exc.value.code == "bad_request"
    finally:
        await plugin.close()
        await env.cancel_spawned()


@pytest.mark.asyncio
async def test_delivery_through_plugin_provides(tmp_path, monkeypatch):
    plugin, env, assistant, serve_task = await start_plugin(tmp_path, monkeypatch)
    try:
        offer = {
            "message_id": "msg-1",
            "target": {"route": "text", "destination": "c1"},
            "text": "привет",
        }
        receipt = await plugin.provides["delivery.offer.v0"](offer, None)
        assert receipt["handoff"] == "accepted"
        again = await plugin.provides["delivery.offer.v0"](offer, None)
        assert again == receipt
        lookup = await plugin.provides["delivery.lookup.v0"](
            {"message_id": "msg-1"}, None
        )
        assert lookup["lookup"] == "found"
        with pytest.raises(ServiceError) as exc:
            await plugin.provides["delivery.offer.v0"](
                {
                    "message_id": "msg-1",
                    "target": {"route": "text", "destination": "c-foreign"},
                    "text": "x",
                },
                None,
            )
        assert exc.value.code == "not_found"
    finally:
        await plugin.close()
        await env.cancel_spawned()


@pytest.mark.asyncio
async def test_composition_snapshot_exact_contracts(tmp_path, monkeypatch):
    plugin, env, assistant, serve_task = await start_plugin(tmp_path, monkeypatch)
    try:
        snapshot = env.composition()
        instance = snapshot.to_json()["instances"][0]
        assert instance["instance_id"] == "gateway-test"
        assert instance["plugin_id"] == "serafima.client-gateway"
        assert instance["factory"] == "serafima_client_gateway.plugin:create_sc"
        assert instance["provides"] == [
            "delivery.lookup.v0",
            "delivery.offer.v0",
            "text.dispatch.v0",
            "text.gateway.status.v0",
        ]
        assert instance["requires"] == {
            "self_dispatch": "text.dispatch.v0",
            "assistant_ensure": "assistant.conversation.ensure.v1",
            "assistant_submit": "assistant.submit.v1",
            "assistant_cancel": "assistant.cancel.v1",
            "assistant_get": "assistant.get.v2",
            "assistant_history": "assistant.history.v2",
        }
    finally:
        await plugin.close()
        await env.cancel_spawned()
