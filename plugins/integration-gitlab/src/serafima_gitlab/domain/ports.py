from __future__ import annotations

from typing import Protocol

from .models import Snapshot


class ReportStorageError(ValueError):
    pass


class ReportRepository(Protocol):
    def latest(self, project_id: int, mr_iid: int) -> dict | None: ...

    def save(self, report: dict) -> dict: ...


class SnapshotError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class SnapshotReader(Protocol):
    async def collect(self, mr_url: str) -> Snapshot: ...

    async def is_current(self, snapshot: Snapshot) -> bool: ...

    async def close(self) -> None: ...
