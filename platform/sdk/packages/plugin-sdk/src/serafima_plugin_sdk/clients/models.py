from __future__ import annotations

from typing import TYPE_CHECKING, cast

from serafima_plugin_api import ConfigError, ServiceError
from serafima_plugin_api.context import CallContext, JsonObject, json_copy

from ..contracts.models import validate_complete_input, validate_complete_output

if TYPE_CHECKING:
    from . import Caller


class ModelClient:
    def __init__(self, caller: Caller) -> None:
        self._caller = caller

    async def complete(
        self,
        messages: list[JsonObject],
        tools: list[JsonObject],
        max_output_tokens: int,
        context: CallContext | None = None,
        *,
        stream_target: JsonObject | None = None,
    ) -> JsonObject:
        payload = cast(
            JsonObject,
            {
                "messages": messages,
                "tools": tools,
                "max_output_tokens": max_output_tokens,
            },
        )
        try:
            validate_complete_input(payload, "input")
            outbound = json_copy(payload)
        except (ConfigError, ValueError) as exc:
            raise ServiceError("bad_request", str(exc), {}) from exc
        if stream_target is not None:
            outbound["stream_target"] = json_copy(stream_target)
        result = await self._caller(outbound, context)
        try:
            validate_complete_output(result, "output")
        except ConfigError as exc:
            raise ServiceError("model_protocol_error", str(exc), {}) from exc
        return result
