from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import patch

import pytest

from serafima_plugin_sdk.connection_store import resolve_connection_directory
from serafima_plugin_sdk.file_lock import acquire_nonblocking_lock, release_lock
from serafima_plugin_sdk.fs_security import (
    default_data_dir,
    default_knowledge_dir,
    ensure_private_dir,
    ensure_private_file,
    install_shutdown_handlers,
    prepare_private_sqlite,
    safe_copy_sqlite_file,
    write_private_file,
)


def test_file_lock_posix_blocks_second_handle(tmp_path: Path) -> None:
    lock_path = tmp_path / "app.lock"
    with lock_path.open("a+") as first, lock_path.open("a+") as second:
        acquire_nonblocking_lock(first)
        try:
            with pytest.raises((BlockingIOError, OSError)):
                acquire_nonblocking_lock(second)
        finally:
            release_lock(first)
        acquire_nonblocking_lock(second)
        release_lock(second)


def test_fs_security_posix_roundtrip_and_symlink_rejection(tmp_path: Path) -> None:
    priv_dir = ensure_private_dir(tmp_path / "priv")
    assert priv_dir.is_dir()
    db_file = priv_dir / "store.sqlite3"
    prepare_private_sqlite(priv_dir, "store.sqlite3", unavailable_message="bad")
    assert db_file.is_file()

    target = write_private_file(priv_dir / "secret.txt", "hello")
    assert target.read_text(encoding="utf-8") == "hello"

    copied = tmp_path / "copied.sqlite3"
    db_file.write_bytes(b"sqlite-bytes")
    safe_copy_sqlite_file(db_file, copied)
    assert copied.read_bytes() == b"sqlite-bytes"

    link = tmp_path / "link.sqlite3"
    link.symlink_to(db_file)
    with pytest.raises(OSError):
        safe_copy_sqlite_file(link, tmp_path / "link_copy.sqlite3")


def test_fs_security_windows_fallback_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg-data"))
    with patch("serafima_plugin_sdk.fs_security.is_posix", return_value=False):
        d = ensure_private_dir(tmp_path / "win-dir")
        assert d.is_dir()
        prepare_private_sqlite(d, "conn.sqlite3", unavailable_message="bad")
        assert (d / "conn.sqlite3").is_file()
        f = ensure_private_file(d / "sess.txt")
        write_private_file(f, "ok")
        assert f.read_text(encoding="utf-8") == "ok"
        copy_dest = tmp_path / "win-copy.sqlite3"
        safe_copy_sqlite_file(d / "conn.sqlite3", copy_dest)
        assert copy_dest.exists()
        assert str(default_data_dir()).endswith("host-data")
        assert str(default_knowledge_dir()).endswith("knowledge")

        link = tmp_path / "win-link.sqlite3"
        link.symlink_to(d / "conn.sqlite3")
        with pytest.raises(ValueError):
            safe_copy_sqlite_file(link, tmp_path / "win-bad-copy")

    assert resolve_connection_directory("WIN_CONN", {"WIN_CONN": str(d)}) == d


def test_install_shutdown_handlers_handles_not_implemented() -> None:
    class FakeLoop:
        def add_signal_handler(self, sig, cb) -> None:
            raise NotImplementedError

        def call_soon_threadsafe(self, cb) -> None:
            cb()

    called = False

    def stop() -> None:
        nonlocal called
        called = True

    with patch("serafima_plugin_sdk.fs_security.signal.signal") as sig_mock:
        install_shutdown_handlers(FakeLoop(), stop)  # type: ignore[arg-type]
        assert sig_mock.called
    assert not called
    _ = asyncio
