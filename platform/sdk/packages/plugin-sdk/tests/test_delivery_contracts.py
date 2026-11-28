import pytest

from serafima_plugin_api import CallContext, ConfigError, ServiceError
from serafima_plugin_sdk import (
    DeliveryClient,
    validate_delivery_receipt,
    validate_intent_sha256,
    validate_lookup_input,
    validate_lookup_output,
    validate_offer_input,
    validate_target,
)

CTX = CallContext(run_id="r1", call_id="c1", parent_call_id=None)

TARGET = {"route": "fixture", "destination": "owner"}
INTENT_SHA256 = "a" * 64


def offer_input(**overrides):
    payload = {
        "message_id": "m1",
        "target": dict(TARGET),
        "text": "Ответ сохранён.",
    }
    payload.update(overrides)
    return payload


def receipt(**overrides):
    item = {
        "message_id": "m1",
        "handoff": "accepted",
        "channel": "not_observed",
        "intent_sha256": INTENT_SHA256,
        "receipt_ref": "fixture:m1",
    }
    item.update(overrides)
    return item


def lookup_output(**overrides):
    result = {"message_id": "m1", "receipt": receipt(), "lookup": "found"}
    result.update(overrides)
    return result


def caller(outcome, calls):
    async def invoke(payload, context):
        calls.append((payload, context))
        return outcome

    return invoke


def test_target_accepted():
    target = {"route": "fixture", "destination": "owner"}
    assert validate_target(target, "target") == target


@pytest.mark.parametrize(
    "target",
    [
        {"route": "fixture"},
        {"route": "fixture", "destination": "owner", "extra": 1},
        {"route": "  ", "destination": "owner"},
        {"route": "fixture", "destination": ""},
        {"route": 5, "destination": "owner"},
        {"route": "fixture", "destination": None},
        "fixture",
        None,
    ],
)
def test_bad_target_rejected(target):
    with pytest.raises(ConfigError):
        validate_target(target, "target")


def test_offer_input_accepted():
    payload = offer_input()
    assert validate_offer_input(payload, "input") == payload


def test_offer_input_values_not_trimmed():
    result = validate_offer_input(offer_input(text=" ответ "), "input")
    assert result["text"] == " ответ "


def test_offer_input_unknown_and_missing_fields():
    with pytest.raises(ConfigError, match="неизвестные поля"):
        validate_offer_input({**offer_input(), "extra": 1}, "input")
    with pytest.raises(ConfigError, match="отсутствуют поля"):
        validate_offer_input({"message_id": "m1", "text": "текст"}, "input")


def test_lookup_input_accepted():
    assert validate_lookup_input({"message_id": "m1"}, "input") == {"message_id": "m1"}
    with pytest.raises(ConfigError, match="неизвестные поля"):
        validate_lookup_input({"message_id": "m1", "receipt": None}, "input")
    with pytest.raises(ConfigError, match="непустой строкой"):
        validate_lookup_input({"message_id": " "}, "input")


def test_delivery_receipt_accepted():
    item = receipt()
    assert validate_delivery_receipt(item, "receipt") == item
    assert (
        validate_delivery_receipt(receipt(receipt_ref=None), "receipt")["receipt_ref"]
        is None
    )


def test_delivery_receipt_unknown_fields_and_missing():
    with pytest.raises(ConfigError, match="неизвестные поля"):
        validate_delivery_receipt({**receipt(), "extra": 1}, "receipt")
    incomplete = receipt()
    del incomplete["receipt_ref"]
    with pytest.raises(ConfigError, match="отсутствуют поля"):
        validate_delivery_receipt(incomplete, "receipt")


@pytest.mark.parametrize(
    "value",
    [
        "A" * 64,
        "a" * 63,
        "a" * 65,
        "z" * 64,
        "a" * 63 + " ",
        "",
        5,
        None,
    ],
)
def test_bad_intent_sha256_rejected(value):
    with pytest.raises(ConfigError, match="intent_sha256"):
        validate_delivery_receipt(receipt(intent_sha256=value), "receipt")


def test_intent_sha256_accepted():
    assert validate_intent_sha256("0" * 64, "hash") == "0" * 64
    assert validate_intent_sha256("f" * 64, "hash") == "f" * 64


@pytest.mark.parametrize("handoff", ["pending", "none", "offering", "", 5, True])
def test_bad_receipt_handoff_rejected(handoff):
    with pytest.raises(ConfigError, match="handoff"):
        validate_delivery_receipt(receipt(handoff=handoff), "receipt")


@pytest.mark.parametrize("channel", ["observed", "pending", "", 5])
def test_bad_receipt_channel_rejected(channel):
    with pytest.raises(ConfigError, match="channel"):
        validate_delivery_receipt(receipt(channel=channel), "receipt")


