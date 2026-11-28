from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine
from typing import Any, TypeVar, cast

from application.runtime.invoke import RuntimeEngine

T = TypeVar("T")


class CleanupPending(RuntimeError):
    def __init__(
        self,
        runner: asyncio.Runner,
        runtime: RuntimeEngine,
        first_cause: BaseException,
    ) -> None:
        self.exit_code = 1
        self.phase = runtime.cleanup_phase
        super().__init__(self.phase + "_cleanup_pending")
        self.runner = runner
        self.runtime = runtime
        self.first_cause = first_cause

    def drain(self, seconds: float) -> bool:
        if not self.runtime.cleanup_pending:
            return True
        completed = self.runner.run(self.runtime.drain_startup_cleanup(seconds))
        if completed:
            self.runner.close()
        return completed


def run_owned(
    coroutine: Coroutine[Any, Any, T],
    runtime: Callable[[], RuntimeEngine | None],
    cleanup_seconds: float,
) -> T:
    runner = asyncio.Runner()
    error: BaseException | None = None
    result: T | None = None
    try:
        result = runner.run(coroutine)
    except BaseException as exc:
        error = exc
    active = runtime()
    if active is not None and active.cleanup_pending:
        first_cause = active.cleanup_cause
        pending = CleanupPending(runner, active, first_cause)
        try:
            completed = pending.drain(cleanup_seconds)
        except BaseException:
            raise pending from error
        if not completed:
            raise pending from error
    else:
        runner.close()
    if error is not None:
        raise error
    return cast(T, result)
