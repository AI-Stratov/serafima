"""WebSocket session transport and RPC admission lifecycle."""

from __future__ import annotations

import asyncio
import inspect
from typing import TYPE_CHECKING, Any, Coroutine

from starlette.websockets import WebSocket, WebSocketDisconnect

from .receive_budget import RECEIVE_REJECTION, REJECTION_REASONS

if TYPE_CHECKING:
    from serafima_plugin_api import PluginEnv


class SessionSocket:
    def __init__(self, websocket: WebSocket) -> None:
        self._ws = websocket
        self._closed = asyncio.Event()
        self._write_lock = asyncio.Lock()

    @property
    def closed(self) -> bool:
        return self._closed.is_set()

    def disconnect(self) -> None:
        self._closed.set()

    async def receive(self) -> dict:
        if self.closed:
            return {"type": "websocket.disconnect"}
        receiver = asyncio.create_task(self._ws.receive())
        disconnected = asyncio.create_task(self._closed.wait())
        try:
            done, _ = await asyncio.wait(
                (receiver, disconnected), return_when=asyncio.FIRST_COMPLETED
            )
            if disconnected in done and not receiver.done():
                receiver.cancel()
            try:
                message = await receiver
            except WebSocketDisconnect:
                self.disconnect()
                return {"type": "websocket.disconnect"}
            except asyncio.CancelledError:
                current = asyncio.current_task()
                if self.closed and current is not None and not current.cancelling():
                    return {"type": "websocket.disconnect"}
                raise
            if self.closed:
                return {"type": "websocket.disconnect"}
            if message["type"] == "websocket.disconnect":
                self.disconnect()
            return dict(message)
        finally:
            for task in (receiver, disconnected):
                if not task.done():
                    task.cancel()
            await asyncio.gather(receiver, disconnected, return_exceptions=True)

    async def close_receive_rejection(
        self, message: dict, inflight: dict[str, asyncio.Task[None]]
    ) -> bool:
        code = message.get(RECEIVE_REJECTION)
        if code is None:
            return False
        remaining: set[asyncio.Future] = set(inflight.values())
        if remaining:
            disconnected = asyncio.create_task(self.receive())
            try:
                while remaining:
                    done, remaining = await asyncio.wait(
                        {*remaining, disconnected}, return_when=asyncio.FIRST_COMPLETED
                    )
                    if disconnected in done:
                        return True
                    remaining.discard(disconnected)
            finally:
                disconnected.cancel()
                await asyncio.gather(disconnected, return_exceptions=True)
        await self.close(code, REJECTION_REASONS[code])
        return True

    async def send_text(self, data: str) -> None:
        async with self._write_lock:
            if self.closed:
                return
            try:
                await self._ws.send_text(data)
            except WebSocketDisconnect:
                self.disconnect()

    async def close(self, code: int, reason: str) -> None:
        async with self._write_lock:
            if self.closed:
                return
            self.disconnect()
            try:
                await self._ws.close(code=code, reason=reason)
            except WebSocketDisconnect:
                pass

    async def force_close(
        self, code: int = 1001, reason: str = "slow consumer"
    ) -> None:
        self.disconnect()
        try:
            await asyncio.wait_for(
                self._ws.close(code=code, reason=reason), timeout=1.0
            )
        except Exception:
            pass


def spawn_rpc(
    env: PluginEnv, coroutine: Coroutine[Any, Any, None]
) -> asyncio.Task[None]:
    try:
        return env.spawn(coroutine)
    except BaseException:
        if inspect.getcoroutinestate(coroutine) == inspect.CORO_CREATED:
            coroutine.close()
        raise
