"""Cross-platform filesystem security, default directories, and signal helpers."""

from __future__ import annotations

import asyncio
import os
import shutil
import signal
import stat
import sys
from collections.abc import Callable
from pathlib import Path

_SIDECAR_SUFFIXES = ("-wal", "-shm", "-journal")


def is_posix() -> bool:
    return os.name != "nt"


def _reject_symlink(path: Path, message: str) -> None:
    if path.is_symlink():
        raise OSError(message)


def ensure_private_dir(path: Path) -> Path:
    resolved = Path(path)
    if is_posix():
        resolved.mkdir(parents=True, exist_ok=True, mode=0o700)
        _reject_symlink(resolved, f"Каталог не может быть симлинком: {resolved}")
        os.chmod(resolved, 0o700)
        return resolved
    _reject_symlink(resolved, f"Каталог не может быть симлинком: {resolved}")
    resolved.mkdir(parents=True, exist_ok=True)
    if not resolved.is_dir() or resolved.is_symlink():
        raise OSError(f"Небезопасный каталог: {resolved}")
    return resolved


def ensure_private_file(path: Path) -> Path:
    target = Path(path)
    parent = ensure_private_dir(target.parent)
    if not is_posix():
        _reject_symlink(target, f"Файл не может быть симлинком: {target}")
        if not target.exists():
            target.touch()
        if not target.is_file() or target.is_symlink():
            raise OSError(f"Небезопасный файл: {target}")
        return target
    descriptor = os.open(parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        opened = os.open(
            target.name,
            os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW,
            0o600,
            dir_fd=descriptor,
        )
        try:
            meta = os.fstat(opened)
            if not stat.S_ISREG(meta.st_mode) or meta.st_nlink != 1:
                raise OSError("Небезопасный файл (симлинк или жесткая ссылка)")
            os.fchmod(opened, 0o600)
        finally:
            os.close(opened)
    finally:
        os.close(descriptor)
    return target


def write_private_file(path: Path, content: str) -> Path:
    target = ensure_private_file(path)
    if not is_posix():
        _reject_symlink(target, f"Файл не может быть симлинком: {target}")
        target.write_text(content, encoding="utf-8")
        return target
    descriptor = os.open(target.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        opened = os.open(
            target.name,
            os.O_WRONLY | os.O_TRUNC | os.O_NOFOLLOW,
            0o600,
            dir_fd=descriptor,
        )
        try:
            os.fchmod(opened, 0o600)
            os.write(opened, content.encode("utf-8"))
        finally:
            os.close(opened)
    finally:
        os.close(descriptor)
    return target


def prepare_private_sqlite(
    directory: Path,
    filename: str,
    *,
    unavailable_message: str,
) -> None:
    target_dir = Path(directory)
    if not is_posix():
        _reject_symlink(target_dir, unavailable_message)
        target_dir.mkdir(parents=True, exist_ok=True)
        if not target_dir.is_dir() or target_dir.is_symlink():
            raise OSError(unavailable_message)
        db_path = target_dir / filename
        _reject_symlink(db_path, unavailable_message)
        if not db_path.exists():
            db_path.touch()
        if not db_path.is_file() or db_path.is_symlink():
            raise OSError(unavailable_message)
        for suffix in _SIDECAR_SUFFIXES:
            sidecar = target_dir / f"{filename}{suffix}"
            if sidecar.exists() or sidecar.is_symlink():
                if not sidecar.is_file() or sidecar.is_symlink():
                    raise OSError(unavailable_message)
        return

    target_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    descriptor = os.open(target_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        uid = os.getuid()
        dir_meta = os.fstat(descriptor)
        if dir_meta.st_uid != uid or stat.S_IMODE(dir_meta.st_mode) != 0o700:
            raise OSError(unavailable_message)
        opened = os.open(
            filename,
            os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW,
            0o600,
            dir_fd=descriptor,
        )
        try:
            file_meta = os.fstat(opened)
            if (
                not stat.S_ISREG(file_meta.st_mode)
                or file_meta.st_uid != uid
                or stat.S_IMODE(file_meta.st_mode) != 0o600
                or file_meta.st_nlink != 1
            ):
                raise OSError(unavailable_message)
        finally:
            os.close(opened)
        for suffix in _SIDECAR_SUFFIXES:
            try:
                side_meta = os.stat(
                    f"{filename}{suffix}",
                    dir_fd=descriptor,
                    follow_symlinks=False,
                )
            except FileNotFoundError:
                continue
            if (
                not stat.S_ISREG(side_meta.st_mode)
                or side_meta.st_uid != uid
                or stat.S_IMODE(side_meta.st_mode) != 0o600
                or side_meta.st_nlink != 1
            ):
                raise OSError(unavailable_message)
    finally:
        os.close(descriptor)


def safe_copy_sqlite_file(source: Path, target: Path) -> None:
    if not is_posix():
        if not source.exists():
            raise FileNotFoundError(source)
        if source.is_symlink() or not source.is_file():
            raise ValueError("SQLite inspection requires an owned regular file")
        with source.open("rb") as original, target.open("xb") as output:
            shutil.copyfileobj(original, output)
        return

    descriptor = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        information = os.fstat(descriptor)
        if (
            not stat.S_ISREG(information.st_mode)
            or information.st_uid != os.geteuid()
            or information.st_nlink != 1
        ):
            raise ValueError("SQLite inspection requires an owned regular file")
        with os.fdopen(descriptor, "rb", closefd=False) as original:
            with target.open("xb") as output:
                shutil.copyfileobj(original, output)
    finally:
        os.close(descriptor)


def _platform_app_root() -> Path:
    if os.name == "nt":
        local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
        if local_app_data:
            return Path(local_app_data) / "Serafima"
        return Path.home() / "AppData" / "Local" / "Serafima"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Serafima"
    xdg_data = os.environ.get("XDG_DATA_HOME", "").strip()
    if xdg_data:
        return Path(xdg_data) / "serafima"
    return Path.home() / ".local" / "share" / "serafima"


def default_data_dir() -> Path:
    return _platform_app_root() / "host-data"


def default_knowledge_dir() -> Path:
    return _platform_app_root() / "knowledge"


def install_shutdown_handlers(
    loop: asyncio.AbstractEventLoop,
    callback: Callable[[], None],
) -> None:
    signals: list[signal.Signals] = [signal.SIGINT]
    if hasattr(signal, "SIGTERM"):
        signals.append(signal.SIGTERM)
    for sig in signals:
        try:
            loop.add_signal_handler(sig, callback)
        except NotImplementedError:
            if sig == signal.SIGINT:

                def _handle(_signum: int, _frame: object) -> None:
                    loop.call_soon_threadsafe(callback)

                signal.signal(sig, _handle)
