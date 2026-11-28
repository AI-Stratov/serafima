import sqlite3

import pytest
from serafima_plugin_api import ServiceError

from serafima_client_gateway.receipts import ReceiptStore, StoreUnavailable

from harness_env import receipt_for

DESTINATIONS = frozenset({"c1", "c2"})


def offer_payload(message_id: str = "msg-1", text: str = "текст") -> dict:
    return {
        "message_id": message_id,
        "target": {"route": "text", "destination": "c1"},
        "text": text,
    }


def store(tmp_path) -> ReceiptStore:
    return ReceiptStore(tmp_path / "state", "gateway-test", DESTINATIONS)


def test_open_creates_schema_v1(tmp_path):
    receipt_store = store(tmp_path)
    try:
        conn = sqlite3.connect(tmp_path / "state" / "delivery-receipts.sqlite3")
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 1
        columns = [row[1] for row in conn.execute("PRAGMA table_info(receipts)")]
        assert columns == ["message_id", "intent_json", "intent_sha256", "receipt_json"]
        conn.close()
    finally:
        receipt_store.close()


def test_offer_returns_accepted_receipt(tmp_path):
    receipt_store = store(tmp_path)
    try:
        receipt = receipt_store.offer(offer_payload())
        assert receipt == receipt_for(offer_payload(), "gateway-test")
        assert receipt["handoff"] == "accepted"
        assert receipt["channel"] == "not_observed"
        assert receipt["receipt_ref"] == "text:gateway-test:msg-1"
    finally:
        receipt_store.close()


def test_offer_same_input_same_receipt(tmp_path):
    receipt_store = store(tmp_path)
    try:
        first = receipt_store.offer(offer_payload())
        second = receipt_store.offer(offer_payload())
        assert first == second
        conn = sqlite3.connect(tmp_path / "state" / "delivery-receipts.sqlite3")
        assert conn.execute("SELECT COUNT(*) FROM receipts").fetchone()[0] == 1
        conn.close()
    finally:
        receipt_store.close()


def test_offer_conflicting_intent_rejected(tmp_path):
    receipt_store = store(tmp_path)
    try:
        receipt_store.offer(offer_payload())
        with pytest.raises(ServiceError) as exc:
            receipt_store.offer(offer_payload(text="другой текст"))
        assert exc.value.code == "message_id_conflict"
    finally:
        receipt_store.close()


def test_offer_foreign_destination_not_found(tmp_path):
    receipt_store = store(tmp_path)
    try:
        payload = offer_payload()
        payload["target"]["destination"] = "c-foreign"
        with pytest.raises(ServiceError) as exc:
            receipt_store.offer(payload)
        assert exc.value.code == "not_found"
        assert exc.value.details == {}
    finally:
        receipt_store.close()


def test_offer_bad_input_bad_request(tmp_path):
    receipt_store = store(tmp_path)
    try:
        with pytest.raises(ServiceError) as exc:
            receipt_store.offer({"message_id": "m"})
        assert exc.value.code == "bad_request"
    finally:
        receipt_store.close()


def test_restart_preserves_receipt(tmp_path):
    receipt_store = store(tmp_path)
    receipt = receipt_store.offer(offer_payload())
    receipt_store.close()
    reopened = store(tmp_path)
    try:
        result = reopened.lookup({"message_id": "msg-1"})
        assert result["lookup"] == "found"
        assert result["receipt"] == receipt
    finally:
        reopened.close()


def test_lookup_unknown_not_found(tmp_path):
    receipt_store = store(tmp_path)
    try:
        result = receipt_store.lookup({"message_id": "nope"})
        assert result == {
            "message_id": "nope",
            "receipt": None,
            "lookup": "not_found",
        }
    finally:
        receipt_store.close()


def test_lookup_bad_input(tmp_path):
    receipt_store = store(tmp_path)
    try:
        with pytest.raises(ServiceError) as exc:
            receipt_store.lookup({"message_id": ""})
        assert exc.value.code == "bad_request"
    finally:
        receipt_store.close()


def test_open_refuses_tampered_hash(tmp_path):
    receipt_store = store(tmp_path)
    receipt_store.offer(offer_payload())
    receipt_store.close()
    path = tmp_path / "state" / "delivery-receipts.sqlite3"
    conn = sqlite3.connect(path)
    conn.execute(
        "UPDATE receipts SET intent_sha256 = ? WHERE message_id = 'msg-1'", ("0" * 64,)
    )
    conn.commit()
    conn.close()
    with pytest.raises(StoreUnavailable):
        store(tmp_path)


