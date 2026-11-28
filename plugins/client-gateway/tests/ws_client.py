from __future__ import annotations

import asyncio
import ssl
from dataclasses import dataclass, field

from wsproto import ConnectionType, WSConnection
from wsproto.events import (
    AcceptConnection,
    CloseConnection,
    Event,
    Message,
    RejectConnection,
    Request,
)

TEXT_PROTOCOL = "serafima.text.v1"
TEXT_WS_PATH = "/text/v1/ws"
UI_PROTOCOL = "serafima.ui.v1"
UI_WS_PATH = "/ui/v1/ws"


@dataclass
class WsClient:
    port: int
    accepted: bool = False
    subprotocol: str | None = None
    status_code: int | None = None
    detail: str = ""
    conn: WSConnection | None = field(default=None, repr=False)
    _writer: asyncio.StreamWriter | None = field(default=None, repr=False)
    _reader: asyncio.StreamReader | None = field(default=None, repr=False)
    _pending: list[Event] = field(default_factory=list, repr=False)
    _closed: bool = False

    async def send_text(self, text: str, timeout: float = 5.0) -> None:
        assert self.conn is not None and self._writer is not None
        self._writer.write(self.conn.send(Message(text)))
        await asyncio.wait_for(self._writer.drain(), timeout)

    async def receive(self, timeout: float = 5.0) -> Event:
        assert self.conn is not None and self._reader is not None
        while not self._pending:
            data = await asyncio.wait_for(self._reader.read(65536), timeout)
            if not data:
                raise ConnectionError("server closed connection")
            self.conn.receive_data(data)
            self._pending.extend(self.conn.events())
        return self._pending.pop(0)

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        assert self.conn is not None and self._writer is not None
        self._writer.write(self.conn.send(CloseConnection(code=1000)))
        try:
            await self._writer.drain()
        except (ConnectionError, OSError):
            pass
        self._writer.close()


async def ws_connect(
    port: int,
    *,
    token: str | None = None,
    subprotocols: tuple[str, ...] = (TEXT_PROTOCOL,),
    origin: str | None = None,
    ca_file: str,
    server_hostname: str = "127.0.0.1",
    host: str = "127.0.0.1",
    target: str = TEXT_WS_PATH,
    timeout: float = 5.0,
) -> WsClient:
    ctx = ssl.create_default_context(cafile=ca_file)
    reader, writer = await asyncio.open_connection(
        host, port, ssl=ctx, server_hostname=server_hostname
    )
    conn = WSConnection(ConnectionType.CLIENT)
    headers: list[tuple[str, str]] = []
    if token is not None:
        headers.append(("Authorization", f"Bearer {token}"))
    if origin is not None:
        headers.append(("Origin", origin))
    writer.write(
        conn.send(
            Request(
                host=host,
                target=target,
                subprotocols=list(subprotocols),
                extra_headers=headers,
            )
        )
    )
    client = WsClient(port=port, conn=conn, _writer=writer, _reader=reader)
    try:
        while not client.accepted and client.status_code is None:
            data = await asyncio.wait_for(reader.read(65536), timeout)
            if not data:
                break
            conn.receive_data(data)
            for event in list(conn.events()):
                if isinstance(event, AcceptConnection):
                    client.accepted = True
                    client.subprotocol = event.subprotocol
                elif isinstance(event, RejectConnection):
                    client.status_code = event.status_code
                elif isinstance(event, CloseConnection):
                    client.status_code = 101
                if not isinstance(event, AcceptConnection):
                    client._pending.append(event)
    except (ssl.SSLError, ConnectionError, OSError, asyncio.TimeoutError) as exc:
        client.detail = type(exc).__name__
    if not client.accepted:
        writer.close()
    return client
