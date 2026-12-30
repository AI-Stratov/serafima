"""Inspect recoverable SQLite state without recovering its source files."""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from .fs_security import safe_copy_sqlite_file


@contextmanager
def sqlite_recovery_copy(path: Path) -> Iterator[sqlite3.Connection]:
    """The caller must hold its writer lease and validate identity on the copy."""
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError("SQLite inspection requires an absolute store path")
    with TemporaryDirectory(prefix="serafima-sqlite-inspect-") as temporary:
        target = Path(temporary) / path.name
        for suffix in ("", "-journal", "-wal", "-shm"):
            source = path.with_name(path.name + suffix)
            dest = target.with_name(target.name + suffix)
            try:
                safe_copy_sqlite_file(source, dest)
            except FileNotFoundError:
                if not suffix:
                    raise
                continue
        connection = sqlite3.connect(
            target.as_uri() + "?mode=rw", uri=True, timeout=0, isolation_level=None
        )
        try:
            connection.row_factory = sqlite3.Row
            yield connection
        finally:
            connection.close()
