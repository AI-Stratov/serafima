from __future__ import annotations

from typing import TYPE_CHECKING

from serafima_plugin_api import ConfigError, ServiceError
from serafima_plugin_api.context import CallContext, JsonObject

from ..contracts.tools import (
    validate_call_input,
    validate_call_v1_input,
    validate_list_output,
    validate_list_v1_input,
    validate_tool_result,
)
from ._service import call

if TYPE_CHECKING:
    from . import Caller


class ToolsClient:
    def __init__(self, list_caller: Caller, call_caller: Caller) -> None:
        self._list_caller = list_caller
        self._call_caller = call_caller

    async def list(self, context: CallContext | None = None) -> JsonObject:
        result = await self._list_caller({}, context)
        try:
            validate_list_output(result, "output")
        except ConfigError as exc:
            raise ServiceError("tools_protocol_error", str(exc), {}) from exc
        return result

    async def call(
        self,
        name: str,
        arguments: JsonObject,
        tool_call_id: str,
        context: CallContext | None = None,
    ) -> JsonObject:
        payload: JsonObject = {
            "name": name,
            "arguments": arguments,
            "tool_call_id": tool_call_id,
        }
        return await call(
            self._call_caller,
            payload,
            context,
            validate_call_input,
            validate_tool_result,
            "tools_protocol_error",
        )


class ToolsV1Client:
    def __init__(self, list_caller: Caller, call_caller: Caller) -> None:
        self._list_caller = list_caller
        self._call_caller = call_caller

    async def list_v1(
        self,
        invocation_context: JsonObject | None,
        context: CallContext | None = None,
    ) -> JsonObject:
        payload: JsonObject = {"invocation_context": invocation_context}
        return await call(
            self._list_caller,
            payload,
            context,
            validate_list_v1_input,
            validate_list_output,
            "tools_protocol_error",
        )

    async def call_v1(
        self,
        name: str,
        arguments: JsonObject,
        tool_call_id: str,
        invocation_context: JsonObject | None,
        context: CallContext | None = None,
    ) -> JsonObject:
        payload: JsonObject = {
            "name": name,
            "arguments": arguments,
            "tool_call_id": tool_call_id,
            "invocation_context": invocation_context,
        }
        return await call(
            self._call_caller,
            payload,
            context,
            validate_call_v1_input,
            validate_tool_result,
            "tools_protocol_error",
        )
