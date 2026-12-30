from __future__ import annotations

from typing import cast

from serafima_plugin_api import (
    CallContext,
    ConfigError,
    JsonObject,
    PluginEnv,
    ServiceError,
)
from serafima_plugin_sdk import Caller, ModelClient, ToolsV2Client

from .engine import LangGraphAgentService

PLUGIN_ID = "serafima.agent-langgraph"
_LIMIT_KEYS = ("max_model_calls", "max_tool_calls", "max_output_tokens")


def _positive_int(value: object, key: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ConfigError(f"config.{key} должен быть положительным целым числом")
    return value


def _limits(config: JsonObject) -> dict[str, int]:
    if not isinstance(config, dict):
        raise ConfigError("config должен быть объектом")
    unknown = sorted(set(config) - set(_LIMIT_KEYS))
    if unknown:
        raise ConfigError(f"неизвестные ключи config: {', '.join(unknown)}")
    missing = sorted(set(_LIMIT_KEYS) - set(config))
    if missing:
        raise ConfigError(f"отсутствуют ключи config: {', '.join(missing)}")
    return {key: _positive_int(config[key], key) for key in _LIMIT_KEYS}


def _caller(env: PluginEnv, alias: str) -> Caller:
    async def invoke(payload: JsonObject, context: CallContext | None) -> JsonObject:
        return await env.call(alias, payload, context)

    return invoke


class AgentLangGraphPlugin:
    api_version = "0.1"
    plugin_id = PLUGIN_ID
    requires = {
        "model": "model.complete.v0",
        "tools_list": "tools.list.v2",
        "tools_call": "tools.call.v1",
    }

    def __init__(self, service: LangGraphAgentService) -> None:
        self._service = service
        self.contributions: tuple = ()
        self.provides = {
            "agent.execute.v1": self._execute_v1,
            "agent.checkpoint.run.v1": self._checkpoint_run,
            "agent.checkpoint.resume.v1": self._checkpoint_resume,
            "agent.graph.mermaid.v1": self._mermaid,
        }

    async def open(self) -> None:
        await self._service.open()

    async def close(self) -> None:
        await self._service.close()

    async def _execute_v1(
        self, payload: JsonObject, context: CallContext
    ) -> JsonObject:
        return await self._service.execute_v1(payload, context)

    async def _checkpoint_run(
        self, payload: JsonObject, context: CallContext
    ) -> JsonObject:
        thread_id = payload.get("thread_id")
        if not isinstance(thread_id, str) or not thread_id.strip():
            raise ServiceError(
                "bad_request", "thread_id должен быть непустой строкой", {}
            )
        messages = payload.get("messages")
        if not isinstance(messages, list):
            raise ServiceError("bad_request", "messages должен быть списком", {})
        interrupt_raw = payload.get("interrupt_before_tools", [])
        if not isinstance(interrupt_raw, list) or not all(
            isinstance(x, str) for x in interrupt_raw
        ):
            raise ServiceError(
                "bad_request", "interrupt_before_tools должен быть списком строк", {}
            )
        return await self._service.run_checkpointed(
            messages=cast("list[JsonObject]", messages),
            invocation_context=cast(
                "JsonObject | None", payload.get("invocation_context")
            ),
            thread_id=thread_id,
            interrupt_before_tools=cast("list[str]", interrupt_raw),
            context=context,
        )

    async def _checkpoint_resume(
        self, payload: JsonObject, context: CallContext
    ) -> JsonObject:
        thread_id = payload.get("thread_id")
        decision = payload.get("decision")
        if not isinstance(thread_id, str) or not thread_id.strip():
            raise ServiceError(
                "bad_request", "thread_id должен быть непустой строкой", {}
            )
        if not isinstance(decision, dict):
            raise ServiceError("bad_request", "decision должен быть объектом", {})
        return await self._service.resume(
            thread_id=thread_id,
            decision=cast(JsonObject, decision),
            context=context,
        )

    async def _mermaid(self, payload: JsonObject, context: CallContext) -> JsonObject:
        _ = payload, context
        return {"engine": "langgraph", "mermaid": self._service.mermaid()}


def create(config: JsonObject, env: PluginEnv) -> AgentLangGraphPlugin:
    limits = _limits(config)
    env.state_dir.mkdir(parents=True, exist_ok=True)
    checkpoint_path = str(env.state_dir / "checkpoints.sqlite3")
    service = LangGraphAgentService(
        ModelClient(_caller(env, "model")),
        ToolsV2Client(_caller(env, "tools_list"), _caller(env, "tools_call")),
        limits["max_model_calls"],
        limits["max_tool_calls"],
        limits["max_output_tokens"],
        checkpoint_path,
    )
    return AgentLangGraphPlugin(service)
