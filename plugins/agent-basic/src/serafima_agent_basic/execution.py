from __future__ import annotations

from typing import cast

from serafima_plugin_api import CallContext, ConfigError, ServiceError
from serafima_plugin_api.context import JsonObject, json_copy
from serafima_plugin_sdk import ModelClient, ToolsClient, ToolsV1Client, ToolsV2Client
from serafima_plugin_sdk import (
    validate_execute_input,
    validate_execute_output,
    validate_execute_v1_input,
)

from .messages import copy_history, history_call_ids, tool_result_json


def _preflight(
    batch: list[JsonObject],
    names: set[str],
    used_ids: set[str],
    remaining: int,
) -> None:
    for item in batch:
        name = cast(str, item["name"])
        if name not in names:
            raise ServiceError(
                "model_protocol_error", f"неизвестный инструмент: {name}", {}
            )
        call_id = cast(str, item["id"])
        if call_id in used_ids:
            raise ServiceError(
                "model_protocol_error", f"повтор tool_call_id: {call_id}", {}
            )
        used_ids.add(call_id)
    if len(batch) > remaining:
        raise ServiceError(
            "agent_tool_limit",
            f"batch из {len(batch)} вызовов превышает остаток tools.call: {remaining}",
            {},
        )


def _copy(envelope: JsonObject | None) -> JsonObject | None:
    return None if envelope is None else json_copy(envelope)


class _V0Tools:

    def __init__(self, tools: ToolsClient) -> None:
        self._tools = tools

    async def list(
        self, envelope: JsonObject | None, context: CallContext
    ) -> JsonObject:
        return await self._tools.list(context)

    async def call(
        self,
        envelope: JsonObject | None,
        name: str,
        arguments: JsonObject,
        tool_call_id: str,
        context: CallContext,
    ) -> JsonObject:
        return await self._tools.call(name, arguments, tool_call_id, context)


class _V1Tools:

    def __init__(self, tools: ToolsV1Client) -> None:
        self._tools = tools

    async def list(
        self, envelope: JsonObject | None, context: CallContext
    ) -> JsonObject:
        return await self._tools.list_v1(_copy(envelope), context)

    async def call(
        self,
        envelope: JsonObject | None,
        name: str,
        arguments: JsonObject,
        tool_call_id: str,
        context: CallContext,
    ) -> JsonObject:
        return await self._tools.call_v1(
            name, arguments, tool_call_id, _copy(envelope), context
        )


class _V2Tools(_V1Tools):
    def __init__(self, tools: ToolsV2Client) -> None:
        self._v2 = tools

    async def list(
        self, envelope: JsonObject | None, context: CallContext
    ) -> JsonObject:
        return await self._v2.list_v2(_copy(envelope), context)

    async def call(
        self,
        envelope: JsonObject | None,
        name: str,
        arguments: JsonObject,
        tool_call_id: str,
        context: CallContext,
    ) -> JsonObject:
        return await self._v2.call_v1(
            name, arguments, tool_call_id, _copy(envelope), context
        )


