from __future__ import annotations

import copy
import hashlib
import sqlite3
from contextlib import contextmanager
from pathlib import Path

import pytest
from serafima_plugin_api import ConfigError, ServiceError
from serafima_plugin_api.context import canonical_json

from conftest import sc_payload
from serafima_assistant import directory
from serafima_assistant.inbox import submit_v1
from serafima_assistant.store import ConversationStore, StoreError
from serafima_assistant.triggers import canonical_list_bytes, sha256_hex


def authority():
    scope = {
        "scope_version": 1,
        "server_id": "server-a",
        "issuer_instance_id": "workspace",
        "reader_instance_id": "ui_gateway",
        "assistant_provider_instance_id": "assistant",
        "default_conversation_id": "main",
    }
    return {
        "scope": scope,
        "scope_sha256": hashlib.sha256(canonical_json(scope).encode()).hexdigest(),
        "assistant_generation": "22222222-2222-4222-8222-222222222222",
    }


def protected(path):
    with sqlite3.connect(path) as db:
        return {
            name: db.execute(f"SELECT * FROM {name} ORDER BY rowid").fetchall()
            for name in ("conversations", "turns", "result_events", "failure_events")
        }


def legacy(state: Path, *, running=False):
    store = ConversationStore(state, "assistant")
    store.ensure("main")
    turn = submit_v1(store, sc_payload(conversation_id="main", text="Hello"))["turn_id"]
    assert store.claim("main", turn, None, 2) == "running"
    prepared = [
        {"role": "system", "content": "Fixture"},
        {"role": "user", "content": "Hello"},
    ]
    store.save_materialization(
        "main",
        turn,
        {
            "blocks": [],
            "used_source_turn_ids": [],
            "prepared_messages": prepared,
            "prepared_sha256": sha256_hex(canonical_list_bytes(prepared)),
        },
    )
    if not running:
        store.finish(
            "main",
            turn,
            state="answered",
            output={
                "text": "Ready",
                "appended_messages": [],
                "model_calls": 1,
                "tool_calls": 0,
            },
        )
    store.close()
    return turn


@pytest.mark.parametrize("running", [False, True])
def test_legacy_migration_preserves_all_business_rows_without_recovery(
    tmp_path, running
):
    state = tmp_path / "state"
    turn = legacy(state, running=running)
    path = state / "conversation.sqlite3"
    before = protected(path)
    expected = authority()
    first = directory.prepare_directory_state(state, "assistant", expected, fresh=False)
    assert first["assistant_generation"] == expected["assistant_generation"]
    assert protected(path) == before
    second = directory.prepare_directory_state(
        state, "assistant", expected, fresh=False
    )
    assert second == first
    assert protected(path) == before
    with sqlite3.connect(path) as db:
        assert db.execute("PRAGMA user_version").fetchone() == (5,)
        assert db.execute(
            "SELECT observation_json FROM context_enrichment WHERE turn_id=?", (turn,)
        ).fetchone() == (
            canonical_json(
                {"provider_instance_id": None, "status": "legacy", "error": None}
            ),
        )


def test_missing_existing_state_is_not_created_and_unprepared_state_not_recovered(
    tmp_path,
):
    expected = authority()
    with pytest.raises(ConfigError):
        ConversationStore(
            tmp_path / "missing", "assistant", directory_authority=expected
        )
    assert not (tmp_path / "missing").exists()
    state = tmp_path / "state"
    legacy(state, running=True)
    before = protected(state / "conversation.sqlite3")
    with pytest.raises(StoreError):
        ConversationStore(state, "assistant", directory_authority=expected)
    assert protected(state / "conversation.sqlite3") == before


def test_fresh_preparation_and_readonly_membership_never_ensure_missing(tmp_path):
    expected = authority()
    directory.prepare_directory_state(tmp_path, "assistant", expected, fresh=True)
    store = ConversationStore(tmp_path, "assistant", directory_authority=expected)
    try:
        refs = [
            {"provider_instance_id": "assistant", "conversation_id": name}
            for name in ("main", "absent")
        ]
        result = directory.check_conversations(store, {"conversation_refs": refs})
        assert result["missing_conversation_ids"] == ["absent"]
        assert not store.conversation_exists("absent")
        before = protected(tmp_path / "conversation.sqlite3")
        with pytest.raises(ServiceError, match="Другой источник"):
            directory.check_conversations(
                store,
                {
                    "conversation_refs": [
                        {"provider_instance_id": "foreign", "conversation_id": "main"}
                    ]
                },
            )
        assert protected(tmp_path / "conversation.sqlite3") == before
    finally:
        store.close()


def test_foreign_generation_or_missing_authority_cannot_be_adopted(tmp_path):
    expected = authority()
    directory.prepare_directory_state(tmp_path, "assistant", expected, fresh=True)
    path = tmp_path / "conversation.sqlite3"
    before = path.read_bytes()
    foreign = copy.deepcopy(expected)
    foreign["assistant_generation"] = "33333333-3333-4333-8333-333333333333"
    with pytest.raises(ConfigError):
        ConversationStore(tmp_path, "assistant", directory_authority=foreign)
    assert path.read_bytes() == before
    with sqlite3.connect(path) as db:
        db.execute("DELETE FROM directory_authority")
    with pytest.raises(ConfigError):
        ConversationStore(tmp_path, "assistant", directory_authority=expected)
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT COUNT(*) FROM directory_authority").fetchone() == (0,)


def test_migration_cut_before_commit_rolls_back_schema_and_rows(tmp_path, monkeypatch):
    legacy(tmp_path)
    path = tmp_path / "conversation.sqlite3"
    before = protected(path)
    original = directory._immediate_transaction

    @contextmanager
    def cut(connection):
        with original(connection):
            yield connection
            raise RuntimeError("cut-before-commit")

    monkeypatch.setattr(directory, "_immediate_transaction", cut)
    with pytest.raises(RuntimeError, match="cut-before-commit"):
        directory.prepare_directory_state(
            tmp_path, "assistant", authority(), fresh=False
        )
    assert protected(path) == before
    with sqlite3.connect(path) as db:
        assert db.execute("PRAGMA user_version").fetchone() == (4,)
        assert (
            db.execute(
                "SELECT name FROM sqlite_master WHERE name='directory_authority'"
            ).fetchone()
            is None
        )


def test_wal_file_is_refused_without_creating_shared_memory(tmp_path):
    path = tmp_path / "conversation.sqlite3"
    with sqlite3.connect(path) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("CREATE TABLE foreign_data(value)")
    db.close()
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    with pytest.raises(StoreError):
        directory.prepare_directory_state(
            tmp_path, "assistant", authority(), fresh=False
        )
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir()} == before
