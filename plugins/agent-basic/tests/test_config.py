import pytest
from serafima_plugin_api import ConfigError

from serafima_agent_basic.plugin import create_available


class Env:
    async def call(self, alias, payload, context=None):
        raise AssertionError("фабрика не вызывает сервисы")


BASE = {"max_model_calls": 1, "max_tool_calls": 1, "max_output_tokens": 1}


@pytest.mark.parametrize(
    "config",
    [
        {},
        {**BASE, "max_model_calls": True},
        {**BASE, "max_tool_calls": 0},
        {**BASE, "max_output_tokens": "512"},
        {**BASE, "delegation": "on"},
    ],
)
def test_config_is_strict(config):
    with pytest.raises(ConfigError):
        create_available(config, Env())
