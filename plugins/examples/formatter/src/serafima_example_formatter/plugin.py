from __future__ import annotations

from serafima_plugin_api import ConfigError, JsonObject, PluginEnv
from serafima_plugin_sdk import load_ui_package

from .services import FormatterServices
from .settings import SettingsService
from .storage import Storage

PLUGIN_ID = "example.text.formatter"
_PACKAGE = "serafima_example_formatter"
_MANIFEST = "resources/contributions.toml"


def create(config: JsonObject, env: PluginEnv) -> "FormatterPlugin":
    if not isinstance(config, dict):
        raise ConfigError("config должен быть объектом")
    unknown = sorted(map(str, config))
    if unknown:
        raise ConfigError(f"неизвестные ключи config: {', '.join(unknown)}")
    storage = Storage(env.state_dir)
    return FormatterPlugin(
        storage,
        FormatterServices(storage),
        SettingsService(storage, env.instance_id),
        load_ui_package(_PACKAGE, _MANIFEST, owner=env.artifact),
    )


class FormatterPlugin:
    api_version = "0.1"
    plugin_id = PLUGIN_ID
    requires: dict[str, str] = {}

    def __init__(
        self,
        storage: Storage,
        services: FormatterServices,
        settings: SettingsService,
        contributions: tuple,
    ) -> None:
        self._storage = storage
        self.provides = {
            "example.formatter.format.v0": services.format,
            "example.formatter.settings.read.v0": services.settings_read,
            "example.formatter.requests.read.v0": services.requests_read,
            "example.formatter.settings.set_case.v0": settings.set_case,
            "example.formatter.settings.history.v0": settings.history,
            "example.formatter.ui.history.v0": settings.ui_history,
        }
        self.contributions = contributions

    async def open(self) -> None:
        self._storage.open()

    async def close(self) -> None:
        self._storage.close()
