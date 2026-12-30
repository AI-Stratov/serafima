from __future__ import annotations

from serafima_plugin_api import JsonObject, PluginEnv
from serafima_plugin_sdk import ModelClient, ToolsV2Client
from serafima_plugin_sdk.agent_runtime import parse_agent_limits
from serafima_plugin_sdk.bindings import bind_caller

from .execution import AvailableExecutionService

PLUGIN_ID = "serafima.agent-basic"


class AgentBasicContextPlugin:
    api_version = "0.1"
    plugin_id = PLUGIN_ID
    requires = {
        "model": "model.complete.v0",
        "tools_list": "tools.list.v2",
        "tools_call": "tools.call.v1",
    }

    def __init__(self, service: AvailableExecutionService) -> None:
        self.provides = {"agent.execute.v1": service}
        self.contributions: tuple = ()

    async def open(self) -> None:
        return None

    async def close(self) -> None:
        return None


def create_available(config: JsonObject, env: PluginEnv) -> AgentBasicContextPlugin:
    limits = parse_agent_limits(config)
    service = AvailableExecutionService(
        ModelClient(bind_caller(env, "model")),
        ToolsV2Client(bind_caller(env, "tools_list"), bind_caller(env, "tools_call")),
        limits["max_model_calls"],
        limits["max_tool_calls"],
        limits["max_output_tokens"],
    )
    return AgentBasicContextPlugin(service)
