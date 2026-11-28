from __future__ import annotations

import hashlib
from typing import TYPE_CHECKING, cast

from serafima_plugin_api import ServiceError
from serafima_plugin_api.context import JsonObject, canonical_json

from .conversation import Drain
from .store import ConversationStore, SCTurnRow
from .triggers import reply_target

if TYPE_CHECKING:
    from serafima_plugin_sdk import DeliveryClient


def reply_payload(row: SCTurnRow) -> JsonObject:
    reply = cast(JsonObject, row.body["reply"])
    return {
        "message_id": cast(str, reply["id"]),
        "target": reply_target(row),
        "text": cast(str, reply["text"]),
    }


def intent_sha256(payload: JsonObject) -> str:
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


def matching_receipt(
    receipt: JsonObject | None, payload: JsonObject
) -> JsonObject | None:
    if receipt is None:
        return None
    if receipt["message_id"] != payload["message_id"] or receipt[
        "intent_sha256"
    ] != intent_sha256(payload):
        return None
    return receipt


async def offer(delivery: "DeliveryClient", payload: JsonObject) -> JsonObject | None:
    try:
        receipt = await delivery.offer(payload)
    except ServiceError as exc:
        if exc.code == "runtime_stopping":
            raise Drain from exc
        return None
    receipt = matching_receipt(receipt, payload)
    if receipt is not None and receipt["handoff"] in ("accepted", "rejected"):
        return receipt
    return None


async def lookup(
    delivery: "DeliveryClient", payload: JsonObject
) -> tuple[str, JsonObject | None, JsonObject | None]:
    try:
        result = await delivery.lookup({"message_id": payload["message_id"]})
    except ServiceError as exc:
        if exc.code == "runtime_stopping":
            raise Drain from exc
        return (
            "error",
            None,
            {"code": exc.code, "message": exc.message, "details": exc.details},
        )
    receipt = cast("JsonObject | None", result["receipt"])
    if result["lookup"] == "found":
        matching = matching_receipt(receipt, payload)
        if matching is None:
            return (
                "error",
                None,
                {
                    "code": "delivery_protocol_error",
                    "message": "lookup вернул чужой receipt",
                    "details": {},
                },
            )
        return "found", matching, None
    if result["lookup"] == "not_found":
        return "not_found", None, None
    if receipt is not None and matching_receipt(receipt, payload) is None:
        return (
            "error",
            None,
            {
                "code": "delivery_protocol_error",
                "message": "lookup вернул чужой receipt",
                "details": {},
            },
        )
    return "unknown", matching_receipt(receipt, payload), None


def save_receipt(store: ConversationStore, row: SCTurnRow, receipt: JsonObject) -> None:
    handoff = cast(str, receipt["handoff"])
    delivery_error = (
        {
            "code": "delivery_unknown",
            "message": "receipt не подтверждает доставку",
            "details": {},
        }
        if handoff == "unknown"
        else None
    )
    store.save_delivery(
        row.conversation_id,
        row.turn_id,
        handoff=handoff,
        receipt=receipt,
        delivery_error=delivery_error,
    )


def save_unknown(
    store: ConversationStore,
    row: SCTurnRow,
    error: JsonObject | None,
    receipt: JsonObject | None,
) -> None:
    store.save_delivery(
        row.conversation_id,
        row.turn_id,
        handoff="unknown",
        receipt=receipt,
        delivery_error=error,
    )


async def resolve_reply(
    store: ConversationStore, delivery: "DeliveryClient", row: SCTurnRow
) -> None:
    payload = reply_payload(row)
    if row.handoff == "pending":
        store.save_delivery(
            row.conversation_id,
            row.turn_id,
            handoff="offering",
            receipt=None,
            delivery_error=None,
        )
        receipt = await offer(delivery, payload)
        if receipt is not None:
            save_receipt(store, row, receipt)
            return
    kind, receipt, error = await lookup(delivery, payload)
    if kind == "found":
        save_receipt(store, row, cast(JsonObject, receipt))
        return
    if kind == "not_found":
        receipt = await offer(delivery, payload)
        if receipt is not None:
            save_receipt(store, row, receipt)
            return
        save_unknown(
            store,
            row,
            {
                "code": "delivery_unknown",
                "message": "offer после not_found не подтвердил доставку",
                "details": {},
            },
            None,
        )
        return
    save_unknown(store, row, cast(JsonObject, error), receipt)
