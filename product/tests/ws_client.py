"""Re-export shared WebSocket client helpers for product tests."""

from ops._demo_transport import (  # noqa: F401
    TEXT_PROTOCOL,
    TEXT_WS_PATH,
    UI_PROTOCOL,
    UI_WS_PATH,
    WsClient,
    ws_connect,
)
