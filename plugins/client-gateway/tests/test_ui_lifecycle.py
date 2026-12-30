import asyncio
import json

import pytest

from serafima_client_gateway.config import read_server_id
from serafima_plugin_api import ConfigError

from harness_env import EPHEMERAL_CERT_FILE, TOKEN, build_ui, make_ui_config
from ws_client import TEXT_PROTOCOL, UI_PROTOCOL, UI_WS_PATH, ws_connect

CERT = EPHEMERAL_CERT_FILE


async def start_plugin(tmp_path, monkeypatch, *, text: bool = False):
    plugin, env, assistant = build_ui(tmp_path, monkeypatch, text=text)
    await plugin.open()
    serve_task = asyncio.create_task(plugin.run(), name="ui-gateway-run")
    while not plugin._server.transport_listening and not serve_task.done():
        await asyncio.sleep(0.005)
    return plugin, env, assistant, serve_task


@pytest.mark.asyncio
async def test_ui_listener_serves_hello(tmp_path, monkeypatch):
    plugin, env, _, serve_task = await start_plugin(tmp_path, monkeypatch)
    try:
        client = await ws_connect(
            plugin._server.port,
            token=TOKEN,
            subprotocols=(UI_PROTOCOL,),
            target=UI_WS_PATH,
            ca_file=CERT,
        )
        assert client.accepted
        assert client.subprotocol == UI_PROTOCOL
        hello = json.loads((await client.receive()).data)
        assert hello == {
            "type": "hello",
            "protocol": "serafima.ui.v1",
            "server_id": "ui-gw-test",
            "features": ["catalog.v1", "settings.schema.v1"],
            "text_hello": None,
        }
        await client.close()
    finally:
        await plugin.close()
        await env.cancel_spawned()


@pytest.mark.asyncio
async def test_ui_wrong_subprotocol_rejected(tmp_path, monkeypatch):
    plugin, env, _, _ = await start_plugin(tmp_path, monkeypatch)
    try:
        client = await ws_connect(
            plugin._server.port,
            token=TOKEN,
            subprotocols=(TEXT_PROTOCOL,),
            target=UI_WS_PATH,
            ca_file=CERT,
        )

        assert not client.accepted
    finally:
        await plugin.close()
        await env.cancel_spawned()


@pytest.mark.asyncio
async def test_ui_bearer_rejected(tmp_path, monkeypatch):
    plugin, env, _, _ = await start_plugin(tmp_path, monkeypatch)
    try:
        client = await ws_connect(
            plugin._server.port,
            token="wrong",
            subprotocols=(UI_PROTOCOL,),
            target=UI_WS_PATH,
            ca_file=CERT,
        )
        assert not client.accepted
        assert client.status_code == 403
    finally:
        await plugin.close()
        await env.cancel_spawned()


@pytest.mark.asyncio
async def test_text_sc_serves_both_routes(tmp_path, monkeypatch):
    plugin, env, _, _ = await start_plugin(tmp_path, monkeypatch, text=True)
    try:
        client = await ws_connect(
            plugin._server.port,
            token=TOKEN,
            subprotocols=(UI_PROTOCOL,),
            target=UI_WS_PATH,
            ca_file=CERT,
        )
        assert client.accepted and client.subprotocol == UI_PROTOCOL
        hello = json.loads((await client.receive()).data)
        assert hello["features"] == ["catalog.v1", "settings.schema.v1", "text.v1"]
        assert hello["text_hello"]["protocol"] == "serafima.text.v1"
        assert hello["text_hello"]["server_id"] == "ui-gw-test"
        await client.close()

        legacy = await ws_connect(plugin._server.port, token=TOKEN, ca_file=CERT)
        assert legacy.accepted and legacy.subprotocol == TEXT_PROTOCOL
        d_hello_msg = json.loads((await legacy.receive()).data)
        assert d_hello_msg["server_id"] == "ui-gw-test"
        assert d_hello_msg["default_conversation_id"] == "c1"
        await legacy.close()
    finally:
        await plugin.close()
        await env.cancel_spawned()


@pytest.mark.asyncio
async def test_server_id_stable_across_restart(tmp_path, monkeypatch):
    plugin, env, _, _ = await start_plugin(tmp_path, monkeypatch)
    first = plugin._server_id
    await plugin.close()
    await env.cancel_spawned()

    plugin2, env2, _, _ = await start_plugin(tmp_path, monkeypatch, text=True)
    try:
        assert first == "ui-gw-test"
        assert plugin2._server_id == first
    finally:
        await plugin2.close()
        await env2.cancel_spawned()


@pytest.mark.asyncio
async def test_missing_server_id_env_rejected(monkeypatch):
    config = make_ui_config()
    monkeypatch.delenv(config.server_id_env, raising=False)
    with pytest.raises(ConfigError):
        read_server_id(config, {})
