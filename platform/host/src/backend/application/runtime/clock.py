from __future__ import annotations

import asyncio
import time
from typing import Protocol


class Clock(Protocol):
    def monotonic(self) -> float: ...  # noqa: E704

    async def wait_until(self, deadline: float) -> None: ...  # noqa: E704


class SystemClock:
    def monotonic(self) -> float:
        return time.monotonic()

    async def wait_until(self, deadline: float) -> None:
        delay = deadline - time.monotonic()
        if delay > 0:
            await asyncio.sleep(delay)
