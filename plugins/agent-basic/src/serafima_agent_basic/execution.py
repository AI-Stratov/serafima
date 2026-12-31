from __future__ import annotations

from typing import cast

from serafima_plugin_api import CallContext, ConfigError, ServiceError
from serafima_plugin_api.context import JsonObject, json_copy
from serafima_plugin_sdk import (
    ModelClient,
    ToolsV2Client,
    validate_execute_v1_input,
)
from serafima_plugin_sdk.agent_runtime import (
    copy_history,
    extract_stream_target,
    finalize_execute_output,
    history_call_ids,
    initial_taint_sources,
    invalid_tool_arguments_result,
    preflight_tool_batch,
    prepare_agent_catalog,
    taint_tracking_enabled,
    tool_result_json,
    unavailable_tool_result,
    unknown_tool_result,
    with_taint,
)


def _copy(envelope: JsonObject | None) -> JsonObject | None:
    return None if envelope is None else json_copy(envelope)


class AvailableExecutionService:
    def __init__(
        self,
        model: ModelClient,
        tools: ToolsV2Client,
        max_model_calls: int,
        max_tool_calls: int,
        max_output_tokens: int,
    ) -> None:
        self._model = model
        self._tools = tools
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

    async def _execute(
        self,
        messages: list[JsonObject],
        envelope: JsonObject | None,
        context: CallContext,
    ) -> JsonObject:
        catalog = await self._tools.list_v2(_copy(envelope), context)
        messages, tools, name_list, unavailable_list = prepare_agent_catalog(
            messages, catalog
        )
        names = set(name_list)
        unavailable = set(unavailable_list)
        input_ids = set(history_call_ids(messages))
        used_ids = set(input_ids)
        base = len(messages)
        model_calls = 0
        tool_calls = 0
        track_taint = taint_tracking_enabled(envelope)
        taint_sources = initial_taint_sources(envelope)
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
                stream_target=extract_stream_target(envelope),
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
            preflight_tool_batch(
                batch, names, used_ids, self._max_tool_calls - tool_calls
            )
            messages.append(message)
            for item in batch:
                name = cast(str, item["name"])
                args_error = item.get("arguments_error")
                if isinstance(args_error, str) and args_error:
                    result = invalid_tool_arguments_result(name, args_error)
                elif name in unavailable:
                    result = unavailable_tool_result()
                elif name not in names:
                    result = unknown_tool_result(name, sorted(names - unavailable))
                else:
                    call_env = (
                        with_taint(envelope, taint_sources)
                        if track_taint
                        else _copy(envelope)
                    )
                    result = await self._tools.call_v1(
                        name,
                        cast(JsonObject, item["arguments"]),
                        cast(str, item["id"]),
                        call_env,
                        context,
                    )
                    if (
                        track_taint
                        and result.get("status") == "ok"
                        and name not in taint_sources
                    ):
                        taint_sources.append(name)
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
        return finalize_execute_output(output, input_ids)
