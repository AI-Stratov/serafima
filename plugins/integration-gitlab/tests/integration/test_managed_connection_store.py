from __future__ import annotations

import json
import sqlite3
import stat

import pytest
from serafima_plugin_api import ServiceError
from serafima_plugin_sdk.fs_security import is_posix

from serafima_gitlab.connection import ManagedConnectionStore

CANARY = "CAB-SYNTHETIC-SECRET-71a2"


def replace(
    request_id="replace-1", revision="g1", token=CANARY, base_url="https://gitlab.test"
):
    return {
        "request_id": request_id,
        "expected_resource_revision": revision,
        "base_url": base_url,
        "token": token,
    }


def setting(request_id="setting-1", revision="s1", deadline="60"):
    return {
        "request_id": request_id,
        "expected_resource_revision": revision,
        "review_deadline_seconds": deadline,
    }


def test_replace_cas_and_dedup_persist_without_secret_receipts(tmp_path):
    directory = tmp_path / "connection"
    store = ManagedConnectionStore(directory)
    assert store.status() == {
        "configured": False,
        "instance_url": None,
        "resource_revision": "g1",
    }
    first = store.replace(replace())
    assert first == {
        "request_id": "replace-1",
        "changed": True,
        "configured": True,
        "instance_url": "https://gitlab.test",
        "resource_revision": "g2",
    }
    reopened = ManagedConnectionStore(directory)
    assert reopened.replace(replace()) == first
    assert reopened.connection_request("replace-1") == {
        "status": "done",
        "receipt": first,
    }
    assert CANARY not in json.dumps(first)
    assert CANARY not in repr(reopened.snapshot())
    with pytest.raises(ServiceError) as conflict:
        reopened.replace(replace(token="OtherSyntheticSecret"))
    assert conflict.value.code == "request_id_conflict"
    with pytest.raises(ServiceError) as stale:
        reopened.replace(replace(request_id="stale-1"))
    assert stale.value.code == "stale_revision"
    assert reopened.connection_request("stale-1") == {"status": "not_recorded"}
    assert reopened.status()["resource_revision"] == "g2"
    if is_posix():
        assert stat.S_IMODE(directory.stat().st_mode) == 0o700
        assert stat.S_IMODE((directory / "connection.sqlite3").stat().st_mode) == 0o600


def test_remove_applies_to_next_snapshot_and_scrubs_deleted_secret(tmp_path):
    directory = tmp_path / "connection"
    store = ManagedConnectionStore(directory)
    store.replace(replace())
    frozen = store.snapshot()
    receipt = store.remove(
        {"request_id": "remove-1", "expected_resource_revision": "g2"}
    )
    assert receipt == {
        "request_id": "remove-1",
        "changed": True,
        "configured": False,
        "instance_url": None,
        "resource_revision": "g3",
    }
    assert (
        store.remove({"request_id": "remove-1", "expected_resource_revision": "g2"})
        == receipt
    )
    assert ManagedConnectionStore(directory).snapshot() is None
    assert frozen is not None and frozen.token == CANARY
    assert CANARY.encode() not in (directory / "connection.sqlite3").read_bytes()
    assert [item.name for item in directory.iterdir()] == ["connection.sqlite3"]


def test_settings_revision_history_and_connection_snapshot_are_independent(tmp_path):
    store = ManagedConnectionStore(tmp_path / "connection")
    store.replace(replace())
    frozen = store.snapshot()
    receipt = store.set_review_deadline(setting())
    assert receipt == {
        "request_id": "setting-1",
        "command_id": "set_review_deadline",
        "input": {"review_deadline_seconds": "60"},
        "before_revision": "s1",
        "resource_revision": "s2",
        "changed": True,
        "result": {"review_deadline_seconds": "60"},
    }
    assert store.set_review_deadline(setting()) == receipt
    assert store.settings_request("setting-1") == {"status": "done", "receipt": receipt}
    assert store.status()["resource_revision"] == "g2"
    assert frozen is not None and frozen.review_deadline_seconds == 300
    assert store.snapshot().review_deadline_seconds == 60
    unchanged = store.set_review_deadline(setting("same", "s2"))
    assert unchanged["changed"] is False and unchanged["resource_revision"] == "s2"
    assert store.settings_history(100) == {
        "changes": [
            {
                "request_id": "setting-1",
                "before_review_deadline_seconds": "300",
                "review_deadline_seconds": "60",
                "before_revision": "s1",
                "resource_revision": "s2",
            }
        ]
    }
    with pytest.raises(ServiceError) as stale:
        store.set_review_deadline(setting("stale", "s1", "600"))
    assert stale.value.code == "stale_revision"
    assert store.settings_request("stale") == {"status": "not_recorded"}
    with pytest.raises(ServiceError) as conflict:
        store.set_review_deadline(setting(deadline="600"))
    assert conflict.value.code == "request_id_conflict"


