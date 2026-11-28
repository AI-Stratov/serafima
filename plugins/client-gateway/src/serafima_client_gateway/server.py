from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi import FastAPI
from starlette.websockets import WebSocket

from .config import GatewayConfig
from .transport import accept_ws
from .wire import (
    PROTOCOL,
    TextSession,
    text_ws_path,
)

if TYPE_CHECKING:
    from serafima_plugin_api import PluginEnv

TEXT_PROTOCOL = PROTOCOL


def create_app(
    config: GatewayConfig,
    env: "PluginEnv",
    dispatch_alias: str,
    ensure_alias: str,
    bearer: str,
    *,
    protocol: str = TEXT_PROTOCOL,
) -> FastAPI:
    app = FastAPI()

    path = text_ws_path(protocol)

    @app.websocket(path)
    async def text_ws(websocket: WebSocket) -> None:
        if not await accept_ws(websocket, protocol, bearer):
            return
        await TextSession(
            websocket, env, config, dispatch_alias, ensure_alias, protocol
        ).run()

    return app
