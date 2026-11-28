from __future__ import annotations

from serafima_plugin_api import (
    ConfigError,
    JsonObject,
    PluginEnv,
)

from .config import UiTextGatewayConfig, parse_ui_text_config
from .directory import WorkspaceDirectory
from .directory_gateway import DirectoryGatewayPlugin
from .plugin import UiTextOutcomesGatewayPlugin


class WorkspaceGatewayPlugin(DirectoryGatewayPlugin):
    requires = {
        **UiTextOutcomesGatewayPlugin.requires,
        "workspace_directory": "workspace.conversations.v1",
    }

    def __init__(self, config: UiTextGatewayConfig, env: PluginEnv) -> None:
        super().__init__(config, env, WorkspaceDirectory(env))


def create(config: JsonObject, env: PluginEnv) -> WorkspaceGatewayPlugin:
    if not isinstance(config, dict):
        raise ConfigError("config должен быть объектом")
    return WorkspaceGatewayPlugin(parse_ui_text_config(config), env)


def create_cabinet(config: JsonObject, env: PluginEnv) -> UiTextOutcomesGatewayPlugin:
    from .cabinet import CabinetGatewayPlugin
    from .config import parse_ui_text_cabinet_config

    class WorkspaceCabinetGatewayPlugin(WorkspaceGatewayPlugin, CabinetGatewayPlugin):
        pass

    if not isinstance(config, dict):
        raise ConfigError("config должен быть объектом")
    return WorkspaceCabinetGatewayPlugin(parse_ui_text_cabinet_config(config), env)
