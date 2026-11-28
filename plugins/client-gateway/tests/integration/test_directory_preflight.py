import copy
import sqlite3
import subprocess
import sys

import pytest

from serafima_plugin_api import ConfigError
from serafima_client_gateway.confirmed_store import (
    prepare_directory_state,
    preflight_directory_state,
)

from test_confirmed_directory_store import authority, snapshot


def preflight(state, expected=None, *, absent=False):
    return preflight_directory_state(
        state, "ui_gateway", expected or authority(), allow_absent=absent
    )


def test_absent_is_only_allowed_in_explicit_initializing_phase_without_creation(
    tmp_path,
):
    state = tmp_path / "missing"
    assert preflight(state, absent=True) == {"exists": False}
    assert not state.exists()
    with pytest.raises(ConfigError):
        preflight(state)
    assert not state.exists()
    state.mkdir()
    (state / "confirmed-directory.lock").touch()
    with pytest.raises(ConfigError):
        preflight(state, absent=True)


def test_current_snapshot_is_readonly_and_foreign_or_future_refuse(tmp_path):
    prepare_directory_state(tmp_path, "ui_gateway", authority(), snapshot())
    assert preflight(tmp_path) == {"exists": True}
    path = tmp_path / "confirmed-directory.sqlite3"
    before = path.read_bytes()
    assert preflight(tmp_path) == {"exists": True}
    assert path.read_bytes() == before
    foreign = copy.deepcopy(authority())
    foreign["workspace_generation"] = "33333333-3333-4333-8333-333333333333"
    with pytest.raises(ConfigError):
        preflight(tmp_path, foreign)
    assert path.read_bytes() == before
    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA user_version=2")
    before = path.read_bytes()
    with pytest.raises(ConfigError):
        preflight(tmp_path)
    assert path.read_bytes() == before


def test_foreign_hot_journal_is_checked_on_copy_without_recovering_original(tmp_path):
    prepare_directory_state(tmp_path, "ui_gateway", authority(), snapshot())
    preflight(tmp_path)
    path = tmp_path / "confirmed-directory.sqlite3"
    code = """
import os,sqlite3,sys
connection=sqlite3.connect(sys.argv[1],isolation_level=None)
connection.execute('PRAGMA cache_size=1')
connection.execute('BEGIN IMMEDIATE')
connection.execute('CREATE TABLE interrupted(value)')
for _ in range(40): connection.execute('INSERT INTO interrupted VALUES(zeroblob(12000))')
os._exit(0)
"""
    subprocess.run([sys.executable, "-c", code, str(path)], check=True)
    journal = path.with_name(path.name + "-journal")
    assert journal.stat().st_size > 512 and any(journal.read_bytes()[:8])
    before = {item: item.read_bytes() for item in (path, journal)}
    foreign = copy.deepcopy(authority())
    foreign["workspace_generation"] = "33333333-3333-4333-8333-333333333333"
    with pytest.raises(ConfigError):
        preflight(tmp_path, foreign)
    assert {item: item.read_bytes() for item in before} == before
    assert preflight(tmp_path) == {"exists": True}
    assert {item: item.read_bytes() for item in before} == before
