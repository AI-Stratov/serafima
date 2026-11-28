from contextlib import contextmanager
import copy
import sqlite3
import subprocess
import sys

import pytest
from serafima_plugin_api import ConfigError

from serafima_assistant import directory, model_preparation, model_store
from serafima_assistant.store import StoreError

from test_directory_state import authority, legacy


def full_authority():
    return {
        **authority(),
        "workspace_generation": "11111111-1111-4111-8111-111111111111",
    }


def prepare(state, expected=None):
    return model_preparation.prepare_model_state(
        state,
        "assistant",
        expected or full_authority(),
        work_provider="change_work",
        workspace_provider="workspace",
    )


def preflight(state, expected=None):
    return model_preparation.preflight_model_state(
        state,
        "assistant",
        expected or full_authority(),
        work_provider="change_work",
        workspace_provider="workspace",
    )


def protected(path, columns=None):
    with sqlite3.connect(path) as connection:
        if columns is None:
            columns = {
                table: [
                    row[1] for row in connection.execute(f"PRAGMA table_info({table})")
                ]
                for table in (
                    "conversations",
                    "turns",
                    "result_events",
                    "failure_events",
                )
            }
        return columns, {
            table: connection.execute(
                f"SELECT {','.join(fields)} FROM {table} ORDER BY rowid"
            ).fetchall()
            for table, fields in columns.items()
        }


def seeded(state):
    legacy(state, running=True)
    assert preflight(state) == {"schema_version": 4}
    directory.prepare_directory_state(state, "assistant", authority(), fresh=False)


def test_stopped_model_preparation_preserves_running_rows_and_legacy_request_hashes(
    tmp_path,
):
    seeded(tmp_path)
    path = tmp_path / "conversation.sqlite3"
    columns, before = protected(path)
    assert preflight(tmp_path) == {"schema_version": 5}
    first = prepare(tmp_path)
    assert protected(path, columns)[1] == before
    assert preflight(tmp_path) == {"schema_version": 7}
    assert prepare(tmp_path) == first
    assert protected(path, columns)[1] == before
    result = model_preparation.inspect_model_state(
        tmp_path,
        "assistant",
        full_authority(),
        {
            "conversation_refs": [
                {"provider_instance_id": "assistant", "conversation_id": "main"},
                {"provider_instance_id": "assistant", "conversation_id": "absent"},
            ]
        },
        work_provider="change_work",
        workspace_provider="workspace",
    )
    assert result["missing_conversation_ids"] == ["absent"]
    assert protected(path, columns)[1] == before


def test_model_cut_after_schema6_reopens_same_binding_without_recovery(
    tmp_path, monkeypatch
):
    seeded(tmp_path)
    path = tmp_path / "conversation.sqlite3"
    columns, before = protected(path)
    original = model_store._immediate_transaction

    @contextmanager
    def cut(connection):
        raise RuntimeError("cut-after-schema6")
        yield connection

    monkeypatch.setattr(model_store, "_immediate_transaction", cut)
    with pytest.raises(RuntimeError, match="cut-after-schema6"):
        prepare(tmp_path)
    assert preflight(tmp_path) == {"schema_version": 6}
    assert protected(path, columns)[1] == before
    monkeypatch.setattr(model_store, "_immediate_transaction", original)
    prepare(tmp_path)
    assert preflight(tmp_path) == {"schema_version": 7}
    assert protected(path, columns)[1] == before


def test_current_foreign_generation_future_schema_and_legacy_preparer_refuse(tmp_path):
    seeded(tmp_path)
    prepare(tmp_path)
    path = tmp_path / "conversation.sqlite3"
    before = path.read_bytes()
    foreign = copy.deepcopy(full_authority())
    foreign["workspace_generation"] = "33333333-3333-4333-8333-333333333333"
    with pytest.raises(ConfigError):
        prepare(tmp_path, foreign)
    assert path.read_bytes() == before
    with pytest.raises(StoreError):
        directory.prepare_directory_state(
            tmp_path, "assistant", authority(), fresh=False
        )
    assert path.read_bytes() == before
    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA user_version=8")
    before = path.read_bytes()
    with pytest.raises(StoreError):
        preflight(tmp_path)
    assert path.read_bytes() == before


def test_foreign_hot_journal_is_not_recovered_in_source_by_preflight(tmp_path):
    seeded(tmp_path)
    prepare(tmp_path)
    path = tmp_path / "conversation.sqlite3"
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
    foreign = copy.deepcopy(full_authority())
    foreign["workspace_generation"] = "33333333-3333-4333-8333-333333333333"
    with pytest.raises(ConfigError):
        preflight(tmp_path, foreign)
    assert {item: item.read_bytes() for item in before} == before
    assert preflight(tmp_path) == {"schema_version": 7}
    assert {item: item.read_bytes() for item in before} == before
