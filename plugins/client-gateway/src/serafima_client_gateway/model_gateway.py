"""Opt-in text.v3 gateway for configured Assistant model choices."""

from serafima_plugin_api import ConfigError, JsonObject, PluginEnv

from .available_gateway import read_authority
from .change_gateway import ChangeGatewayPlugin
from .config import parse_ui_text_cabinet_config
from .directory import assistant_provider
from .wire import MODELS_PROTOCOL


class ModelGatewayPlugin(ChangeGatewayPlugin):
    _model_selection = True
    _text_protocol = MODELS_PROTOCOL
    requires = {
        **ChangeGatewayPlugin.requires,
        "assistant_model_submit": "assistant.submit.v2",
    }

    def _prepare(self, environ: dict[str, str], server_id: str, bearer: str) -> None:
        provider = assistant_provider(self._env)
        own = next(
            row
            for row in self._env.composition().to_json()["instances"]
            if row["instance_id"] == self._env.instance_id
        )
        if own["bindings"].get("assistant_model_submit") != provider:
            raise ConfigError("Выбор модели относится к другому ассистенту")
        super()._prepare(environ, server_id, bearer)


def create(config: JsonObject, env: PluginEnv) -> ModelGatewayPlugin:
    plain, authority = read_authority(config, env)
    return ModelGatewayPlugin(parse_ui_text_cabinet_config(plain), env, authority)
