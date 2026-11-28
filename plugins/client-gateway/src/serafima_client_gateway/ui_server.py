from __future__ import annotations

from typing import TYPE_CHECKING, cast

from fastapi import FastAPI
from starlette.websockets import WebSocket

from .config import GatewayConfig
from .transport import accept_ws
from .ui_wire import (
    UI_PROTOCOL,
    UI_WS_PATH,
    CredentialHandler,
    DirectoryHandler,
    PushHub,
    UiSession,
)
from .config import ConversationConfig
from dataclasses import replace
from .wire import PROTOCOL, TextSession, text_ws_path

if TYPE_CHECKING:
    from serafima_plugin_api import PluginEnv

    from serafima_plugin_api.context import JsonObject

    from .credential_v2 import CredentialV2


def create_ui_app(
    env: "PluginEnv",
    hello: JsonObject,
    bearer: str,
    *,
    d_config: GatewayConfig | None = None,
    text_protocol: str = PROTOCOL,
    credential_handler: CredentialHandler | None = None,
    credential_v2: CredentialV2 | None = None,
    directory_handler: DirectoryHandler | None = None,
    ensure_conversations: bool = True,
    push_hub: PushHub | None = None,
) -> FastAPI:
    app = FastAPI()
    has_text = d_config is not None

    @app.websocket(UI_WS_PATH)
    async def ui_ws(websocket: WebSocket) -> None:
        if not await accept_ws(websocket, UI_PROTOCOL, bearer):
            return
        await UiSession(
            websocket,
            env,
            hello,
            dispatch_alias="self_dispatch" if has_text else None,
            ensure_alias="assistant_ensure" if has_text else None,
            conversations=d_config.conversations if d_config else (),
            credential_handler=credential_handler,
            credential_v2=credential_v2,
            directory_handler=directory_handler,
            push_hub=push_hub,
        ).run()

    if d_config is not None:
        text_config = cast(GatewayConfig, d_config)

        path = text_ws_path(text_protocol)

        @app.websocket(path)
        async def text_ws(websocket: WebSocket) -> None:
            if not await accept_ws(websocket, text_protocol, bearer):
                return
            effective_config = text_config
            if directory_handler is not None:
                directory = await directory_handler({})
                issued = cast("JsonObject", directory["hello"])
                effective_config = replace(
                    text_config,
                    conversations=tuple(
                        ConversationConfig(
                            cast(str, item["conversation_id"]), cast(str, item["title"])
                        )
                        for item in cast("list[JsonObject]", issued["conversations"])
                    ),
                    default_conversation_id=cast(
                        str, issued["default_conversation_id"]
                    ),
                )
            await TextSession(
                websocket,
                env,
                effective_config,
                "self_dispatch",
                "assistant_ensure",
                text_protocol,
                ensure_conversations=ensure_conversations,
            ).run()

    return app
