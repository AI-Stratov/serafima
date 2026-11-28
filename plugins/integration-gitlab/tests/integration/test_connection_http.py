from __future__ import annotations

import asyncio
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import pytest

from serafima_gitlab.config import GitLabConfig
from serafima_gitlab.infrastructure.reader import GitLabSnapshotReader


@pytest.mark.asyncio
async def test_current_user_through_real_loopback_http(tmp_path, monkeypatch):
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            calls.append((self.path, self.headers.get("PRIVATE-TOKEN")))
            body = b'{"id":11,"username":"fixture"}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"
    monkeypatch.setenv("LOOPBACK_GITLAB_TOKEN", "synthetic-loopback-token")
    reader = GitLabSnapshotReader(GitLabConfig(base, "LOOPBACK_GITLAB_TOKEN"), tmp_path)
    try:
        result = await reader.check_connection()
        assert result == {
            "status": "connected",
            "instance_url": base,
            "user_id": 11,
            "username": "fixture",
        }
        assert calls == [("/api/v4/user", "synthetic-loopback-token")]
    finally:
        await reader.close()
        await asyncio.to_thread(server.shutdown)
        server.server_close()
        thread.join(timeout=2)
    assert not thread.is_alive()
