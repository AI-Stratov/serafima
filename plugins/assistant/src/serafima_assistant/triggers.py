from __future__ import annotations

import hashlib
import json
from typing import TYPE_CHECKING, cast

from serafima_plugin_api import ServiceError
from serafima_plugin_api.context import JsonObject, canonical_json

if TYPE_CHECKING:
    from .store import SCTurnRow

TURN_STATUS_TEXT: dict[str, str] = {
    "cancelled": (
        "Служебная отметка: ответ на этот ход отменён. "
        "Отмена не означает откат действий инструментов"
    ),
    "failed": (
        "Служебная отметка: ответ на этот ход не завершился из-за ошибки. "
        "Начатые действия инструментов могли выполниться; их исход требует проверки"
    ),
    "interrupted": (
        "Служебная отметка: ответ на этот ход прерван. "
        "Исход начатых действий может быть неизвестен; автоматически они не повторялись"
    ),
}


def canonical_list_text(value: object) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def canonical_list_bytes(value: object) -> bytes:
    return canonical_list_text(value).encode("utf-8")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def trigger_text(row: SCTurnRow) -> str:
    return cast(str, row.request["text"])


def trigger_message(row: SCTurnRow) -> JsonObject:
    return {"role": "user", "content": trigger_text(row)}


def reply_target(row: SCTurnRow) -> JsonObject:
    return cast(JsonObject, row.request["reply_to"])


def turn_group(row: SCTurnRow) -> list[JsonObject]:
    if row.state == "answered":
        materialization = row.body["context_materialization"]
        output = row.body["output"]
        if output is None:
            raise ServiceError(
                "assistant_store_error",
                f"ответ хода {row.turn_id} без output",
                {},
            )
        if materialization is None:
            raise ServiceError(
                "assistant_store_error",
                f"ответ хода {row.turn_id} без материализации",
                {},
            )
        users = [
            m
            for m in cast("list[JsonObject]", materialization["prepared_messages"])
            if m.get("role") == "user"
        ]
        if not users:
            raise ServiceError(
                "assistant_store_error",
                f"materialization хода {row.turn_id} без user",
                {},
            )
        user_text = cast(str, users[-1]["content"])
        return [
            {"role": "user", "content": user_text},
            *cast("list[JsonObject]", output.get("appended_messages", [])),
        ]
    if row.state in TURN_STATUS_TEXT:
        return [
            trigger_message(row),
            {
                "role": "assistant",
                "content": TURN_STATUS_TEXT[row.state],
                "tool_calls": [],
            },
        ]
    raise ServiceError(
        "assistant_store_error",
        f"ход {row.turn_id} не terminal executed: {row.state}",
        {},
    )


def group_sha256(row: SCTurnRow) -> str:
    preimage: JsonObject = {"source_kind": row.source_kind, "messages": turn_group(row)}
    return sha256_hex(canonical_json(preimage).encode("utf-8"))
