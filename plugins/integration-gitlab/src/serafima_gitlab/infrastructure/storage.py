from __future__ import annotations

import hashlib
import re
from pathlib import Path

from ..application.snapshot import canonical_snapshot
from ..domain.models import Snapshot
from ..domain.ports import SnapshotError
from .state_files import state_directory


class SnapshotStore:
    def __init__(self, state_dir: Path, max_bytes: int) -> None:
        self._state_dir = state_dir
        self.max_bytes = max_bytes

    def save(self, snapshot: Snapshot) -> None:
        if re.fullmatch(r"[a-f0-9]{32}", snapshot.snapshot_id) is None:
            raise SnapshotError("snapshot_storage_error")
        metadata = canonical_snapshot(snapshot)
        blobs: dict[str, bytes] = {}
        for source in snapshot.sources:
            if source.data is not None:
                digest = hashlib.sha256(source.data).hexdigest()
                if source.sha256 != digest:
                    raise SnapshotError("snapshot_storage_error")
                blobs[digest] = source.data
        if len(metadata) + sum(map(len, blobs.values())) > self.max_bytes:
            raise SnapshotError("snapshot_too_large")
        try:
            with state_directory(
                self._state_dir, ("snapshots", "blobs"), create=True
            ) as files:
                for digest, data in blobs.items():
                    previous = files.read(digest, self.max_bytes)
                    if previous is not None:
                        if hashlib.sha256(previous).hexdigest() != digest:
                            raise SnapshotError("snapshot_storage_error")
                    else:
                        files.write(digest, data)
            with state_directory(self._state_dir, ("snapshots",), create=True) as files:
                files.write(f"{snapshot.snapshot_id}.json", metadata)
        except (OSError, ValueError) as exc:
            raise SnapshotError("snapshot_storage_error") from exc
