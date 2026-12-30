from __future__ import annotations

import os
from io import TextIOWrapper
from pathlib import Path

if os.name == "nt":
    import msvcrt as _msvcrt
else:
    import fcntl as _fcntl


class RuntimeLock:
    def __init__(self, data_dir: Path) -> None:
        self._path = Path(data_dir) / "runtime.lock"
        self._file: TextIOWrapper | None = None

    def acquire(self) -> None:
        if self._file is not None:
            raise RuntimeError("runtime.lock уже получен этим процессом")
        self._path.parent.mkdir(parents=True, exist_ok=True)
        file = self._path.open("a+")
        try:
            if os.name == "nt":
                fd = file.fileno()
                os.lseek(fd, 0, os.SEEK_SET)
                _msvcrt.locking(fd, _msvcrt.LK_NBLCK, 1)  # type: ignore[attr-defined]
            else:
                _fcntl.flock(file, _fcntl.LOCK_EX | _fcntl.LOCK_NB)
        except (BlockingIOError, OSError) as exc:
            file.close()
            raise RuntimeError(
                f"каталог данных занят другим процессом: {self._path}"
            ) from exc
        self._file = file

    def release(self) -> None:
        if self._file is None:
            return
        file = self._file
        try:
            if os.name == "nt":
                fd = file.fileno()
                os.lseek(fd, 0, os.SEEK_SET)
                _msvcrt.locking(fd, _msvcrt.LK_UNLCK, 1)  # type: ignore[attr-defined]
            else:
                _fcntl.flock(file, _fcntl.LOCK_UN)
        finally:
            self._file = None
            file.close()

    def __enter__(self) -> RuntimeLock:
        self.acquire()
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.release()
