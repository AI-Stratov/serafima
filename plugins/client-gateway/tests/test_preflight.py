import asyncio
import importlib.metadata

import pytest

from test_lifecycle import start_plugin


@pytest.mark.asyncio
async def test_plaintext_connection_not_upgraded(tmp_path, monkeypatch):
    plugin, env, assistant, serve_task = await start_plugin(tmp_path, monkeypatch)
    try:
        reader, writer = await asyncio.open_connection("127.0.0.1", plugin._server.port)
        writer.write(b"GET /text/v1/ws HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
        data = await reader.read(1024)
        writer.close()
        assert b"101" not in data
    finally:
        await plugin.close()
        await env.cancel_spawned()


def test_pinned_transport_versions():
    assert importlib.metadata.version("fastapi") == "0.115.12"
    assert importlib.metadata.version("uvicorn") == "0.34.2"
    assert importlib.metadata.version("wsproto") == "1.2.0"
