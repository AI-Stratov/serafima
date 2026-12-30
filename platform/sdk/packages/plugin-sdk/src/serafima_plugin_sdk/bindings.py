"""Optional plugin binding inspection and caller helpers."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from serafima_plugin_api import CallContext, JsonObject, PluginEnv

type Caller = Callable[[JsonObject, CallContext | None], Awaitable[JsonObject]]


def has_binding(env: PluginEnv | object, alias: str) -> bool:
    checker = getattr(env, "has_binding", None)
    if callable(checker):
        return bool(checker(alias))
    return False


def bind_caller(env: PluginEnv, alias: str) -> Caller:
    async def _call(
        payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        return await env.call(alias, payload, context)

    return _call


def optional_caller(env: PluginEnv, alias: str) -> Caller | None:
    if not has_binding(env, alias):
        return None
    return bind_caller(env, alias)


async def wait_stop_or_wake(
    stop_event: asyncio.Event,
    wake_event: asyncio.Event,
    timeout: float | None = None,
) -> bool:
    if stop_event.is_set():
        return True
    stop_wait = asyncio.create_task(stop_event.wait())
    wake_wait = asyncio.create_task(wake_event.wait())
    try:
        _done, pending = await asyncio.wait(
            (stop_wait, wake_wait),
            timeout=None if timeout is None else max(0.0, timeout),
            return_when=asyncio.FIRST_COMPLETED,
        )
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
    finally:
        for task in (stop_wait, wake_wait):
            if not task.done():
                task.cancel()
        await asyncio.gather(stop_wait, wake_wait, return_exceptions=True)
    return stop_event.is_set()
