"""Opt-in text.v2 gateway for same-owner Assistant get/history V4."""

from serafima_plugin_api import JsonObject, PluginEnv

from .available_gateway import AvailableGatewayPlugin, read_authority
from .config import parse_ui_text_cabinet_config


class ChangeGatewayPlugin(AvailableGatewayPlugin):
    _change_outcomes = True
    requires = {
        **AvailableGatewayPlugin.requires,
        "assistant_get": "assistant.get.v4",
        "assistant_history": "assistant.history.v4",
    }


def create(config: JsonObject, env: PluginEnv) -> ChangeGatewayPlugin:
    plain, authority = read_authority(config, env)
    return ChangeGatewayPlugin(parse_ui_text_cabinet_config(plain), env, authority)
