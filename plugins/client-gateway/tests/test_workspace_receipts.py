import pytest

from serafima_client_gateway.receipts import ReceiptStore
from serafima_plugin_api import ServiceError

from test_receipts import offer_payload


def test_dynamic_delivery_requires_fresh_authorization_even_for_known_destination(
    tmp_path,
):
    store = ReceiptStore(tmp_path, "gateway-test", None)
    payload = offer_payload()
    try:
        with pytest.raises(ServiceError) as exc:
            store.offer(payload)
        assert exc.value.code == "not_found"
        receipt = store.offer(payload, destinations=frozenset({"c1"}))
        with pytest.raises(ServiceError) as exc:
            store.offer(offer_payload("msg-new"), destinations=frozenset({"guessed"}))
        assert exc.value.code == "not_found"
        assert store.lookup({"message_id": "msg-new"})["lookup"] == "not_found"
        assert store.lookup({"message_id": "msg-1"})["receipt"] == receipt
    finally:
        store.close()


def test_dynamic_delivery_receipt_reopens_without_static_config_allowlist(tmp_path):
    payload = offer_payload()
    first = ReceiptStore(tmp_path, "gateway-test", None)
    try:
        receipt = first.offer(payload, destinations=frozenset({"c1"}))
    finally:
        first.close()
    reopened = ReceiptStore(tmp_path, "gateway-test", None)
    try:
        assert reopened.lookup({"message_id": "msg-1"})["receipt"] == receipt
        assert (
            reopened.offer(payload, destinations=frozenset({"c1", "archived"}))
            == receipt
        )
        payload = offer_payload("msg-guessed")
        payload["target"]["destination"] = "unissued"
        with pytest.raises(ServiceError) as exc:
            reopened.offer(payload, destinations=frozenset({"c1", "archived"}))
        assert exc.value.code == "not_found"
    finally:
        reopened.close()
