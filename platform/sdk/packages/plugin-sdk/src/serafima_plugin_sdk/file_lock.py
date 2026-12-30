"""Cross-platform non-blocking advisory file locks (fcntl on POSIX, msvcrt on Windows)."""

from __future__ import annotations

import os
from io import IOBase
from typing import IO, Any

if os.name == "nt":
    import msvcrt as _msvcrt
else:
    import fcntl as _fcntl


def _to_fd(target: int | IOBase | IO[Any]) -> int:
    if isinstance(target, int):
        return target
    return target.fileno()


def acquire_nonblocking_lock(target: int | IOBase | IO[Any]) -> None:
    if os.name == "nt":
        fd = _to_fd(target)
        pos = os.lseek(fd, 0, os.SEEK_CUR)
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            _msvcrt.locking(fd, _msvcrt.LK_NBLCK, 1)  # type: ignore[attr-defined]
        finally:
            os.lseek(fd, pos, os.SEEK_SET)
        return
    _fcntl.flock(target, _fcntl.LOCK_EX | _fcntl.LOCK_NB)


def release_lock(target: int | IOBase | IO[Any]) -> None:
    if os.name == "nt":
        fd = _to_fd(target)
        pos = os.lseek(fd, 0, os.SEEK_CUR)
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            _msvcrt.locking(fd, _msvcrt.LK_UNLCK, 1)  # type: ignore[attr-defined]
        finally:
            os.lseek(fd, pos, os.SEEK_SET)
        return
    _fcntl.flock(target, _fcntl.LOCK_UN)
