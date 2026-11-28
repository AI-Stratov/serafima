"""Validated clients for confirmed directories and optional capabilities."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from serafima_plugin_api import (
    CallContext,
    ConfigError,
    JsonObject,
    ServiceError,
    json_copy,
)

from ..contracts.availability import (
    validate_assistant_directory_check_input,
    validate_assistant_directory_check_output,
    validate_context_enrich_output,
    validate_directory_publication_ack,
    validate_directory_snapshot_output,
    validate_tools_list_v2_output,
)
from ..contracts.assistant_sc import validate_sc_collect_input
from ..contracts.tools import validate_list_v1_input
from ..contracts.workspace import validate_workspace_empty_input
from ._service import call
from .tools import ToolsV1Client

if TYPE_CHECKING:
    from . import Caller


class AssistantDirectoryClient:
    def __init__(self, caller: Caller, *, expected_provider: str | None = None) -> None:
        self._caller = caller
        self._expected_provider = expected_provider

    async def check(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        try:
            request = json_copy(payload)
            validate_assistant_directory_check_input(request, "input")
        except (ValueError, ConfigError) as exc:
            raise ServiceError("bad_request", str(exc), {}) from exc
        if self._expected_provider is not None and any(
            ref["provider_instance_id"] != self._expected_provider
            for ref in cast(list[JsonObject], request["conversation_refs"])
        ):
            raise ServiceError(
                "bad_request", "Разговор относится к другому provider", {}
            )
        result = await call(
            self._caller,
            request,
            context,
            lambda value, _where: cast(JsonObject, value),
            validate_assistant_directory_check_output,
            "directory_protocol_error",
        )
        refs = cast(list[JsonObject], request["conversation_refs"])
        provider = self._expected_provider or (
            cast(str, refs[0]["provider_instance_id"]) if refs else None
        )
        names = [cast(str, ref["conversation_id"]) for ref in refs]
        missing = cast(list[str], result["missing_conversation_ids"])
        if (
            provider is not None and result["provider_instance_id"] != provider
        ) or missing != [name for name in names if name in missing]:
            raise ServiceError(
                "directory_protocol_error", "Ответ относится к другому каталогу", {}
            )
        return result


class WorkspaceDirectoryClient:
    def __init__(self, caller: Caller) -> None:
        self._caller = caller

    async def snapshot(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        return await call(
            self._caller,
            payload,
            context,
            validate_workspace_empty_input,
            validate_directory_snapshot_output,
            "directory_protocol_error",
        )


class DirectoryPublisherClient:
    def __init__(self, caller: Caller) -> None:
        self._caller = caller

    async def refresh(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        return await call(
            self._caller,
            payload,
            context,
            validate_workspace_empty_input,
            validate_directory_publication_ack,
            "directory_protocol_error",
        )


class AssistantEnrichmentClient:
    def __init__(self, caller: Caller) -> None:
        self._caller = caller

    async def collect(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        try:
            request = json_copy(payload)
        except ValueError as exc:
            raise ServiceError("bad_request", str(exc), {}) from exc
        result = await call(
            self._caller,
            request,
            context,
            validate_sc_collect_input,
            validate_context_enrich_output,
            "assistant_context_error",
        )
        size = sum(
            len(cast(str, row["source_ref"])) + len(cast(str, row["text"]))
            for row in cast(list[JsonObject], result["blocks"])
        )
        if size > cast(int, request["max_chars"]):
            raise ServiceError(
                "assistant_context_error", "Контекст превышает max_chars", {}
            )
        return result


class ToolsV2Client:
    def __init__(self, list_caller: Caller, call_caller: Caller) -> None:
        self._list_caller = list_caller
        self._calls = ToolsV1Client(list_caller, call_caller)

    async def list_v2(
        self,
        invocation_context: JsonObject | None,
        context: CallContext | None = None,
    ) -> JsonObject:
        return await call(
            self._list_caller,
            {"invocation_context": invocation_context},
            context,
            validate_list_v1_input,
            validate_tools_list_v2_output,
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
        return await self._calls.call_v1(
            name, arguments, tool_call_id, invocation_context, context
        )
