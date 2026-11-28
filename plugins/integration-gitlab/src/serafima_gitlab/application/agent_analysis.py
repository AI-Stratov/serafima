"""One-pass agent analysis behind the existing GitLab model port."""

from __future__ import annotations

from typing import cast

from serafima_plugin_api import CallContext, ConfigError, JsonObject
from serafima_plugin_api.context import json_copy
from serafima_plugin_sdk import Caller, validate_execute_input, validate_execute_output


class AgentAnalysisPort:
    def __init__(self, agent: Caller, max_output_tokens: int) -> None:
        if (
            isinstance(max_output_tokens, bool)
            or not isinstance(max_output_tokens, int)
            or max_output_tokens <= 0
        ):
            raise ConfigError(
                "Предел agent analysis должен быть положительным целым числом"
            )
        self._agent = agent
        self._max_output_tokens = max_output_tokens

    async def complete(
        self,
        messages: list[JsonObject],
        tools: list[JsonObject],
        max_output_tokens: int,
        context: CallContext | None = None,
    ) -> JsonObject:
        if (
            tools != []
            or type(max_output_tokens) is not int
            or max_output_tokens != self._max_output_tokens
        ):
            raise ConfigError(
                "Agent analysis требует пустой tools и согласованный output cap"
            )
        payload: JsonObject = {
            "messages": cast(list, messages),
            "max_output_tokens": max_output_tokens,
        }
        validate_execute_input({"messages": payload["messages"]}, "analysis_agent")
        output = await self._agent(json_copy(payload), context)
        validate_execute_output(output, "analysis_agent")
        appended = cast(list[JsonObject], output["appended_messages"])
        if (
            output["model_calls"] != 1
            or output["tool_calls"] != 0
            or len(appended) != 1
            or appended[0]["role"] != "assistant"
            or appended[0]["tool_calls"] != []
        ):
            raise ConfigError(
                "Agent analysis должен завершиться одним model call без tools"
            )
        return {"message": json_copy(appended[0]), "finish_reason": "stop"}