def test_receipt_ref_requires_string_or_null():
    with pytest.raises(ConfigError, match="receipt_ref"):
        validate_delivery_receipt(receipt(receipt_ref=5), "receipt")


def test_lookup_found_accepted():
    result = validate_lookup_output(lookup_output(), "output")
    assert result["receipt"]["handoff"] == "accepted"
    assert result["lookup"] == "found"


def test_lookup_null_receipt_requires_not_found_or_unknown():
    assert (
        validate_lookup_output(
            lookup_output(receipt=None, lookup="not_found"), "output"
        )
    )["receipt"] is None
    assert (
        validate_lookup_output(lookup_output(receipt=None, lookup="unknown"), "output")
    )["receipt"] is None
    with pytest.raises(ConfigError, match="found требует receipt"):
        validate_lookup_output(lookup_output(receipt=None), "output")


def test_lookup_found_requires_same_message_id():
    with pytest.raises(ConfigError, match="message_id должен совпадать"):
        validate_lookup_output(
            lookup_output(receipt=receipt(message_id="m2")), "output"
        )


def test_lookup_result_enum_rejected():
    with pytest.raises(ConfigError, match="lookup должен быть одним из"):
        validate_lookup_output(lookup_output(lookup="pending"), "output")
    with pytest.raises(ConfigError, match="lookup должен быть одним из"):
        validate_lookup_output(lookup_output(lookup=5), "output")


def test_lookup_output_unknown_fields():
    with pytest.raises(ConfigError, match="неизвестные поля"):
        validate_lookup_output({**lookup_output(), "extra": 1}, "output")


@pytest.mark.asyncio
async def test_delivery_client_sends_exact_payload_and_context():
    calls = []
    offer_outcome = receipt()
    lookup_outcome = lookup_output()
    client = DeliveryClient(caller(offer_outcome, calls), caller(lookup_outcome, calls))
    payload = offer_input()
    result = await client.offer(payload, CTX)
    assert calls == [(payload, CTX)]
    assert result == offer_outcome
    lookup_payload = {"message_id": "m1"}
    lookup_result = await client.lookup(lookup_payload, CTX)
    assert calls[1] == (lookup_payload, CTX)
    assert lookup_result == lookup_outcome


@pytest.mark.asyncio
async def test_delivery_client_bad_input_skips_caller():
    calls = []
    client = DeliveryClient(caller(receipt(), calls), caller(receipt(), calls))
    for payload in (
        {},
        offer_input(message_id="  "),
        offer_input(text=" "),
        offer_input(target={"route": "fixture"}),
        {"message_id": "m1", "receipt": None},
    ):
        with pytest.raises(ServiceError) as exc_info:
            await client.offer(payload, None)
        assert exc_info.value.code == "bad_request"
    with pytest.raises(ServiceError) as exc_info:
        await client.lookup({"message_id": 5}, None)
    assert exc_info.value.code == "bad_request"
    assert calls == []


@pytest.mark.asyncio
async def test_delivery_client_rejects_bad_output():
    calls = []
    for outcome in (
        {"handoff": "accepted"},
        receipt(channel="shown"),
        receipt(intent_sha256="A" * 64),
        receipt(message_id=""),
    ):
        client = DeliveryClient(caller(outcome, calls), caller(outcome, calls))
        with pytest.raises(ServiceError) as exc_info:
            await client.offer(offer_input(), None)
        assert exc_info.value.code == "delivery_protocol_error"
    for outcome in (
        {"message_id": "m1", "receipt": None, "lookup": "found"},
        lookup_output(receipt=receipt(message_id="m2")),
        {"message_id": "m1", "receipt": receipt(), "lookup": "pending"},
    ):
        client = DeliveryClient(caller(outcome, calls), caller(outcome, calls))
        with pytest.raises(ServiceError) as exc_info:
            await client.lookup({"message_id": "m1"}, None)
        assert exc_info.value.code == "delivery_protocol_error"
    assert len(calls) == 7


@pytest.mark.asyncio
async def test_delivery_client_non_json_payload_rejected():
    calls = []
    client = DeliveryClient(caller(receipt(), calls), caller(receipt(), calls))
    with pytest.raises(ServiceError) as exc_info:
        await client.offer(offer_input(text=object()), None)
    assert exc_info.value.code == "bad_request"
    assert calls == []


@pytest.mark.asyncio
async def test_delivery_client_service_error_propagates():
    failure = ServiceError("upstream_down", "недоступен", {})
    calls = []

    async def failing(payload, context):
        calls.append((payload, context))
        raise failure

    client = DeliveryClient(failing, caller(receipt(), calls))
    with pytest.raises(ServiceError) as exc_info:
        await client.offer(offer_input(), None)
    assert exc_info.value is failure
    assert len(calls) == 1
