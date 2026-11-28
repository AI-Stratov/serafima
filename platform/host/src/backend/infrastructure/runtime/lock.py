from __future__ import annotations

import fcntl
from io import TextIOWrapper
from pathlib import Path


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
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (BlockingIOError, OSError) as exc:
            file.close()
            raise RuntimeError(
                f"каталог данных занят другим процессом: {self._path}"
            ) from exc
        self._file = file

    def release(self) -> None:
        if self._file is None:
            return
        fcntl.flock(self._file, fcntl.LOCK_UN)
        self._file.close()
        self._file = None

    def __enter__(self) -> RuntimeLock:
        self.acquire()
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.release()