def test_open_refuses_tampered_receipt(tmp_path):
    receipt_store = store(tmp_path)
    receipt_store.offer(offer_payload())
    receipt_store.close()
    path = tmp_path / "state" / "delivery-receipts.sqlite3"
    conn = sqlite3.connect(path)
    conn.execute(
        "UPDATE receipts SET receipt_json = ? WHERE message_id = 'msg-1'",
        ('{"message_id": "msg-1"}',),
    )
    conn.commit()
    conn.close()
    with pytest.raises(StoreUnavailable):
        store(tmp_path)


def test_open_refuses_non_object_receipt_json(tmp_path):
    receipt_store = store(tmp_path)
    receipt_store.offer(offer_payload())
    receipt_store.close()
    path = tmp_path / "state" / "delivery-receipts.sqlite3"
    conn = sqlite3.connect(path)
    conn.execute(
        "UPDATE receipts SET receipt_json = ? WHERE message_id = 'msg-1'", ("[]",)
    )
    conn.commit()
    conn.close()
    before = path.read_bytes()
    with pytest.raises(StoreUnavailable) as exc:
        store(tmp_path)
    assert "receipt_json должен быть объектом" in str(exc.value)
    assert path.read_bytes() == before


def test_open_refuses_foreign_destination_row(tmp_path):
    receipt_store = store(tmp_path)
    receipt_store.offer(offer_payload())
    receipt_store.close()
    with pytest.raises(StoreUnavailable):
        ReceiptStore(tmp_path / "state", "gateway-test", frozenset({"c9"}))


def test_open_refuses_unknown_user_version(tmp_path):
    store(tmp_path).close()
    path = tmp_path / "state" / "delivery-receipts.sqlite3"
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA user_version=2")
    conn.commit()
    conn.close()
    with pytest.raises(StoreUnavailable):
        store(tmp_path)


@pytest.mark.parametrize("fault", ["version", "row"])
def test_invalid_open_closes_connection_without_changing_state(
    tmp_path, monkeypatch, fault
):
    receipt_store = store(tmp_path)
    receipt_store.offer(offer_payload())
    receipt_store.close()
    path = tmp_path / "state" / "delivery-receipts.sqlite3"
    conn = sqlite3.connect(path)
    if fault == "version":
        conn.execute("PRAGMA user_version=99")
    else:
        conn.execute("UPDATE receipts SET intent_sha256 = ?", ("0" * 64,))
    conn.commit()
    conn.close()
    before = path.read_bytes()
    opened = []
    real_connect = sqlite3.connect

    def connect(*args, **kwargs):
        connection = real_connect(*args, **kwargs)
        opened.append(connection)
        return connection

    monkeypatch.setattr("serafima_client_gateway.receipts.sqlite3.connect", connect)
    try:
        with pytest.raises(StoreUnavailable):
            store(tmp_path)
        assert len(opened) == 1
        with pytest.raises(sqlite3.ProgrammingError, match="closed"):
            opened[0].execute("SELECT 1")
        assert path.read_bytes() == before
    finally:
        for connection in opened:
            connection.close()


def test_open_refuses_nonempty_unversioned_db(tmp_path):
    (tmp_path / "state").mkdir(parents=True, exist_ok=True)
    path = tmp_path / "state" / "delivery-receipts.sqlite3"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE other (id TEXT)")
    conn.commit()
    conn.close()
    with pytest.raises(StoreUnavailable):
        store(tmp_path)


def test_db_failure_is_not_not_found(tmp_path, monkeypatch):
    receipt_store = store(tmp_path)
    try:
        receipt_store.close()
        with pytest.raises(StoreUnavailable):
            receipt_store.offer(offer_payload())
        with pytest.raises(StoreUnavailable):
            receipt_store.lookup({"message_id": "msg-1"})
    finally:
        receipt_store.close()


def test_locked_db_fails_not_not_found(tmp_path):
    receipt_store = store(tmp_path)
    blocker = sqlite3.connect(tmp_path / "state" / "delivery-receipts.sqlite3")
    blocker.execute("BEGIN IMMEDIATE")
    try:
        with pytest.raises(StoreUnavailable):
            receipt_store.offer(offer_payload())
    finally:
        blocker.rollback()
        blocker.close()
        receipt_store.close()
