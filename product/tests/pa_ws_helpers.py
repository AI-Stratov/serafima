"""Shared WebSocket RPC and gateway config helpers for personal_assistant tests."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from typing import Any, cast

from wsproto.events import Message

from composition._types import build_ui_gateway_config
from text_common import BEARER_ENV, CERT_ENV, KEY_ENV


def pa_gateway_config(server_id_env: str) -> dict[str, Any]:
    return cast(
        dict[str, Any],
        build_ui_gateway_config(
            server_id_env=server_id_env,
            bind_host="127.0.0.1",
            port=0,
            bearer_env=BEARER_ENV,
            cert_env=CERT_ENV,
            key_env=KEY_ENV,
        ),
    )


async def recv_until(
    ws: Any,
    predicate: Callable[[dict[str, Any]], bool],
    *,
    timeout: float = 5.0,
) -> dict[str, Any]:
    deadline = asyncio.get_running_loop().time() + timeout
    while True:
        remaining = deadline - asyncio.get_running_loop().time()
        if remaining <= 0:
            raise TimeoutError("timed out waiting for matching WS frame")
        event = await ws.receive(timeout=remaining)
        assert isinstance(event, Message), event
        frame = cast(dict[str, Any], json.loads(event.data))
        if predicate(frame):
            return frame


async def ui_rpc(
    ws: Any, rpc_id: str, op: str, payload: dict[str, Any]
) -> dict[str, Any]:
    await ws.send_text(json.dumps({"rpc_id": rpc_id, "op": op, "input": payload}))
    return await recv_until(ws, lambda frame: frame.get("rpc_id") == rpc_id)
