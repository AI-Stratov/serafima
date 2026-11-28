from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

from serafima_plugin_api import ServiceError
from serafima_plugin_api.context import JsonObject

from .store import ConversationStore


class Drain(Exception):
    pass


class Scheduler:

    def __init__(
        self,
        store: ConversationStore,
        max_active: int,
        process: Callable[[str, str], Awaitable[JsonObject]],
        wake: asyncio.Event,
    ) -> None:
        self._store = store
        self._max_active = max_active
        self._process = process
        self._wake = wake
        self._reserved: set[str] = set()
        self._tasks: set[asyncio.Task[None]] = set()
        self._cursor: str | None = None
        self.drain_reason: ServiceError | None = None
        self.failure: ServiceError | None = None

    def dispatch(self) -> None:
        busy = self._store.running_conversations() | self._reserved
        if len(busy) >= self._max_active:
            return
        for conversation_id in self._rotation(self._store.conversation_ids()):
            if len(busy) >= self._max_active:
                break
            if conversation_id in busy:
                continue
            turn_id = self._store.next_candidate(conversation_id)
            if turn_id is None:
                continue
            self._reserved.add(conversation_id)
            busy.add(conversation_id)
            self._cursor = conversation_id
            task = asyncio.create_task(self._root(conversation_id, turn_id))
            task.add_done_callback(self._tasks.discard)
            self._tasks.add(task)

    def roots(self) -> list[asyncio.Task[None]]:
        return list(self._tasks)

    def _rotation(self, conversation_ids: list[str]) -> list[str]:
        if self._cursor in conversation_ids:
            start = conversation_ids.index(self._cursor) + 1
            return conversation_ids[start:] + conversation_ids[:start]
        return conversation_ids

    async def _root(self, conversation_id: str, turn_id: str) -> None:
        try:
            await self._process(conversation_id, turn_id)
        except ServiceError as exc:
            if exc.code == "runtime_stopping":
                self.drain_reason = exc
            elif exc.code not in ("assistant_not_next", "assistant_capacity"):
                self.failure = exc
        except Exception as exc:
            self.failure = ServiceError(
                "assistant_process_error", f"{type(exc).__name__}: {exc}", {}
            )
        finally:
            self._reserved.discard(conversation_id)
            self._wake.set()
