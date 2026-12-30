"""Validated client for availability-aware tool discovery (tools.list.v2)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from serafima_plugin_api import CallContext, JsonObject

from ..contracts.availability import validate_tools_list_v2_output
from ..contracts.tools import validate_list_v1_input
from ._service import call
from .tools import ToolsV1Client

if TYPE_CHECKING:
    from . import Caller


class ToolsV2Client(ToolsV1Client):
    def __init__(self, list_caller: Caller, call_caller: Caller) -> None:
        super().__init__(list_caller, call_caller)

    async def list_v2(
        self, invocation_context: JsonObject | None, context: CallContext | None = None
    ) -> JsonObject:
        payload: JsonObject = {"invocation_context": invocation_context}
        return await call(
            self._list_caller,
            payload,
            context,
            validate_list_v1_input,
            validate_tools_list_v2_output,
            "tools_protocol_error",
        )
