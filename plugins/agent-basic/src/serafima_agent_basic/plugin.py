from __future__ import annotations

from serafima_plugin_api import ConfigError, JsonObject, PluginEnv
from serafima_plugin_api.context import CallContext
from serafima_plugin_sdk import (
    Caller,
    ModelClient,
    ToolsClient,
    ToolsV1Client,
    ToolsV2Client,
)

from .execution import (
    AvailableExecutionService,
    ContextExecutionService,
    ExecutionService,
)

PLUGIN_ID = "serafima.agent-basic"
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


def create(config: JsonObject, env: PluginEnv) -> "AgentBasicPlugin":
    limits = _limits(config)
    service = ExecutionService(
        ModelClient(_caller(env, "model")),
        ToolsClient(_caller(env, "tools_list"), _caller(env, "tools_call")),
        limits["max_model_calls"],
        limits["max_tool_calls"],
        limits["max_output_tokens"],
    )
    return AgentBasicPlugin(service)


def create_with_context(
    config: JsonObject, env: PluginEnv
) -> "AgentBasicContextPlugin":
    limits = _limits(config)
    service = ContextExecutionService(
        ModelClient(_caller(env, "model")),
        ToolsV1Client(_caller(env, "tools_list"), _caller(env, "tools_call")),
        limits["max_model_calls"],
        limits["max_tool_calls"],
        limits["max_output_tokens"],
    )
    return AgentBasicContextPlugin(service)


class AgentBasicPlugin:
    api_version = "0.1"
    plugin_id = PLUGIN_ID
    requires = {
        "model": "model.complete.v0",
        "tools_list": "tools.list.v0",
        "tools_call": "tools.call.v0",
    }

    def __init__(self, service: ExecutionService) -> None:
        self.provides = {"agent.execute.v0": service}
        self.contributions: tuple = ()

    async def open(self) -> None:
        return None

    async def close(self) -> None:
        return None


class AgentBasicContextPlugin:
    api_version = "0.1"
    plugin_id = PLUGIN_ID
    requires = {
        "model": "model.complete.v0",
        "tools_list": "tools.list.v1",
        "tools_call": "tools.call.v1",
    }

    def __init__(self, service: ContextExecutionService) -> None:
        self.provides = {"agent.execute.v1": service}
        self.contributions: tuple = ()

    async def open(self) -> None:
        return None

    async def close(self) -> None:
        return None


def create_available(config: JsonObject, env: PluginEnv) -> AgentBasicContextPlugin:
    limits = _limits(config)
    service = AvailableExecutionService(
        ModelClient(_caller(env, "model")),
        ToolsV2Client(_caller(env, "tools_list"), _caller(env, "tools_call")),
        limits["max_model_calls"],
        limits["max_tool_calls"],
        limits["max_output_tokens"],
    )
    plugin = AgentBasicContextPlugin(service)
    plugin.requires = {**plugin.requires, "tools_list": "tools.list.v2"}
    return plugin
