"""Client for a model-bound scoped Assistant admission."""

from __future__ import annotations

from typing import TYPE_CHECKING

from serafima_plugin_api import CallContext, JsonObject, ServiceError

from ..contracts.assistant_models import validate_model_admission, validate_model_submit
from ._service import call

if TYPE_CHECKING:
    from . import Caller


class ModelAssistantClient:
    def __init__(self, caller: Caller) -> None:
        self._caller = caller

    async def submit(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        result = await call(
            self._caller,
            payload,
            context,
            validate_model_submit,
            validate_model_admission,
            "assistant_protocol_error",
        )
        if any(
            result[name] != payload[name]
            for name in ("conversation_id", "input_id", "model_ref")
        ):
            raise ServiceError(
                "assistant_protocol_error",
                "Модель и ход подтверждения не совпали с запросом",
                {},
            )
        return result
