from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterable
from typing import TYPE_CHECKING, Any, TypedDict

from application.runtime.clock import Clock

if TYPE_CHECKING:
    from domain.runtime.instance import LoadedInstance


class DeferredClose(TypedDict):
    instance: LoadedInstance
    task: asyncio.Task[Any]


async def _race(*waitables: Awaitable[object]) -> None:

    tasks = [asyncio.ensure_future(item) for item in waitables]
    try:
        _done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
    finally:
        for task in tasks:
            if task.done():
                if not task.cancelled():
                    task.exception()
            else:
                task.cancel()


def _set_on_done(done: asyncio.Event) -> Callable[[asyncio.Task[Any]], None]:
    def callback(_task: asyncio.Task[Any]) -> None:
        done.set()

    return callback


class Supervisor:

    def __init__(
        self,
        *,
        clock: Clock,
        grace_seconds: float,
        cancel_seconds: float,
        close_seconds: float,
    ) -> None:
        self._clock = clock
        self._grace_seconds = grace_seconds
        self._cancel_seconds = cancel_seconds
        self._close_seconds = close_seconds
        self._close_tasks: dict[str, asyncio.Task[Any]] = {}

    async def wait_grace(self, calls_idle: asyncio.Event) -> None:
        if calls_idle.is_set():
            return
        deadline = self._clock.monotonic() + self._grace_seconds
        await _race(calls_idle.wait(), self._clock.wait_until(deadline))

    async def cancel_tasks(
        self, tasks: Iterable[asyncio.Task[Any]]
    ) -> set[asyncio.Task[Any]]:
        remaining = {task for task in tasks if not task.done()}
        for task in remaining:
            task.cancel()
        return await self.wait_tasks(remaining)

    async def wait_tasks(
        self, tasks: Iterable[asyncio.Task[Any]]
    ) -> set[asyncio.Task[Any]]:
        remaining = {task for task in tasks if not task.done()}
        if not remaining:
            return set()
        deadline = self._clock.monotonic() + self._cancel_seconds
        while remaining:
            done = asyncio.Event()
            for task in remaining:
                task.add_done_callback(_set_on_done(done))
            await _race(done.wait(), self._clock.wait_until(deadline))
            remaining = {task for task in remaining if not task.done()}
            if remaining and self._clock.monotonic() >= deadline:
                return remaining
        return set()

    async def close_instances(
        self,
        instances: Iterable[LoadedInstance],
        closed_ids: set[str],
        *,
        retain_errors: bool = False,
    ) -> tuple[list[str], list[DeferredClose]]:

        errors: list[str] = []
        pending = [
            instance
            for instance in reversed(list(instances))
            if instance.instance_id not in closed_ids
        ]
        while pending:
            instance = pending[0]
            task = self._close_tasks.get(instance.instance_id)
            if task is None:
                task = asyncio.create_task(instance.plugin.close())
                self._close_tasks[instance.instance_id] = task
            if not task.done():
                done = asyncio.Event()
                task.add_done_callback(_set_on_done(done))
                deadline = self._clock.monotonic() + self._close_seconds
                await _race(done.wait(), self._clock.wait_until(deadline))
            if not task.done():
                return errors, [{"instance": instance, "task": task}]
            failed = task.cancelled() or task.exception() is not None
            if not retain_errors or not failed:
                del self._close_tasks[instance.instance_id]
                closed_ids.add(instance.instance_id)
            pending.pop(0)
            if task.cancelled():
                errors.append(f"{instance.instance_id}: close отменён")
                continue
            exc = task.exception()
            if exc is not None:
                errors.append(f"{instance.instance_id}: close не удался: {exc}")
        return errors, []