class ExecutionService:

    _tools: _V0Tools | _V1Tools | _V2Tools

    def __init__(
        self,
        model: ModelClient,
        tools: ToolsClient,
        max_model_calls: int,
        max_tool_calls: int,
        max_output_tokens: int,
    ) -> None:
        self._model = model
        self._tools = _V0Tools(tools)
        self._max_model_calls = max_model_calls
        self._max_tool_calls = max_tool_calls
        self._max_output_tokens = max_output_tokens

    async def __call__(self, payload: JsonObject, context: CallContext) -> JsonObject:
        try:
            validate_execute_input(payload, "input")
        except ConfigError as exc:
            raise ServiceError("bad_request", str(exc), {}) from exc
        return await self._execute(
            copy_history(cast("list[JsonObject]", payload["messages"])), None, context
        )

    async def _execute(
        self,
        messages: list[JsonObject],
        envelope: JsonObject | None,
        context: CallContext,
    ) -> JsonObject:
        input_ids = history_call_ids(messages)
        used_ids = set(input_ids)
        base = len(messages)
        model_calls = 0
        tool_calls = 0
        catalog = await self._tools.list(envelope, context)
        tools = cast("list[JsonObject]", catalog["tools"])
        unavailable = {
            cast(str, name)
            for provider in cast(list[JsonObject], catalog.get("providers", []))
            if provider["status"] == "unavailable"
            for name in cast(list[str], provider["tool_names"])
        }
        if unavailable:
            notice = "Некоторые возможности сейчас недоступны. Не считай работу или внешний эффект подтверждёнными."
            if messages and messages[0]["role"] == "system":
                messages[0]["content"] = (
                    cast(str, messages[0]["content"]) + "\n\n" + notice
                )
            else:
                messages.insert(0, {"role": "system", "content": notice})
            base = len(messages)
        names: set[str] = set()
        for spec in tools:
            name = cast(str, spec["name"])
            if name in names:
                raise ServiceError(
                    "tools_protocol_error", f"дубликат имени инструмента: {name}", {}
                )
            names.add(name)
        names.update(unavailable)
        while True:
            if model_calls >= self._max_model_calls:
                raise ServiceError(
                    "agent_model_limit",
                    f"исчерпан лимит model.complete: {self._max_model_calls}",
                    {},
                )
            response = await self._model.complete(
                messages,
                tools if tool_calls < self._max_tool_calls else [],
                self._max_output_tokens,
                context,
            )
            model_calls += 1
            message = cast(JsonObject, response["message"])
            reason = cast(str, response["finish_reason"])
            if reason == "stop":
                messages.append(message)
                break
            if reason != "tool_calls":
                raise ServiceError(
                    "model_incomplete", f"модель не завершила ответ: {reason}", {}
                )
            batch = cast("list[JsonObject]", message["tool_calls"])
            _preflight(batch, names, used_ids, self._max_tool_calls - tool_calls)
            messages.append(message)
            for item in batch:
                if item["name"] in unavailable:
                    result: JsonObject = {
                        "status": "error",
                        "code": "unavailable",
                        "message": "Возможность временно недоступна",
                    }
                else:
                    result = await self._tools.call(
                        envelope,
                        cast(str, item["name"]),
                        cast(JsonObject, item["arguments"]),
                        cast(str, item["id"]),
                        context,
                    )
                tool_calls += 1
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": cast(str, item["id"]),
                        "content": tool_result_json(result),
                    }
                )
        output: JsonObject = {
            "text": cast(str, messages[-1]["content"]),
            "appended_messages": messages[base:],
            "model_calls": model_calls,
            "tool_calls": tool_calls,
        }
        try:
            validate_execute_output(output, "output", used_ids=set(input_ids))
        except ConfigError as exc:
            raise ServiceError("agent_protocol_error", str(exc), {}) from exc
        return output


class ContextExecutionService(ExecutionService):

    def __init__(
        self,
        model: ModelClient,
        tools: ToolsV1Client,
        max_model_calls: int,
        max_tool_calls: int,
        max_output_tokens: int,
    ) -> None:
        self._model = model
        self._tools = _V1Tools(tools)
        self._max_model_calls = max_model_calls
        self._max_tool_calls = max_tool_calls
        self._max_output_tokens = max_output_tokens

    async def __call__(self, payload: JsonObject, context: CallContext) -> JsonObject:
        try:
            validate_execute_v1_input(payload, "input")
        except (ConfigError, ValueError) as exc:
            raise ServiceError("bad_request", str(exc), {}) from exc
        return await self._execute(
            copy_history(cast("list[JsonObject]", payload["messages"])),
            _copy(cast("JsonObject | None", payload["invocation_context"])),
            context,
        )


class AvailableExecutionService(ContextExecutionService):
    def __init__(
        self,
        model: ModelClient,
        tools: ToolsV2Client,
        max_model_calls: int,
        max_tool_calls: int,
        max_output_tokens: int,
    ) -> None:
        self._model = model
        self._tools = _V2Tools(tools)
        self._max_model_calls = max_model_calls
        self._max_tool_calls = max_tool_calls
        self._max_output_tokens = max_output_tokens
