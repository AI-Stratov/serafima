"""Bound message assembly in Gateway's pinned Uvicorn wsproto transport."""

from __future__ import annotations

from typing import Any, cast

from uvicorn._types import WebSocketReceiveEvent
from uvicorn.protocols.websockets.wsproto_impl import WSProtocol
from wsproto.connection import ConnectionState
from wsproto.events import BytesMessage, TextMessage

REQUEST_CAP = 64 * 1024
CLOSE_UNSUPPORTED_DATA = 1003
CLOSE_TOO_BIG = 1009
RECEIVE_REJECTION = "serafima.gateway.receive_rejection"
REJECTION_REASONS = {
    CLOSE_TOO_BIG: "request exceeds 64KiB",
    CLOSE_UNSUPPORTED_DATA: "binary frame",
}
_FEED_BYTES = 16 * 1024


class _StopReceive(Exception):
    pass


class BoundedReceiveProtocol(WSProtocol):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        if self.config.ws_per_message_deflate:
            raise ValueError("bounded receive requires uncompressed websocket frames")
        self.assembled_utf8 = 0
        self.receive_rejected = False

    def shutdown(self) -> None:
        if self.handshake_complete and self.conn.state not in {
            ConnectionState.OPEN,
            ConnectionState.REMOTE_CLOSING,
        }:
            self.transport.close()
            return
        super().shutdown()

    def data_received(self, data: bytes) -> None:
        if self.receive_rejected:
            return
        if not self.handshake_complete:
            super().data_received(data)
            return
        try:
            for offset in range(0, len(data), _FEED_BYTES):
                super().data_received(data[offset : offset + _FEED_BYTES])
        except _StopReceive:
            pass

    def handle_text(self, event: TextMessage) -> None:
        amount = len(event.data.encode("utf-8"))
        if self.assembled_utf8 + amount > REQUEST_CAP:
            self._reject(CLOSE_TOO_BIG)
        self.assembled_utf8 += amount
        super().handle_text(event)
        if event.message_finished:
            self.assembled_utf8 = 0

    def handle_bytes(self, event: BytesMessage) -> None:
        self._reject(CLOSE_UNSUPPORTED_DATA)

    def _reject(self, code: int) -> None:
        self.receive_rejected = True
        self.assembled_utf8 = 0
        self.text = ""
        self.queue.put_nowait(
            cast(
                "WebSocketReceiveEvent",
                {"type": "websocket.receive", "bytes": b"", RECEIVE_REJECTION: code},
            )
        )
        raise _StopReceive
