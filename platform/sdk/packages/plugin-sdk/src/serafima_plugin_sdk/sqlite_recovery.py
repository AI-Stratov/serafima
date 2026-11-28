"""Inspect recoverable SQLite state without recovering its source files."""

import os
import shutil
import sqlite3
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory


@contextmanager
def sqlite_recovery_copy(path: Path) -> Iterator[sqlite3.Connection]:
    """The caller must hold its writer lease and validate identity on the copy."""
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError("SQLite inspection requires an absolute store path")
    with TemporaryDirectory(prefix="serafima-sqlite-inspect-") as temporary:
        target = Path(temporary) / path.name
        for suffix in ("", "-journal", "-wal", "-shm"):
            source = path.with_name(path.name + suffix)
            try:
                descriptor = os.open(
                    source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
                )
            except FileNotFoundError:
                if not suffix:
                    raise
                continue
            try:
                information = os.fstat(descriptor)
                if (
                    not stat.S_ISREG(information.st_mode)
                    or information.st_uid != os.geteuid()
                    or information.st_nlink != 1
                ):
                    raise ValueError("SQLite inspection requires an owned regular file")
                with os.fdopen(descriptor, "rb", closefd=False) as original:
                    with target.with_name(target.name + suffix).open("xb") as output:
                        shutil.copyfileobj(original, output)
            finally:
                os.close(descriptor)
        connection = sqlite3.connect(
            target.as_uri() + "?mode=rw", uri=True, timeout=0, isolation_level=None
        )
        try:
            connection.row_factory = sqlite3.Row
            yield connection
        finally:
            connection.close()
