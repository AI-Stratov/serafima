from __future__ import annotations

import os
import stat
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator


def _name(value: str) -> str:
    if not value or value in {".", ".."} or "/" in value or "\x00" in value:
        raise ValueError("invalid_state_name")
    return value


class StateFiles:
    def __init__(self, descriptor: int) -> None:
        self._descriptor = descriptor

    def _open_regular(self, name: str) -> int:
        descriptor = os.open(
            _name(name),
            os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
            dir_fd=self._descriptor,
        )
        try:
            if not stat.S_ISREG(os.fstat(descriptor).st_mode):
                raise ValueError("invalid_state_file")
        except BaseException:
            os.close(descriptor)
            raise
        return descriptor

    def read(self, name: str, max_bytes: int, *, private: bool = False) -> bytes | None:
        try:
            descriptor = self._open_regular(name)
        except FileNotFoundError:
            return None
        with os.fdopen(descriptor, "rb") as stream:
            info = os.fstat(stream.fileno())
            if private and (
                info.st_uid != os.getuid()
                or info.st_nlink != 1
                or stat.S_IMODE(info.st_mode) != 0o600
            ):
                raise ValueError("state_file_ownership")
            if info.st_size > max_bytes:
                raise ValueError("state_file_size_limit")
            data = stream.read(max_bytes + 1)
            if len(data) > max_bytes:
                raise ValueError("state_file_size_limit")
            return data

    def write(self, name: str, data: bytes, *, replace: bool = False) -> None:
        name = _name(name)
        temporary = ".staging-" + uuid.uuid4().hex
        descriptor = os.open(
            temporary,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
            0o600,
            dir_fd=self._descriptor,
        )
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            if replace:
                try:
                    previous = self._open_regular(name)
                except FileNotFoundError:
                    pass
                else:
                    os.close(previous)
                os.replace(
                    temporary,
                    name,
                    src_dir_fd=self._descriptor,
                    dst_dir_fd=self._descriptor,
                )
            else:
                try:
                    os.link(
                        temporary,
                        name,
                        src_dir_fd=self._descriptor,
                        dst_dir_fd=self._descriptor,
                        follow_symlinks=False,
                    )
                except FileExistsError:
                    if self.read(name, len(data)) != data:
                        raise ValueError("state_file_conflict")
            os.fsync(self._descriptor)
        finally:
            try:
                os.unlink(temporary, dir_fd=self._descriptor)
            except FileNotFoundError:
                pass


@contextmanager
def state_directory(
    state_dir: Path, parts: tuple[str, ...], *, create: bool = False
) -> Iterator[StateFiles]:
    if create:
        state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    descriptor = os.open(state_dir, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in parts:
            name = _name(part)
            if create:
                try:
                    os.mkdir(name, mode=0o700, dir_fd=descriptor)
                except FileExistsError:
                    pass
            child = os.open(
                name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=descriptor
            )
            os.close(descriptor)
            descriptor = child
        yield StateFiles(descriptor)
    finally:
        os.close(descriptor)
