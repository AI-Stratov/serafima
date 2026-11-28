from __future__ import annotations

import asyncio
import hashlib
import json
from dataclasses import asdict
from typing import cast

from serafima_plugin_api import JsonObject

from ..domain.models import Snapshot
from ..domain.ports import SnapshotError, SnapshotReader


def snapshot_record(snapshot: Snapshot) -> JsonObject:
    record = asdict(snapshot)
    if record.get("source_branch") is None:
        record.pop("source_branch", None)
    for source in record["sources"]:
        source.pop("data")
    record["schema"] = "serafima.gitlab.snapshot/1"
    return cast(
        JsonObject, json.loads(json.dumps(record, ensure_ascii=False, allow_nan=False))
    )


def canonical_snapshot(snapshot: Snapshot) -> bytes:
    return json.dumps(
        snapshot_record(snapshot),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def metadata_sha256(snapshot: Snapshot) -> str:
    return hashlib.sha256(canonical_snapshot(snapshot)).hexdigest()


class SnapshotService:
    def __init__(self, reader: SnapshotReader, deadline_seconds: float) -> None:
        self.reader = reader
        self.deadline_seconds = deadline_seconds

    async def collect(self, mr_url: str) -> JsonObject:
        try:
            async with asyncio.timeout(self.deadline_seconds):
                snapshot = await self.reader.collect(mr_url)
                return {
                    **snapshot_record(snapshot),
                    "metadata_sha256": metadata_sha256(snapshot),
                }
        except TimeoutError as exc:
            raise SnapshotError("gitlab_timeout") from exc
