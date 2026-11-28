"""Typed acceptance and lookup of distinct code-change return events."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from serafima_plugin_api import CallContext, JsonObject, ServiceError

from ..contracts import change_execution as e
from ..contracts import change_outcome as o
from ..contracts.assistant_sc import validate_sc_turn_id_input
from ._service import call

if TYPE_CHECKING:
    from . import Caller


def _correlate(condition: bool) -> None:
    if not condition:
        raise ServiceError(
            "assistant_change_protocol_error",
            "Assistant change response does not match the request",
            {},
        )


class AssistantChangeClient:
    def __init__(self, caller: Caller) -> None:
        self._caller = caller

    async def accept(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            o.validate_assistant_change_event,
            o.validate_assistant_change_receipt,
            "assistant_change_protocol_error",
        )
        _correlate(
            all(
                result[name] == payload[name]
                for name in ("event_id", "conversation_ref", "outcome_ref", "route_ref")
            )
            and result["event_sha256"] == e.change_sha256(payload)
        )
        return result

    async def get(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            o.validate_assistant_change_get_input,
            o.validate_assistant_change_get_output,
            "assistant_change_protocol_error",
        )
        _correlate(
            cast(JsonObject, result["receipt"])["event_id"] == payload["event_id"]
        )
        return result

    async def get_v4(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            validate_sc_turn_id_input,
            o.validate_entry_view_v4,
            "assistant_change_protocol_error",
        )
        _correlate(
            all(
                result[name] == payload[name] for name in ("conversation_id", "turn_id")
            )
        )
        return result

    async def history_v4(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            o.validate_history_v4_input,
            o.validate_history_v4_output,
            "assistant_change_protocol_error",
        )
        _correlate(result["conversation_id"] == payload["conversation_id"])
        entries = cast(list[JsonObject], result["entries"])
        _correlate(len(entries) <= cast(int, payload["limit"]))
        if result["next_before_entry_seq"] is not None:
            _correlate(
                bool(entries)
                and result["next_before_entry_seq"] == entries[0]["accepted_seq"]
            )
        if payload["before_entry_seq"] is not None:
            _correlate(
                all(
                    cast(int, item["accepted_seq"])
                    < cast(int, payload["before_entry_seq"])
                    for item in entries
                )
            )
        return result
