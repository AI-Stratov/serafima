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
    MAX_LENGTH_CONTINUATIONS,
    append_length_continuation,
    copy_history,
    extract_stream_target,
    finalize_execute_output,
    finalize_length_text,
    history_call_ids,
    initial_taint_sources,
    invalid_tool_arguments_result,
    merge_length_partials,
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
        appended: list[JsonObject] = []
        model_calls = 0
        tool_calls = 0
        length_continuations = 0
        length_partials: list[str] = []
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
                final_text = merge_length_partials(
                    length_partials, cast(str, message["content"])
                )
                final_msg: JsonObject = dict(message)
                final_msg["content"] = final_text
                messages.append(final_msg)
                appended.append(final_msg)
                break
            if reason == "length":
                raw_content = message.get("content")
                partial_text = (
                    raw_content
                    if isinstance(raw_content, str) and raw_content.strip()
                    else None
                )
                if partial_text is not None:
                    length_partials.append(partial_text)
                if (
                    length_continuations < MAX_LENGTH_CONTINUATIONS
                    and model_calls < self._max_model_calls
                ):
                    messages = append_length_continuation(messages, partial_text)
                    length_continuations += 1
                    continue
                exhausted_msg: JsonObject = {
                    "role": "assistant",
                    "content": finalize_length_text(length_partials),
                    "tool_calls": [],
                }
                reasoning = message.get("reasoning_content")
                if isinstance(reasoning, str) and reasoning:
                    exhausted_msg["reasoning_content"] = reasoning
                messages.append(exhausted_msg)
                appended.append(exhausted_msg)
                break
            if reason != "tool_calls":
                raise ServiceError(
                    "model_incomplete", f"модель не завершила ответ: {reason}", {}
                )
            length_continuations = 0
            length_partials = []
            batch = cast("list[JsonObject]", message["tool_calls"])
            preflight_tool_batch(
                batch, names, used_ids, self._max_tool_calls - tool_calls
            )
            messages.append(message)
            appended.append(message)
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
                tool_msg: JsonObject = {
                    "role": "tool",
                    "tool_call_id": cast(str, item["id"]),
                    "content": tool_result_json(result),
                }
                messages.append(tool_msg)
                appended.append(tool_msg)
        output: JsonObject = {
            "text": cast(str, appended[-1]["content"]),
            "appended_messages": appended,
            "model_calls": model_calls,
            "tool_calls": tool_calls,
        }
        return finalize_execute_output(output, input_ids)
