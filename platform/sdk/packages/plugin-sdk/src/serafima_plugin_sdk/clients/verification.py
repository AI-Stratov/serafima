from __future__ import annotations

from typing import TYPE_CHECKING, cast

from serafima_plugin_api import ServiceError
from serafima_plugin_api.context import CallContext, JsonObject

from ..contracts.verification import (
    plan_sha256,
    validate_verification,
    validate_verification_input,
)
from ._service import call

if TYPE_CHECKING:
    from . import Caller


class VerificationClient:
    def __init__(self, caller: Caller) -> None:
        self._caller = caller

    async def repo_report(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            validate_verification_input,
            validate_verification,
            "verification_protocol_error",
        )
        if result["candidate_ref"] != payload["candidate_ref"] or result[
            "plan_sha256"
        ] != plan_sha256(cast(JsonObject, payload["plan"])):
            raise ServiceError(
                "verification_protocol_error", "verification другого candidate/Plan", {}
            )
        return result
