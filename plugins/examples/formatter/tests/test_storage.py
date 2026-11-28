import sqlite3

import pytest
from serafima_plugin_api import ServiceError

from serafima_example_formatter.storage import Storage


def _prepared(tmp_path):
    state = tmp_path / "state"
    state.mkdir()
    storage = Storage(state)
    storage.open()
    storage.close()
    return state / "formatter.sqlite3"


def test_unknown_user_version_rejected_before_writes(tmp_path):
    path = _prepared(tmp_path)
    connection = sqlite3.connect(path, timeout=0, isolation_level=None)
    connection.execute("PRAGMA user_version = 2")
    connection.close()
    before = path.read_bytes()
    storage = Storage(path.parent)
    with pytest.raises(ServiceError) as exc:
        storage.open()
    assert exc.value.code == "failed"
    assert "неизвестная версия хранилища: 2" in exc.value.message
    assert path.read_bytes() == before


def test_locked_writer_reports_unavailable_and_keeps_state(tmp_path):
    path = _prepared(tmp_path)
    storage = Storage(path.parent)
    storage.open()
    blocker = sqlite3.connect(path, timeout=0, isolation_level=None)
    try:
        blocker.execute("BEGIN IMMEDIATE")
        with pytest.raises(ServiceError) as exc:
            storage.set_case("r1", "upper", "s1", instance_id="formatter")
        assert exc.value.code == "unavailable"
        assert storage.read_settings() == ("preserve", "s1")
        assert storage.receipt("r1") is None
    finally:
        blocker.execute("ROLLBACK")
        blocker.close()
    receipt = storage.set_case("r1", "upper", "s1", instance_id="formatter")
    assert receipt["resource_revision"] == "s2"
    storage.close()


def _block_receipts_trigger(connection: sqlite3.Connection) -> None:
    connection.execute(
        "CREATE TRIGGER block_receipt BEFORE INSERT ON receipts"
        " BEGIN SELECT RAISE(ABORT, 'injected before commit'); END"
    )


def test_partial_write_rolls_back_before_receipt_and_commit(tmp_path):
    path = _prepared(tmp_path)
    storage = Storage(path.parent)
    storage.open()
    schema = sqlite3.connect(path, timeout=0, isolation_level=None)
    try:
        _block_receipts_trigger(schema)
        with pytest.raises(ServiceError) as exc:
            storage.set_case("r1", "upper", "s1", instance_id="formatter")
        assert exc.value.code == "failed"
        assert "injected before commit" in exc.value.message
        assert storage.read_settings() == ("preserve", "s1")
        assert storage.receipt("r1") is None
        assert storage.history(10) == []
        connection = storage._connection
        assert connection is not None
        assert not connection.in_transaction
        storage.close()
        storage.open()
        assert storage.read_settings() == ("preserve", "s1")
        assert storage.receipt("r1") is None
        assert storage.history(10) == []
        schema.execute("DROP TRIGGER block_receipt")
        receipt = storage.set_case("r1", "upper", "s1", instance_id="formatter")
        assert receipt["changed"] is True
        assert receipt["resource_revision"] == "s2"
        assert [change["request_id"] for change in storage.history(10)] == ["r1"]
    finally:
        schema.close()
        storage.close()


def test_partial_write_persists_without_rollback(tmp_path, monkeypatch):
    path = _prepared(tmp_path)
    monkeypatch.setattr(Storage, "_rollback", staticmethod(lambda connection: None))
    storage = Storage(path.parent)
    storage.open()
    schema = sqlite3.connect(path, timeout=0, isolation_level=None)
    try:
        _block_receipts_trigger(schema)
        with pytest.raises(ServiceError) as exc:
            storage.set_case("r1", "upper", "s1", instance_id="formatter")
        assert exc.value.code == "failed"
        assert storage.read_settings() == ("upper", "s2")
        assert [change["request_id"] for change in storage.history(10)] == ["r1"]
        assert storage.receipt("r1") is None
        connection = storage._connection
        assert connection is not None
        assert connection.in_transaction
    finally:
        schema.close()
        storage.close()


def test_corrupt_file_reports_failed(tmp_path):
    state = tmp_path / "state"
    state.mkdir()
    (state / "formatter.sqlite3").write_bytes("это не база данных".encode("utf-8"))
    storage = Storage(state)
    with pytest.raises(ServiceError) as exc:
        storage.open()
    assert exc.value.code == "failed"
    assert "не читается" in exc.value.message
