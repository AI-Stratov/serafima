"""Exercise isolated SQLite recovery against actual files and crashed writers."""

import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from serafima_plugin_sdk import sqlite_recovery_copy


def create(path, *, wal=False):
    connection = sqlite3.connect(path, isolation_level=None)
    if wal:
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA wal_autocheckpoint=0")
    connection.execute("CREATE TABLE metadata(owner TEXT)")
    connection.execute("INSERT INTO metadata VALUES('owned')")
    return connection


def files(path):
    return {
        suffix: child.read_bytes()
        for suffix in ("", "-journal", "-wal", "-shm")
        if (child := path.with_name(path.name + suffix)).exists()
    }


@pytest.mark.parametrize("owner", ["owned", "foreign"])
def test_hot_journal_recovery_never_changes_source(tmp_path, owner):
    path = tmp_path / "state # ?.sqlite3"
    connection = create(path)
    connection.execute("UPDATE metadata SET owner=?", (owner,))
    connection.close()
    subprocess.run(
        [
            sys.executable,
            "-I",
            "-B",
            "-c",
            "import os,sqlite3,sys; c=sqlite3.connect(sys.argv[1]); c.execute('PRAGMA cache_size=1'); c.execute('BEGIN IMMEDIATE'); c.execute('CREATE TABLE interrupted(value BLOB)'); c.execute('INSERT INTO interrupted VALUES(zeroblob(262144))'); os._exit(0)",
            str(path),
        ],
        check=True,
        timeout=10,
    )
    before = files(path)
    assert "-journal" in before
    with sqlite_recovery_copy(path) as probe:
        probe_path = probe.execute("PRAGMA database_list").fetchone()[2]
        assert probe_path != str(path)
        assert probe.execute("SELECT owner FROM metadata").fetchone()[0] == owner
        assert (
            probe.execute(
                "SELECT name FROM sqlite_master WHERE name='interrupted'"
            ).fetchone()
            is None
        )
    assert files(path) == before


def test_wal_state_is_visible_without_touching_original(tmp_path):
    path = tmp_path / "state.sqlite3"
    original = create(path, wal=True)
    try:
        original.execute("UPDATE metadata SET owner='latest-wal'")
        before = files(path)
        assert "-wal" in before
        with sqlite_recovery_copy(path) as probe:
            assert (
                probe.execute("SELECT owner FROM metadata").fetchone()[0]
                == "latest-wal"
            )
        assert files(path) == before
    finally:
        original.close()


def test_consumer_failure_closes_connection_and_removes_copy(tmp_path):
    path = tmp_path / "state.sqlite3"
    create(path).close()
    before = files(path)
    with pytest.raises(RuntimeError, match="identity refused"):
        with sqlite_recovery_copy(path) as probe:
            probe_directory = Path(
                probe.execute("PRAGMA database_list").fetchone()[2]
            ).parent
            assert probe_directory.is_dir()
            raise RuntimeError("identity refused")
    assert not probe_directory.exists()
    with pytest.raises(sqlite3.ProgrammingError):
        probe.execute("SELECT 1")
    assert files(path) == before


@pytest.mark.parametrize(
    "kind", ["missing", "symlink", "directory", "fifo", "hardlink", "sidecar"]
)
def test_unsafe_or_missing_source_is_refused_without_changes(tmp_path, kind):
    path = tmp_path / "state.sqlite3"
    original = tmp_path / "original.sqlite3"
    create(original).close()
    before = original.read_bytes(), original.stat().st_mode
    if kind == "symlink":
        path.symlink_to(original)
    elif kind == "directory":
        path.mkdir()
    elif kind == "fifo":
        os.mkfifo(path)
    elif kind == "hardlink":
        os.link(original, path)
    elif kind == "sidecar":
        path.write_bytes(original.read_bytes())
        path.with_name(path.name + "-journal").symlink_to(original)
    with pytest.raises((OSError, ValueError)):
        with sqlite_recovery_copy(path):
            pytest.fail("Unsafe source was opened")
    assert (original.read_bytes(), original.stat().st_mode) == before
    assert path.exists() == (kind != "missing")
