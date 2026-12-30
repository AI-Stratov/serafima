from __future__ import annotations

import asyncio
import inspect
import json
from typing import TYPE_CHECKING, Awaitable, Callable, Mapping, cast

from serafima_plugin_api import ConfigError, ServiceError
from serafima_plugin_api.context import JsonObject, canonical_json
from starlette.websockets import WebSocket

from .config import GatewayConfig, is_id
from .credential_v2 import FEATURE_PREFIX, CredentialV2
from .session import SessionSocket, spawn_rpc
from .wire import (
    CLOSE_PROTOCOL_ERROR,
    CLOSE_TOO_BIG,
    CLOSE_UNSUPPORTED_DATA,
    MAX_INFLIGHT,
    PROTOCOL,
    OUTCOMES_PROTOCOL,
    REQUEST_CAP,
)

if TYPE_CHECKING:
    from serafima_plugin_api import PluginEnv

UI_PROTOCOL = "serafima.ui.v1"
UI_WS_PATH = "/ui/v1/ws"
CATALOG_CAP = 8 * 1024 * 1024
ALLOWED_PUSH_TOPICS = frozenset({"suggestions.feed", "text.stream"})
CredentialHandler = Callable[[str, JsonObject], Awaitable[JsonObject]]
DirectoryHandler = Callable[[JsonObject], Awaitable[JsonObject]]


class PushHub:
    def __init__(self) -> None:
        self._topics: dict[str, set["UiSession"]] = {}

    def subscribe(self, session: "UiSession", topics: list[str]) -> list[str]:
        accepted: list[str] = []
        for topic in topics:
            if topic not in ALLOWED_PUSH_TOPICS:
                raise ServiceError(
                    "bad_request", f"Топик событий не поддерживается: {topic}", {}
                )
            if topic not in accepted:
                accepted.append(topic)
        for topic in accepted:
            self._topics.setdefault(topic, set()).add(session)
        return accepted

    def unsubscribe_all(self, session: "UiSession") -> None:
        for listeners in self._topics.values():
            listeners.discard(session)

    async def publish(self, topic: str, payload: JsonObject) -> int:
        if topic not in ALLOWED_PUSH_TOPICS:
            raise ServiceError(
                "bad_request", f"Топик событий не поддерживается: {topic}", {}
            )
        targets = [
            session
            for session in list(self._topics.get(topic, ()))
            if not session.closed
        ]
        stale = [
            session for session in list(self._topics.get(topic, ())) if session.closed
        ]
        for session in stale:
            self.unsubscribe_all(session)
        if not targets:
            return 0

        async def _deliver(session: "UiSession") -> bool:
            await asyncio.wait_for(
                session.send_pushed_event(topic, payload), timeout=2.0
            )
            return not session.closed

        outcomes = await asyncio.gather(
            *(_deliver(session) for session in targets),
            return_exceptions=True,
        )
        delivered = 0
        for session, outcome in zip(targets, outcomes, strict=True):
            if outcome is True and not session.closed:
                delivered += 1
                continue
            if isinstance(outcome, TimeoutError):
                session.force_disconnect()
            self.unsubscribe_all(session)
        return delivered


CATALOG_ALIASES: Mapping[str, str] = {
    "catalog.get": "catalog_read",
    "catalog.query": "catalog_query",
    "catalog.command": "catalog_command",
    "catalog.docs_read": "catalog_docs_read",
    "settings.schema": "catalog_settings_schema",
}


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError("duplicate field")
    return value


def d_hello(config: GatewayConfig, protocol: str = PROTOCOL) -> JsonObject:

    return {
        "type": "hello",
        "protocol": protocol,
        "server_id": config.server_id,
        "conversations": [
            {"conversation_id": item.conversation_id, "title": item.title}
            for item in config.conversations
        ],
        "default_conversation_id": config.default_conversation_id,
    }


