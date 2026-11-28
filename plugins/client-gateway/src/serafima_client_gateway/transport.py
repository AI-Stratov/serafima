from __future__ import annotations

import asyncio
import hmac
import socket

import uvicorn
from fastapi import FastAPI
from starlette.websockets import WebSocket

from .receive_budget import BoundedReceiveProtocol


def check_bearer(provided: str | None, expected: str) -> bool:
    if provided is None:
        return False
    return hmac.compare_digest(provided.encode(), expected.encode())


async def accept_ws(websocket: WebSocket, protocol: str, bearer: str) -> bool:

    if websocket.headers.get("origin"):
        await websocket.close(code=1008)
        return False
    if protocol not in websocket.scope.get("subprotocols", ()):
        await websocket.close(code=1002)
        return False
    scheme, _, token = websocket.headers.get("authorization", "").partition(" ")
    provided = token if scheme.lower() == "bearer" else None
    if not check_bearer(provided, bearer):
        await websocket.close(code=1008)
        return False
    await websocket.accept(subprotocol=protocol)
    return True


class TransportServer:
    def __init__(
        self, app: FastAPI, bind_host: str, port: int, certfile: str, keyfile: str
    ) -> None:
        self._app = app
        self._bind_host = bind_host
        self._certfile = certfile
        self._keyfile = keyfile
        self._server: uvicorn.Server | None = None
        self._socket: socket.socket | None = None
        self.port = port

    def prepare(self) -> int:

        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((self._bind_host, self.port))
            sock.listen()
            sock.setblocking(False)
        except BaseException:
            sock.close()
            raise
        self._socket = sock
        self.port = sock.getsockname()[1]
        return self.port

    async def serve(self) -> None:
        sock = self._socket
        if sock is None:
            raise RuntimeError("server не подготовлен: вызовите prepare перед serve")
        uv_config = uvicorn.Config(
            self._app,
            log_level="warning",
            ws=BoundedReceiveProtocol,
            ws_per_message_deflate=False,
            lifespan="off",
            access_log=False,
            ssl_certfile=self._certfile,
            ssl_keyfile=self._keyfile,
            timeout_graceful_shutdown=5,
        )
        server = uvicorn.Server(uv_config)
        self._server = server
        try:
            await server._serve(sockets=[sock])
        finally:
            self._server = None
            for listener in server.servers:
                listener.close()
            sock.close()

    @property
    def transport_listening(self) -> bool:
        return self._server is not None and self._server.started

    def request_stop(self) -> None:
        if self._server is not None:
            self._server.should_exit = True

    def close(self) -> None:

        sock, self._socket = self._socket, None
        if sock is not None:
            sock.close()


async def await_shutdown(task: asyncio.Task) -> None:

    try:
        await asyncio.wait_for(asyncio.shield(task), timeout=15)
    except asyncio.TimeoutError:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
