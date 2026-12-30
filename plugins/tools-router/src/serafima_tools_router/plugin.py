from __future__ import annotations

from collections.abc import Awaitable, Callable
import re
from typing import cast

from serafima_plugin_api import ConfigError, JsonObject, PluginEnv
from serafima_plugin_sdk import load_contributions

from .services import RouterServices

_ALIAS = re.compile(r"[a-z][a-z0-9_]*\Z")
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
            "tools.list.v1": services.list,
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
    if not isinstance(config, dict) or set(config) != {"providers"}:
        raise ConfigError("config должен содержать только providers")
    providers = config["providers"]
    if (
        not isinstance(providers, list)
        or not providers
        or any(
            not isinstance(alias, str) or not _ALIAS.fullmatch(alias)
            for alias in providers
        )
        or len(set(providers)) != len(providers)
    ):
        raise ConfigError(
            "providers должен содержать разные непустые aliases [a-z][a-z0-9_]*"
        )
    return ToolsRouterPlugin(
        RouterServices(tuple(cast(list[str], providers)), env),
        load_contributions(
            "serafima_tools_router",
            "resources/contributions.toml",
            owner=env.artifact,
        ),
    )
