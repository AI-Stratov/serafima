"""Headless benchmark composition profile without WSS gateway or ANTI-CODING blocks."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from copy import deepcopy
from typing import Literal

from serafima_plugin_api import ConfigError, JsonObject

from composition._types import Provider, entry

BENCHMARK_SYSTEM_PROMPT = (
    "You are an autonomous execution agent. Complete the task accurately and concisely "
    "using the available tools when needed.\n"
    "Verify outcomes directly in files or tool outputs before claiming completion.\n"
    "If a mutating tool returns ambiguous_execution_timeout, do not blindly retry it; "
    "perform read-back verification first."
)

DEFAULT_BENCHMARK_AGENT_LIMITS: dict[str, int] = {
    "max_model_calls": 120,
    "max_tool_calls": 180,
    "max_output_tokens": 32768,
}


def build_benchmark_profile(
    *,
    model: Provider,
    mcp_servers: Sequence[JsonObject],
    agent_engine: Literal["basic", "langgraph"] = "langgraph",
    agent_limits: Mapping[str, int] | None = None,
    include_memory: bool = False,
    memory_engine_config: Mapping[str, object] | None = None,
    gate_mode: Literal["intent_ledger", "taint_only", "off"] = "intent_ledger",
    idempotency_guard: bool = True,
    microcompact: bool = True,
    offload_dir: str | None = None,
) -> JsonObject:
    if agent_engine not in ("basic", "langgraph"):
        raise ConfigError("agent_engine должен быть basic или langgraph")
    if not mcp_servers and not include_memory:
        raise ConfigError(
            "benchmark profile требует хотя бы один MCP-сервер или include_memory=True"
        )

    resolved_limits = dict(agent_limits or DEFAULT_BENCHMARK_AGENT_LIMITS)
    plugins: list[JsonObject] = [entry("model", model)]

    router_providers: list[JsonObject] = []
    router_wiring: dict[str, str] = {}
    if include_memory:
        plugins.extend(
            [
                entry(
                    "memory_ledger",
                    Provider(
                        "serafima-memory-ledger",
                        "serafima_memory_ledger.plugin:create",
                        {},
                    ),
                ),
                entry(
                    "memory_engine",
                    Provider(
                        "serafima-memory-engine-fts",
                        "serafima_memory_engine_fts.plugin:create",
                        dict(memory_engine_config or {}),
                    ),
                    {
                        "ledger_read_batch": "memory_ledger",
                        "ledger_cursor_get": "memory_ledger",
                        "ledger_cursor_update": "memory_ledger",
                        "ledger_revoke": "memory_ledger",
                        "ledger_redact": "memory_ledger",
                    },
                ),
            ]
        )
        router_providers.append(
            {
                "alias": "memory_engine",
                "optional": True,
                "tool_names": ["memory_query", "memory_inspect_entity"],
            }
        )
        router_wiring.update(
            {
                "memory_engine_list": "memory_engine",
                "memory_engine_call": "memory_engine",
            }
        )

    router_config: JsonObject = {
        "providers": router_providers,
        "mcp_servers": [dict(row) for row in mcp_servers],
        "gate_mode": gate_mode,
        "idempotency_guard": idempotency_guard,
        "microcompact": microcompact,
    }
    if offload_dir is not None:
        router_config["offload_dir"] = offload_dir

    plugins.extend(
        [
            entry(
                "tools_router",
                Provider(
                    "serafima-tools-router",
                    "serafima_tools_router.plugin:create",
                    router_config,
                ),
                router_wiring,
            ),
            entry(
                "agent",
                (
                    Provider(
                        "serafima-agent-langgraph",
                        "serafima_agent_langgraph.plugin:create",
                        resolved_limits,
                    )
                    if agent_engine == "langgraph"
                    else Provider(
                        "serafima-agent-basic",
                        "serafima_agent_basic.plugin:create_available",
                        resolved_limits,
                    )
                ),
                {
                    "model": "model",
                    "tools_list": "tools_router",
                    "tools_call": "tools_router",
                },
            ),
        ]
    )

    return {
        "profile_version": 1,
        "plugins": deepcopy(plugins),
    }
