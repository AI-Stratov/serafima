import os

import pytest

from serafima_plugin_api import ConfigError

from serafima_client_gateway.config import (
    GatewayConfig,
    parse_ui_config,
    parse_ui_text_config,
    read_server_id,
)
from serafima_client_gateway.ui_wire import build_ui_hello, d_hello

from harness_env import make_ui_text_config


def ui_config_raw() -> dict:
    return {
        "server_id_env": "SERAFIMA_UI_SERVER_ID",
        "bind_host": "127.0.0.1",
        "port": 8123,
        "bearer_env": "B",
        "cert_env": "C",
        "key_env": "K",
    }


def ui_text_config_raw() -> dict:
    return {
        **ui_config_raw(),
        "conversations": [{"conversation_id": "c1", "title": "Основной"}],
        "default_conversation_id": "c1",
    }


def test_parse_ui_config_fields():
    parsed = parse_ui_config(ui_config_raw())
    assert parsed.server_id_env == "SERAFIMA_UI_SERVER_ID"
    assert parsed.bind_host == "127.0.0.1"
    assert parsed.port == 8123
    assert (parsed.bearer_env, parsed.cert_env, parsed.key_env) == ("B", "C", "K")


@pytest.mark.parametrize(
    "over",
    [
        {"server_id": "gw"},
        {"conversations": []},
        {"extra": 1},
    ],
)
def test_parse_ui_config_rejects_unknown_keys(over):
    with pytest.raises(ConfigError):
        parse_ui_config({**ui_config_raw(), **over})


@pytest.mark.parametrize(
    "over",
    [
        {"port": True},
        {"port": 65536},
        {"port": -1},
        {"port": 1.5},
        {"bind_host": "localhost"},
        {"bind_host": "::1"},
        {"server_id_env": ""},
        {"bearer_env": ""},
    ],
)
def test_parse_ui_config_rejects_bad_values(over):
    with pytest.raises(ConfigError):
        parse_ui_config({**ui_config_raw(), **over})


@pytest.mark.parametrize(
    "parser,raw",
    [(parse_ui_config, ui_config_raw), (parse_ui_text_config, ui_text_config_raw)],
)
@pytest.mark.parametrize("host", ["127.0.0.1", "192.168.50.21", "0.0.0.0"])
def test_ui_explicit_ipv4_bind(parser, raw, host):
    config = raw()
    config.update(bind_host=host, port=8787)
    parsed = parser(config)
    assert parsed.bind_host == host and parsed.port == 8787
    config.pop("bind_host")
    with pytest.raises(ConfigError):
        parser(config)


def test_parse_ui_text_config_fields():
    parsed = parse_ui_text_config(ui_text_config_raw())
    assert parsed.default_conversation_id == "c1"
    assert [item.conversation_id for item in parsed.conversations] == ["c1"]
    assert parsed.port == 8123


@pytest.mark.parametrize(
    "over",
    [
        {"default_conversation_id": "nope"},
        {"conversations": []},
        {
            "conversations": [
                {"conversation_id": "c1", "title": "a"},
                {"conversation_id": "c1", "title": "b"},
            ]
        },
        {"conversations": [{"conversation_id": "c1"}]},
    ],
)
def test_parse_ui_text_config_rejects(over):
    with pytest.raises(ConfigError):
        parse_ui_text_config({**ui_text_config_raw(), **over})


def test_parse_ui_text_rejects_base_keys_only():
    with pytest.raises(ConfigError):
        parse_ui_text_config(ui_config_raw())


def test_read_server_id_from_env(monkeypatch):
    config = parse_ui_config(ui_config_raw())
    monkeypatch.setenv("SERAFIMA_UI_SERVER_ID", "ui-gw-1")
    assert read_server_id(config, dict(os.environ)) == "ui-gw-1"
    monkeypatch.setenv("SERAFIMA_UI_SERVER_ID", "GW")
    with pytest.raises(ConfigError):
        read_server_id(config, dict(os.environ))
    monkeypatch.delenv("SERAFIMA_UI_SERVER_ID")
    with pytest.raises(ConfigError):
        read_server_id(config, dict(os.environ))


def test_build_ui_hello_ui_only():
    hello = build_ui_hello("ui-gw-1", None)
    assert hello == {
        "type": "hello",
        "protocol": "serafima.ui.v1",
        "server_id": "ui-gw-1",
        "features": ["catalog.v1", "settings.schema.v1"],
        "text_hello": None,
    }


def test_build_ui_hello_text_pair():
    text_config = make_ui_text_config()
    d_config = GatewayConfig(
        server_id="ui-gw-1",
        conversations=text_config.conversations,
        default_conversation_id=text_config.default_conversation_id,
        bind_host=text_config.bind_host,
        port=text_config.port,
        bearer_env=text_config.bearer_env,
        cert_env=text_config.cert_env,
        key_env=text_config.key_env,
    )
    hello = build_ui_hello("ui-gw-1", d_hello(d_config))
    assert hello["features"] == ["catalog.v1", "settings.schema.v1", "text.v1"]
    assert hello["text_hello"] == {
        "type": "hello",
        "protocol": "serafima.text.v1",
        "server_id": "ui-gw-1",
        "conversations": [
            {"conversation_id": "c1", "title": "Основной"},
            {"conversation_id": "c2", "title": "Второй"},
        ],
        "default_conversation_id": "c1",
    }


def test_build_ui_hello_rejects_pair_mismatch():
    with pytest.raises(ConfigError):
        build_ui_hello(
            "ui-gw-1",
            {
                "type": "hello",
                "protocol": "serafima.text.v1",
                "server_id": "other",
                "conversations": [{"conversation_id": "c1", "title": "x"}],
                "default_conversation_id": "c1",
            },
        )