@pytest.mark.parametrize(
    "change",
    [
        {"token": ""},
        {"token": "x" * 16385},
        {"token": "value\n"},
        {"token": 1},
        {"base_url": "http://gitlab.test"},
        {"base_url": "https://user:secret@gitlab.test"},
        {"base_url": "https://gitlab.test/?token=value"},
        {"base_url": "https://gitlab.test/#value"},
        {"base_url": "https://gitlab.test/a/../b"},
        {"base_url": "https://gitlab.test:0"},
        {"request_id": ""},
        {"request_id": "x" * 129},
        {"expected_resource_revision": "g01"},
        {"expected_resource_revision": True},
        {"extra": CANARY},
    ],
)
def test_bad_replace_is_constant_error_and_does_not_change_connection(tmp_path, change):
    store = ManagedConnectionStore(tmp_path / "connection")
    before = store.status()
    with pytest.raises(ServiceError) as rejected:
        store.replace({**replace(), **change})
    assert rejected.value.code == "bad_request"
    assert CANARY not in str(rejected.value) and CANARY not in json.dumps(
        rejected.value.details
    )
    assert store.status() == before
    assert store.connection_request("replace-1") == {"status": "not_recorded"}


@pytest.mark.parametrize("deadline", [60, True, "1", "0", "301", None])
def test_bad_settings_do_not_write_receipts(tmp_path, deadline):
    store = ManagedConnectionStore(tmp_path / "connection")
    with pytest.raises(ServiceError) as rejected:
        store.set_review_deadline(setting(deadline=deadline))
    assert rejected.value.code == "bad_request"
    assert store.settings() == {
        "review_deadline_seconds": "300",
        "resource_revision": "s1",
    }
    assert store.settings_request("setting-1") == {"status": "not_recorded"}


def test_failed_receipt_write_rolls_back_connection_and_revision(tmp_path, monkeypatch):
    store = ManagedConnectionStore(tmp_path / "connection")
    store.replace(replace())

    def fail(*args):
        raise sqlite3.OperationalError("Synthetic storage fault")

    monkeypatch.setattr(store, "_remember", fail)
    with pytest.raises(ServiceError) as failed:
        store.replace(replace("replace-2", "g2", "ReplacementSyntheticSecret"))
    assert failed.value.code == "unavailable"
    assert store.status()["resource_revision"] == "g2"
    assert store.snapshot().token == CANARY
    assert store.connection_request("replace-2") == {"status": "not_recorded"}


def test_locked_store_refuses_second_write_without_partial_state(tmp_path):
    directory = tmp_path / "connection"
    store = ManagedConnectionStore(directory)
    store.status()
    connection = sqlite3.connect(directory / "connection.sqlite3", isolation_level=None)
    try:
        connection.execute("BEGIN IMMEDIATE")
        with pytest.raises(ServiceError) as locked:
            store.replace(replace())
        assert locked.value.code == "unavailable"
    finally:
        connection.close()
    assert store.status() == {
        "configured": False,
        "instance_url": None,
        "resource_revision": "g1",
    }
    assert store.connection_request("replace-1") == {"status": "not_recorded"}


@pytest.mark.parametrize(
    "kind",
    [
        "directory_symlink",
        "database_symlink",
        "world_readable",
        "unsupported_version",
        "corrupt",
    ],
)
def test_unsafe_or_invalid_store_is_not_reset(tmp_path, kind):
    if kind == "world_readable" and not is_posix():
        pytest.skip("POSIX file mode check only")
    directory = tmp_path / "connection"
    directory.mkdir(mode=0o700)
    path = directory / "connection.sqlite3"
    if kind == "directory_symlink":
        directory.rmdir()
        other = tmp_path / "other"
        other.mkdir(mode=0o700)
        directory.symlink_to(other, target_is_directory=True)
    elif kind == "database_symlink":
        other = tmp_path / "other.sqlite3"
        other.write_bytes(b"unchanged")
        path.symlink_to(other)
    elif kind == "world_readable":
        path.write_bytes(b"unchanged")
        path.chmod(0o644)
    elif kind == "unsupported_version":
        path.touch(mode=0o600)
        with sqlite3.connect(path) as connection:
            connection.execute("PRAGMA user_version = 99")
    else:
        path.write_bytes(b"not a sqlite database")
        path.chmod(0o600)
    before = path.read_bytes() if path.is_file() else None
    with pytest.raises(ServiceError) as rejected:
        ManagedConnectionStore(directory).status()
    assert rejected.value.code == "unavailable"
    if before is not None:
        assert path.read_bytes() == before
