from __future__ import annotations

from collections.abc import Awaitable, Callable

from serafima_plugin_api import JsonObject, PluginEnv
from serafima_plugin_sdk import load_contributions

from .mcp_adapter import parse_mcp_servers
from .services import RouterServices, parse_providers

CloseHook = Callable[[], Awaitable[None]]


class ToolsRouterPlugin:
    api_version = "0.1"
    plugin_id = "tools.router"

    def __init__(
        self,
        services: RouterServices,
        contributions: tuple,
        *,
        close_hook: CloseHook | None = None,
    ) -> None:
        self.requires = services.requires
        self.provides = {
            "tools.list.v2": services.list,
            "tools.call.v1": services.call,
        }
        self.contributions = contributions
        self._close_hook = close_hook

    async def open(self) -> None:
        return None

    async def close(self) -> None:
        if self._close_hook is not None:
            await self._close_hook()


def create(config: JsonObject, env: PluginEnv) -> ToolsRouterPlugin:
    providers = parse_providers(config)
    mcp_specs = parse_mcp_servers(config.get("mcp_servers"))
    services = RouterServices(providers, env, mcp_servers=mcp_specs)
    return ToolsRouterPlugin(
        services,
        load_contributions(
            "serafima_tools_router",
            "resources/contributions.toml",
            owner=env.artifact,
        ),
        close_hook=services.close,
    )
