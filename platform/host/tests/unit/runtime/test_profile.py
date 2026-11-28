import pytest
from serafima_plugin_api import ConfigError

from infrastructure.runtime.profile import parse_profile
from tests.unit.runtime.conftest import plugin_table, profile_toml

GOOD = plugin_table("alpha", "k3fix-installed", "k3fix_installed.plugin:create")


def parse(tmp_path, text: str):
    file = tmp_path / "profile.toml"
    file.write_text(text, encoding="utf-8")
    return parse_profile(file)


def test_valid_profile_defaults_and_order(tmp_path):
    profile = parse(
        tmp_path,
        profile_toml(
            plugin_table("alpha", "k3fix-installed", "k3fix_installed.plugin:create"),
            plugin_table(
                "beta",
                "k3fix-editable",
                "k3fix_editable.plugin:create",
                config="{requires_dep = true}",
                bindings="{dep = 'alpha'}",
            ),
        ),
    )
    assert [spec.id for spec in profile.plugins] == ["alpha", "beta"]
    assert profile.host.grace_seconds == 30.0
    assert profile.host.cancel_seconds == 5.0
    assert profile.host.close_seconds == 5.0
    assert profile.plugins[1].bindings == {"dep": "alpha"}
    assert profile.entry_plugin is None


def test_host_overrides_and_entry_pair(tmp_path):
    profile = parse(
        tmp_path,
        profile_toml(
            GOOD,
            host="[host]\ngrace_seconds = 0\ncancel_seconds = 0.5\nclose_seconds = 1\n",
            entry="entry_plugin = 'alpha'\nentry_contract = 'fixture.echo.v0'\n",
        ),
    )
    assert profile.host.grace_seconds == 0.0
    assert profile.host.cancel_seconds == 0.5
    assert profile.host.close_seconds == 1.0
    assert profile.entry_plugin == "alpha"
    assert profile.entry_contract == "fixture.echo.v0"


@pytest.mark.parametrize(
    "text",
    [
        "",
        "profile_version = 2\n",
        "profile_version = true\n",
        "profile_version = '1'\n",
        "profile_version = 1\nunknown = 1\n",
        "profile_version = 1\nentry_plugin = 'alpha'\n",
        profile_toml(GOOD, entry="entry_plugin = 'missing'\nentry_contract = 'x'\n"),
    ],
)
def test_top_level_rejections(tmp_path, text):
    with pytest.raises(ConfigError):
        parse(tmp_path, text)


@pytest.mark.parametrize(
    "host",
    [
        "[host]\nunknown = 1\n",
        "[host]\ngrace_seconds = true\n",
        "[host]\ncancel_seconds = 0\n",
        "[host]\ngrace_seconds = -1\n",
        "[host]\nclose_seconds = nan\n",
        "[host]\ngrace_seconds = '30'\n",
    ],
)
def test_host_rejections(tmp_path, host):
    with pytest.raises(ConfigError):
        parse(tmp_path, profile_toml(GOOD, host=host))


def _plugin(**overrides: str) -> str:
    values = {
        "plugin_id": "alpha",
        "distribution": "k3fix-installed",
        "factory": "k3fix_installed.plugin:create",
        "config": "{}",
        "bindings": "{}",
    }
    values.update(overrides)
    return plugin_table(**values)


@pytest.mark.parametrize(
    "plugin",
    [
        _plugin(plugin_id="Alpha"),
        _plugin(plugin_id="1abc"),
        _plugin(plugin_id="a" * 65),
        _plugin(plugin_id=""),
        _plugin(distribution="K3fix"),
        _plugin(distribution="k3fix_installed"),
        _plugin(factory="k3fix_installed.plugin"),
        _plugin(factory="k3fix_installed.plugin:create:extra"),
        _plugin(factory="k3fix_installed.plugin:create()"),
        _plugin(factory=":create"),
        _plugin(factory="import:create"),
        _plugin(config="[]"),
        _plugin(config="{created = 2026-01-01}"),
        _plugin(bindings="[]"),
        _plugin(bindings="{dep = 1}"),
        _plugin(bindings="{dep = 'missing'}"),
    ],
)
def test_plugin_rejections(tmp_path, plugin):
    with pytest.raises(ConfigError):
        parse(tmp_path, profile_toml(plugin))


def test_missing_plugin_field(tmp_path):
    text = (
        "profile_version = 1\n\n"
        "[[plugins]]\n"
        "id = 'alpha'\n"
        "distribution = 'k3fix-installed'\n"
        "factory = 'k3fix_installed.plugin:create'\n"
        "config = {}\n"
    )
    with pytest.raises(ConfigError):
        parse(tmp_path, text)


def test_unknown_plugin_field(tmp_path):
    text = (
        "profile_version = 1\n\n"
        "[[plugins]]\n"
        "id = 'alpha'\n"
        "distribution = 'k3fix-installed'\n"
        "factory = 'k3fix_installed.plugin:create'\n"
        "config = {}\n"
        "bindings = {}\n"
        "extra = 1\n"
    )
    with pytest.raises(ConfigError):
        parse(tmp_path, text)


def test_duplicate_plugin_id(tmp_path):
    with pytest.raises(ConfigError):
        parse(tmp_path, profile_toml(GOOD, GOOD))


def test_profile_json_roundtrip(tmp_path):
    profile = parse(
        tmp_path,
        profile_toml(
            plugin_table("alpha", "k3fix-installed", "k3fix_installed.plugin:create"),
            host="[host]\ncancel_seconds = 2\n",
        ),
    )
    data = profile.to_json()
    assert data["profile_version"] == 1
    assert data["host"] == {
        "grace_seconds": 30.0,
        "cancel_seconds": 2.0,
        "close_seconds": 5.0,
    }
    assert data["plugins"][0]["id"] == "alpha"
    assert "entry_plugin" not in data


def test_failure_areas_accepts_multiple_areas(tmp_path):
    from infrastructure.runtime.profile import build_profile

    raw = {
        "profile_version": 1,
        "plugins": [
            {
                "id": name,
                "distribution": "k3fix-installed",
                "factory": "k3fix_installed.plugin:create",
                "config": {},
                "bindings": {},
            }
            for name in ("core", "jira", "confluence")
        ],
        "failure_areas": {
            "primary_area_id": "core",
            "areas": [
                {
                    "area_id": "core",
                    "instance_ids": ["core"],
                    "critical_instance_ids": ["core"],
                },
                {
                    "area_id": "jira",
                    "instance_ids": ["jira"],
                    "critical_instance_ids": ["jira"],
                },
                {
                    "area_id": "confluence",
                    "instance_ids": ["confluence"],
                    "critical_instance_ids": ["confluence"],
                },
            ],
        },
    }
    parsed = build_profile(raw)
    assert parsed.failure_areas is not None
    assert [area.area_id for area in parsed.failure_areas.areas] == [
        "core",
        "jira",
        "confluence",
    ]
    with pytest.raises(ConfigError):
        build_profile(
            {**raw, "failure_areas": {"primary_area_id": "core", "areas": []}}
        )
