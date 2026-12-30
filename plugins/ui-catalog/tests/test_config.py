import pytest
from serafima_plugin_api import ConfigError

from harness_env import build


def test_config_parse() -> None:
    from serafima_ui_catalog.plugin import _parse_config

    full = _parse_config({"instance_ids": ["a", "b"]})
    assert full.instance_ids == ("a", "b")
    assert full.discover_connections is False
    assert _parse_config({"instance_ids": []}).instance_ids == ()
    assert (
        _parse_config(
            {"instance_ids": [], "discover_connections": True}
        ).discover_connections
        is True
    )
    with pytest.raises(ConfigError, match="логическим значением"):
        _parse_config({"instance_ids": [], "discover_connections": 1})
    with pytest.raises(ConfigError, match="повторяются"):
        _parse_config({"instance_ids": ["a", "a"]})
    with pytest.raises(ConfigError, match="неизвестные поля config"):
        _parse_config({"instance_ids": [], "x": 1})
    with pytest.raises(ConfigError, match="массивом непустых строк"):
        _parse_config({"instance_ids": [""]})
    with pytest.raises(ConfigError, match="массивом непустых строк"):
        _parse_config({"instance_ids": "a"})
    with pytest.raises(ConfigError, match="должен быть объектом"):
        _parse_config("x")  # type: ignore[arg-type]


def test_factory_declares_services_and_docs(tmp_path) -> None:
    plugin, _ = build(tmp_path, foreign=False)
    assert plugin.plugin_id == "serafima.ui-catalog"
    assert set(plugin.provides) == {
        "ui.catalog.read.v1",
        "ui.catalog.query.v1",
        "ui.catalog.command.v1",
        "ui.catalog.docs_read.v1",
        "ui.settings.schema.v1",
    }
    assert plugin.contributions
    assert plugin.contributions[0].kind == "self.docs"
    assert plugin.contributions[0].resources


def test_missing_instance_ids_reports_config_error() -> None:
    from serafima_ui_catalog.plugin import _parse_config

    with pytest.raises(ConfigError, match="отсутствует поле instance_ids"):
        _parse_config({})