def build_ui_hello(
    server_id: str, text_hello: JsonObject | None, *, directory_enabled: bool = False
) -> JsonObject:

    if text_hello is not None and text_hello.get("server_id") != server_id:
        raise ConfigError("text_hello.server_id расходится с server_id UI handshake")
    features = ["catalog.v1", "settings.schema.v1"]
    if text_hello is not None:
        if not isinstance(text_hello.get("protocol"), str):
            raise ConfigError("text_hello.protocol должен быть строкой")
        version = {
            PROTOCOL: "text.v1",
            OUTCOMES_PROTOCOL: "text.v2",
        }.get(text_hello.get("protocol"))
        if version is None:
            raise ConfigError("text_hello.protocol не поддерживается")
        features.append(version)
        if directory_enabled:
            features.append("text.directory.v1")
    elif directory_enabled:
        raise ConfigError("Каталог разговоров требует текстовый канал")
    return {
        "type": "hello",
        "protocol": UI_PROTOCOL,
        "server_id": server_id,
        "features": features,
        "text_hello": text_hello,
    }


class UiSession:

    def __init__(
        self,
        websocket: WebSocket,
        env: "PluginEnv",
        hello: JsonObject,
        *,
        dispatch_alias: str | None = None,
        ensure_alias: str | None = None,
        conversations: tuple = (),
        credential_handler: CredentialHandler | None = None,
        credential_v2: CredentialV2 | None = None,
        directory_handler: DirectoryHandler | None = None,
        push_hub: PushHub | None = None,
    ) -> None:
        self._socket = SessionSocket(websocket)
        self._env = env
        features = [
            name
            for name in cast(list, hello["features"])
            if not isinstance(name, str) or not name.startswith(FEATURE_PREFIX)
        ]
        if credential_v2 is not None:
            features.extend(credential_v2.features)
        self._hello = {**hello, "features": features}
        self._dispatch_alias = dispatch_alias
        self._ensure_alias = ensure_alias
        self._conversations = conversations
        self._credential_handler = credential_handler
        self._credential_v2 = credential_v2
        self._directory_handler = directory_handler
        self._push_hub = push_hub
        self._inflight: dict[str, asyncio.Task[None]] = {}

    @property
    def closed(self) -> bool:
        return self._socket.closed

    def force_disconnect(self) -> None:
        self._socket.disconnect()
        coro = self._socket.force_close()
        try:
            if hasattr(self._env, "spawn"):
                task = spawn_rpc(self._env, coro)
            else:
                task = asyncio.create_task(coro)
        except BaseException:
            if inspect.getcoroutinestate(coro) == inspect.CORO_CREATED:
                coro.close()
            return
        task.add_done_callback(
            lambda done: done.exception() if not done.cancelled() else None
        )

    async def send_pushed_event(self, topic: str, payload: JsonObject) -> None:
        await self._send_text(
            canonical_json({"type": "event", "topic": topic, "payload": payload})
        )

    async def run(self) -> None:
        try:
            await self._send_hello()
            while not self._socket.closed:
                message = await self._socket.receive()
                if message["type"] == "websocket.disconnect":
                    return
                if await self._socket.close_receive_rejection(message, self._inflight):
                    return
                if await self._accept_frame(message):
                    return
        except ServiceError:
            await self._close(
                CLOSE_PROTOCOL_ERROR, "conversation directory unavailable"
            )
        finally:
            if self._push_hub is not None:
                self._push_hub.unsubscribe_all(self)
            self._socket.disconnect()
            await self._cancel_inflight()

    async def _send_hello(self) -> None:
        if self._directory_handler is not None:
            directory = await self._directory_handler({})
            self._hello = {**self._hello, "text_hello": directory["hello"]}
        elif self._ensure_alias is not None:
            for conversation in self._conversations:
                await self._env.call(
                    self._ensure_alias,
                    {"conversation_id": conversation.conversation_id},
                    None,
                )
        await self._send_text(canonical_json(self._hello))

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
            frame = json.loads(text)
        except ValueError:
            frame = None
        if (
            not isinstance(frame, dict)
            or set(frame) != {"rpc_id", "op", "input"}
            or not is_id(frame["rpc_id"])
            or not isinstance(frame["op"], str)
            or not isinstance(frame["input"], dict)
        ):
            await self._close(CLOSE_PROTOCOL_ERROR, "malformed frame")
            return True
        rpc_id = cast("str", frame["rpc_id"])
        if rpc_id in self._inflight:
            await self._close(CLOSE_PROTOCOL_ERROR, f"duplicate rpc_id {rpc_id}")
            return True
        if frame["op"].startswith("credentials."):
            try:
                json.loads(text, object_pairs_hook=_unique_object)
            except ValueError:
                await self._respond_error(
                    rpc_id,
                    ServiceError("bad_request", "Некорректные данные подключения", {}),
                )
                return False
        if len(self._inflight) >= MAX_INFLIGHT:
            await self._respond_error(
                rpc_id,
                ServiceError("bad_request", "не больше 8 одновременных запросов", {}),
            )
            return False
        task = spawn_rpc(
            self._env,
            self._handle(
                rpc_id, cast("str", frame["op"]), cast("JsonObject", frame["input"])
            ),
        )
        self._inflight[rpc_id] = task
        task.add_done_callback(lambda done: self._inflight.pop(rpc_id, None))
        return False

    async def _handle(self, rpc_id: str, op: str, payload: JsonObject) -> None:
        try:
            if op == "text.directory":
                if self._directory_handler is None:
                    raise ServiceError(
                        "unsupported", "Каталог разговоров недоступен", {}
                    )
                result = await self._directory_handler(payload)
            elif op == "text":
                if self._dispatch_alias is None:
                    raise ServiceError(
                        "unsupported", "text group не настроен в этом gateway", {}
                    )
                result = await self._env.call(self._dispatch_alias, payload, None)
            elif op in CATALOG_ALIASES:
                result = await self._env.call(CATALOG_ALIASES[op], payload, None)
                if op == "catalog.get":

                    result = {**result, "server_id": self._hello["server_id"]}
            elif op in {"gitlab.credentials.replace", "gitlab.credentials.remove"}:
                if self._credential_handler is None:
                    raise ServiceError(
                        "unsupported", "Управление подключением недоступно", {}
                    )
                result = await self._credential_handler(op, payload)
            elif op == "events.subscribe":
                if self._push_hub is None:
                    raise ServiceError(
                        "unsupported", "Подписка на события недоступна", {}
                    )
                if not isinstance(payload, dict) or set(payload) != {"topics"}:
                    raise ServiceError("bad_request", "Ожидается список topics", {})
                topics = payload.get("topics")
                if (
                    not isinstance(topics, list)
                    or not 1 <= len(topics) <= 8
                    or any(not isinstance(item, str) for item in topics)
                ):
                    raise ServiceError(
                        "bad_request", "topics должен быть списком строк", {}
                    )
                subscribed = self._push_hub.subscribe(self, cast(list[str], topics))
                result = {"subscribed": subscribed}
            elif op.startswith("credentials."):
                if self._credential_v2 is None:
                    raise ServiceError(
                        "unsupported", "Операция подключения недоступна", {}
                    )
                result = await self._credential_v2.handle(op, payload)
            else:
                raise ServiceError("unsupported", f"op не поддерживается: {op}", {})
            response: JsonObject = {"rpc_id": rpc_id, "ok": True, "result": result}
        except ServiceError as exc:
            await self._respond_error(rpc_id, exc)
            return
        except asyncio.CancelledError:
            raise
        except Exception:
            await self._respond_error(
                rpc_id,
                ServiceError("failed", "внутренняя ошибка gateway", {}),
            )
            return
        await self._respond(rpc_id, op, response)

    async def _respond(self, rpc_id: str, op: str, response: JsonObject) -> None:
        data = canonical_json(response)
        if len(data.encode("utf-8")) > CATALOG_CAP:
            code = "catalog_too_large" if op == "catalog.get" else "entry_too_large"
            await self._respond_error(
                rpc_id, ServiceError(code, "ответ превышает предел 8MiB", {})
            )
            return
        await self._send_text(data)

    async def _respond_error(self, rpc_id: str, exc: ServiceError) -> None:
        await self._send_text(
            canonical_json(
                {
                    "rpc_id": rpc_id,
                    "ok": False,
                    "error": {"code": exc.code, "message": exc.message},
                }
            )
        )

    async def _send_text(self, data: str) -> None:
        await self._socket.send_text(data)

    async def _close(self, code: int, reason: str) -> None:
        await self._socket.close(code, reason)

    async def _cancel_inflight(self) -> None:
        tasks = list(self._inflight.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
