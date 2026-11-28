from __future__ import annotations

import asyncio
import json
from typing import TYPE_CHECKING, cast

from serafima_plugin_api import CallContext, ConfigError, ServiceError
from serafima_plugin_api.context import JsonObject, canonical_json, json_copy
from serafima_plugin_sdk import validate_text_request, validate_text_response
from serafima_plugin_sdk.contracts.text_v3 import validate_text_v3_request
from starlette.websockets import WebSocket

from .config import GatewayConfig
from .receive_budget import CLOSE_TOO_BIG, CLOSE_UNSUPPORTED_DATA, REQUEST_CAP
from .session import SessionSocket, spawn_rpc

if TYPE_CHECKING:
    from serafima_plugin_api import PluginEnv

RESPONSE_CAP = 8 * 1024 * 1024
MAX_INFLIGHT = 8

PROTOCOL = "serafima.text.v1"
OUTCOMES_PROTOCOL = "serafima.text.v2"
MODELS_PROTOCOL = "serafima.text.v3"
TEXT_WS_PATH = "/text/v1/ws"


def text_ws_path(protocol: str) -> str:
    try:
        return {
            PROTOCOL: TEXT_WS_PATH,
            OUTCOMES_PROTOCOL: "/text/v2/ws",
            MODELS_PROTOCOL: "/text/v3/ws",
        }[protocol]
    except KeyError as error:
        raise ConfigError("Не поддерживается текстовый протокол") from error


CLOSE_PROTOCOL_ERROR = 1002
CLOSE_INTERNAL = 1011


class TextSession:
    def __init__(
        self,
        websocket: WebSocket,
        env: "PluginEnv",
        config: GatewayConfig,
        dispatch_alias: str,
        ensure_alias: str,
        protocol: str = PROTOCOL,
        *,
        ensure_conversations: bool = True,
    ) -> None:
        self._socket = SessionSocket(websocket)
        self._env = env
        self._config = config
        self._dispatch_alias = dispatch_alias
        self._ensure_alias = ensure_alias
        self._protocol = protocol
        self._ensure_conversations = ensure_conversations
        self._inflight: dict[str, asyncio.Task[None]] = {}

    async def run(self) -> None:
        try:
            await self._hello()
            while not self._socket.closed:
                message = await self._socket.receive()
                if message["type"] == "websocket.disconnect":
                    return
                if await self._socket.close_receive_rejection(message, self._inflight):
                    return
                if await self._accept_frame(message):
                    return
        finally:
            self._socket.disconnect()
            await self._cancel_inflight()

    async def _hello(self) -> None:
        if self._ensure_conversations:
            for conversation in self._config.conversations:
                await self._env.call(
                    self._ensure_alias,
                    {"conversation_id": conversation.conversation_id},
                    None,
                )
        await self._send(
            {
                "type": "hello",
                "protocol": self._protocol,
                "server_id": self._config.server_id,
                "conversations": [
                    {"conversation_id": item.conversation_id, "title": item.title}
                    for item in self._config.conversations
                ],
                "default_conversation_id": self._config.default_conversation_id,
            }
        )

    async def _accept_frame(self, message: dict) -> bool:
        if self._socket.closed:
            return True
        raw = message.get("bytes")
        text = message.get("text")
        if isinstance(text, list):
            text = "".join(cast("list[str]", text))
        if raw is not None or not isinstance(text, str):
            await self._close(CLOSE_UNSUPPORTED_DATA, "binary frame")
            return True
        if len(text.encode("utf-8")) > REQUEST_CAP:
            await self._close(CLOSE_TOO_BIG, "request exceeds 64KiB")
            return True
        try:
            parsed = json.loads(text)
        except ValueError:
            parsed = None
        if not isinstance(parsed, dict):
            await self._close(CLOSE_PROTOCOL_ERROR, "malformed frame")
            return True
        request_id = parsed.get("request_id")
        if not isinstance(request_id, str) or not request_id:
            await self._close(CLOSE_PROTOCOL_ERROR, "malformed frame")
            return True
        if request_id in self._inflight:
            await self._close(
                CLOSE_PROTOCOL_ERROR, f"duplicate request_id {request_id}"
            )
            return True
        if len(self._inflight) >= MAX_INFLIGHT:
            await self._respond_error(
                request_id,
                ServiceError("bad_request", "не больше 8 одновременных запросов", {}),
            )
            return False
        try:
            validator = (
                validate_text_v3_request
                if self._protocol == MODELS_PROTOCOL
                else validate_text_request
            )
            validator(json_copy(parsed), "input")
        except (ConfigError, ValueError) as exc:
            await self._respond_error(
                request_id, ServiceError("bad_request", str(exc), {})
            )
            return False
        task = spawn_rpc(self._env, self._handle(request_id, json_copy(parsed)))
        self._inflight[request_id] = task
        task.add_done_callback(lambda done: self._inflight.pop(request_id, None))
        return False

    async def _handle(self, request_id: str, request: JsonObject) -> None:
        try:
            result = await self._env.call(
                self._dispatch_alias, request, cast("CallContext | None", None)
            )
            response: JsonObject = {
                "request_id": request_id,
                "ok": True,
                "result": result,
            }
        except ServiceError as exc:
            await self._respond_error(request_id, exc)
            return
        except asyncio.CancelledError:
            raise
        except Exception:
            await self._respond_error(
                request_id,
                ServiceError("failed", "внутренняя ошибка gateway", {}),
            )
            return
        await self._respond(response)

    async def _respond(self, response: JsonObject) -> None:
        data = canonical_json(response)
        if len(data.encode("utf-8")) > RESPONSE_CAP:
            await self._respond_error(
                cast(str, response["request_id"]),
                ServiceError(
                    "entry_too_large", "ответ превышает предел 8MiB без усечения", {}
                ),
            )
            return
        await self._send_text(data)

    async def _respond_error(self, request_id: str, exc: ServiceError) -> None:
        response: JsonObject = {
            "request_id": request_id,
            "ok": False,
            "error": {"code": exc.code, "message": exc.message},
        }
        try:
            validate_text_response(response, "response")
        except ConfigError:
            response = {
                "request_id": request_id,
                "ok": False,
                "error": {"code": "failed", "message": "внутренняя ошибка gateway"},
            }
        await self._send_text(canonical_json(response))

    async def _send(self, payload: JsonObject) -> None:
        await self._send_text(canonical_json(payload))

    async def _send_text(self, data: str) -> None:
        await self._socket.send_text(data)

    async def _close(self, code: int, reason: str) -> None:
        await self._socket.close(code, reason)

    async def _cancel_inflight(self) -> None:
        tasks = list(self._inflight.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
