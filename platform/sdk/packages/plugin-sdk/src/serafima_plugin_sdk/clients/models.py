from __future__ import annotations

from typing import TYPE_CHECKING, cast

from serafima_plugin_api.context import CallContext, JsonObject, json_copy

from ..contracts.models import validate_complete_input, validate_complete_output
from ._service import call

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

        async def _send(outbound: JsonObject, ctx: CallContext | None) -> JsonObject:
            if stream_target is not None:
                outbound["stream_target"] = json_copy(stream_target)
            return await self._caller(outbound, ctx)

        return await call(
            _send,
            payload,
            context,
            validate_complete_input,
            validate_complete_output,
            "model_protocol_error",
        )
