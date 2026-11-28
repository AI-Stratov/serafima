"""Correlated clients for code-change routing, admission and outcomes."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from serafima_plugin_api import CallContext, JsonObject, ServiceError

from ..contracts import change as c
from ..contracts import change_execution as e
from ..contracts import change_ingress as i
from ..contracts import change_outcome as o
from ._service import call

if TYPE_CHECKING:
    from . import Caller


def _correlate(condition: bool) -> None:
    if not condition:
        raise ServiceError(
            "change_ingress_protocol_error",
            "Code-change response does not match the request",
            {},
        )


class ChangeIngressClient:
    def __init__(self, caller: Caller) -> None:
        self._caller = caller

    async def sources(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            i.validate_change_sources_input,
            i.validate_change_sources_output,
            "change_ingress_protocol_error",
        )
        _correlate(len(cast(list, result["items"])) <= cast(int, payload["limit"]))
        current, following = payload["cursor"], result["next_cursor"]
        if following is not None:
            _correlate(
                int(cast(str, following)[2:])
                == (0 if current is None else int(cast(str, current)[2:]))
                + len(cast(list, result["items"]))
            )
        return result

    async def ingress(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            i.validate_change_ingress,
            i.validate_change_ingress_receipt,
            "change_ingress_protocol_error",
        )
        admission = cast(JsonObject, result["admission"])
        execution = cast(JsonObject, payload["execution_input"])
        _correlate(
            result["key"] == execution["key"]
            and result["ingress_sha256"] == e.change_sha256(payload)
            and result["route_ref"] == payload["route_ref"]
            and admission["intent_sha256"] == e.change_sha256(execution)
        )
        return result

    async def lookup(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            c.validate_lookup_input,
            i.validate_change_ingress_lookup_output,
            "change_ingress_protocol_error",
        )
        if result["status"] != "not_found":
            _correlate(cast(JsonObject, result["receipt"])["key"] == payload["key"])
        return result

    async def read(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            c.validate_read_input,
            i.validate_change_ingress_read_output,
            "change_ingress_protocol_error",
        )
        _correlate(
            cast(JsonObject, cast(JsonObject, result["receipt"])["admission"])[
                "work_ref"
            ]
            == payload["work_ref"]
        )
        return result

    async def cancel(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            i.validate_change_ingress_cancel_input,
            i.validate_change_ingress_cancel_receipt,
            "change_ingress_protocol_error",
        )
        _correlate(
            all(
                result[name] == payload[name]
                for name in ("request_id", "key", "ingress_sha256")
            )
        )
        return result

    async def outcomes(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            o.validate_change_outcomes_input,
            o.validate_change_outcomes_output,
            "change_ingress_protocol_error",
        )
        items = cast(list[JsonObject], result["items"])
        _correlate(
            result["work_ref"] == payload["work_ref"]
            and len(items) <= cast(int, payload["limit"])
        )
        if payload["after_revision"] is not None:
            _correlate(
                all(
                    int(cast(str, item["work_revision"])[1:])
                    > int(cast(str, payload["after_revision"])[1:])
                    for item in items
                )
            )
        return result

    async def flush_return(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            c.validate_read_input,
            c.validate_work_view,
            "change_ingress_protocol_error",
        )
        _correlate(result["work_ref"] == payload["work_ref"])
        return result

    async def outcome_read(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            o.validate_change_outcome_read_input,
            o.validate_change_outcome_read_output,
            "change_ingress_protocol_error",
        )
        _correlate(result["outcome_ref"] == payload["outcome_ref"])
        return result


class ChangeRouteClient:
    def __init__(self, caller: Caller) -> None:
        self._caller = caller

    async def read(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            i.validate_change_route_read_input,
            i.validate_change_route_read_output,
            "change_ingress_protocol_error",
        )
        _correlate(result["route_ref"] == payload["route_ref"])
        return result
