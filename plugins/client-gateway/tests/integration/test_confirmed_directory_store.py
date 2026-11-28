from __future__ import annotations

import copy
import hashlib
import os
import sqlite3

import pytest
from serafima_plugin_api import ConfigError, ServiceError
from serafima_plugin_api.context import canonical_json
from serafima_plugin_sdk import directory_snapshot_ack

from serafima_client_gateway import confirmed_store
from serafima_client_gateway.confirmed_store import (
    ConfirmedDirectoryStore,
    prepare_directory_state,
)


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
        "workspace_generation": "11111111-1111-4111-8111-111111111111",
        "assistant_generation": "22222222-2222-4222-8222-222222222222",
    }


def snapshot(revision="ws2", names=("chat-a", "main")):
    value = {
        "format": "confirmed-conversations/1",
        **authority(),
        "directory": {
            "provider_instance_id": "assistant",
            "resource_revision": revision,
            "default_conversation_id": "main",
            "conversations": [
                {
                    "conversation_ref": {
                        "provider_instance_id": "assistant",
                        "conversation_id": name,
                    },
                    "title": name,
                    "archived": name != "main",
                }
                for name in names
            ],
        },
    }
    return wrapper(value)


def wrapper(value):
    raw = canonical_json(value)
    return {
        "snapshot_json": raw,
        "snapshot_sha256": hashlib.sha256(raw.encode()).hexdigest(),
    }


def test_confirmed_snapshot_survives_cold_open_and_idempotent_ack(tmp_path):
    original = snapshot()
    ack = prepare_directory_state(tmp_path, "ui_gateway", authority(), original)
    assert ack == directory_snapshot_ack(original)
    store = ConfirmedDirectoryStore(tmp_path, "ui_gateway", authority())
    store.open()
    try:
        assert store.read() == original
        assert store.confirm(original) == ack
        newer = snapshot("ws3", ("chat-a", "chat-b", "main"))
        next_ack = store.confirm(newer)
        assert next_ack == directory_snapshot_ack(newer)
    finally:
        store.close()
    assert (
        prepare_directory_state(tmp_path, "ui_gateway", authority(), newer) == next_ack
    )


@pytest.mark.parametrize(
    "change,error",
    [
        ("old", "stale_directory"),
        ("same-revision", "directory_revision_conflict"),
        ("removed", "directory_authority_mismatch"),
        ("foreign", "directory_authority_mismatch"),
    ],
)
def test_semantic_refusals_preserve_exact_confirmed_bytes(tmp_path, change, error):
    original = snapshot()
    prepare_directory_state(tmp_path, "ui_gateway", authority(), original)
    store = ConfirmedDirectoryStore(tmp_path, "ui_gateway", authority())
    store.open()
    try:
        candidate = snapshot("ws1") if change == "old" else snapshot("ws3", ("main",))
        if change in ("same-revision", "foreign"):
            import json

            body = json.loads(original["snapshot_json"])
            if change == "foreign":
                body["assistant_generation"] = "33333333-3333-4333-8333-333333333333"
            else:
                body["directory"]["conversations"][0]["title"] = "Changed"
            candidate = wrapper(body)
        before = store.path.read_bytes()
        with pytest.raises(ServiceError) as raised:
            store.confirm(candidate)
        assert raised.value.code == error
        assert store.path.read_bytes() == before
        assert store.read() == original
    finally:
        store.close()


def test_missing_projection_never_creates_a_new_store(tmp_path):
    store = ConfirmedDirectoryStore(tmp_path, "ui_gateway", authority())
    with pytest.raises(ConfigError):
        store.open()
    assert list(tmp_path.iterdir()) == []


def test_foreign_file_and_lock_symlink_are_not_changed(tmp_path):
    original = snapshot()
    prepare_directory_state(tmp_path, "ui_gateway", authority(), original)
    foreign = tmp_path / "foreign"
    foreign.write_text("not-owned")
    os.chmod(foreign, 0o644)
    store = ConfirmedDirectoryStore(tmp_path, "ui_gateway", authority())
    store.path.with_suffix(".lock").symlink_to(foreign)
    before = (foreign.read_bytes(), foreign.stat().st_mode)
    with pytest.raises(ConfigError):
        store.open()
    assert (foreign.read_bytes(), foreign.stat().st_mode) == before


def test_bootstrap_cut_after_link_has_no_false_ack_and_reopens_same_identity(
    tmp_path, monkeypatch
):
    original = snapshot()
    real_fsync = confirmed_store.os.fsync
    calls = 0

    def cut(fd):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError("cut-directory-fsync")
        return real_fsync(fd)

    monkeypatch.setattr(confirmed_store.os, "fsync", cut)
    with pytest.raises(OSError, match="cut-directory-fsync"):
        prepare_directory_state(tmp_path, "ui_gateway", authority(), original)
    monkeypatch.setattr(confirmed_store.os, "fsync", real_fsync)
    assert prepare_directory_state(
        tmp_path, "ui_gateway", authority(), original
    ) == directory_snapshot_ack(original)
    assert not list(tmp_path.glob(".confirmed-directory-*"))


def test_foreign_authority_and_quarantine_are_not_adopted_after_reopen(tmp_path):
    prepare_directory_state(tmp_path, "ui_gateway", authority(), snapshot())
    foreign = copy.deepcopy(authority())
    foreign["workspace_generation"] = "33333333-3333-4333-8333-333333333333"
    path = tmp_path / "confirmed-directory.sqlite3"
    before = path.read_bytes()
    with pytest.raises(ConfigError):
        ConfirmedDirectoryStore(tmp_path, "ui_gateway", foreign).open()
    assert path.read_bytes() == before
    store = ConfirmedDirectoryStore(tmp_path, "ui_gateway", authority())
    store.open()
    store.quarantine("directory_authority_mismatch")
    store.close()
    with pytest.raises(ConfigError):
        prepare_directory_state(tmp_path, "ui_gateway", authority(), snapshot())


def test_closed_wal_foreign_file_cannot_create_sidecars(tmp_path):
    path = tmp_path / "confirmed-directory.sqlite3"
    db = sqlite3.connect(path)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("CREATE TABLE foreign_state(value)")
    db.close()
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    with pytest.raises(ConfigError):
        ConfirmedDirectoryStore(tmp_path, "ui_gateway", authority()).open()
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir()} == before
