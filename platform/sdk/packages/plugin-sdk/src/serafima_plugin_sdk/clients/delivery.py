from __future__ import annotations

from typing import TYPE_CHECKING

from serafima_plugin_api.context import CallContext, JsonObject

from ..contracts.delivery import (
    validate_delivery_receipt,
    validate_lookup_input,
    validate_lookup_output,
    validate_offer_input,
)
from ._service import call

if TYPE_CHECKING:
    from . import Caller

_PROTOCOL_ERROR = "delivery_protocol_error"


class DeliveryClient:
    def __init__(self, offer_caller: Caller, lookup_caller: Caller) -> None:
        self._offer_caller = offer_caller
        self._lookup_caller = lookup_caller

    async def offer(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        return await call(
            self._offer_caller,
            payload,
            context,
            validate_offer_input,
            validate_delivery_receipt,
            _PROTOCOL_ERROR,
        )

    async def lookup(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        return await call(
            self._lookup_caller,
            payload,
            context,
            validate_lookup_input,
            validate_lookup_output,
            _PROTOCOL_ERROR,
        )
