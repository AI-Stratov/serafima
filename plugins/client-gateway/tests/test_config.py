import pytest

from serafima_client_gateway.config import parse_config, read_secret_env
from serafima_plugin_api import ConfigError

from harness_env import BEARER_ENV, CERT_ENV, KEY_ENV


def valid_config() -> dict:
    return {
        "server_id": "gw-test",
        "conversations": [
            {"conversation_id": "c1", "title": "Основной"},
            {"conversation_id": "c2", "title": "Второй"},
        ],
        "default_conversation_id": "c1",
        "bind_host": "127.0.0.1",
        "port": 0,
        "bearer_env": BEARER_ENV,
        "cert_env": CERT_ENV,
        "key_env": KEY_ENV,
    }


def test_valid_config_roundtrip():
    config = parse_config(valid_config())
    assert config.server_id == "gw-test"
    assert [item.conversation_id for item in config.conversations] == ["c1", "c2"]
    assert config.conversation_ids == frozenset({"c1", "c2"})
    assert config.port == 0


@pytest.mark.parametrize(
    "mutation",
    [
        lambda c: c.update(extra=1),
        lambda c: c.pop("port"),
        lambda c: c.pop("bind_host"),
        lambda c: c.update(server_id=""),
        lambda c: c.update(server_id="GW"),
        lambda c: c.update(server_id="x" * 65),
        lambda c: c.update(conversations=[]),
        lambda c: c.update(conversations="c1"),
        lambda c: c.update(
            conversations=[{"conversation_id": "c1", "title": "A", "extra": 1}]
        ),
        lambda c: c.update(
            conversations=[
                {"conversation_id": "c1", "title": "A"},
                {"conversation_id": "c1", "title": "B"},
            ]
        ),
        lambda c: c.update(default_conversation_id="c9"),
        lambda c: c.update(bind_host="localhost"),
        lambda c: c.update(port=True),
        lambda c: c.update(port=-1),
        lambda c: c.update(port=65536),
        lambda c: c.update(port="8080"),
        lambda c: c.update(port=0.5),
        lambda c: c.update(bearer_env=""),
        lambda c: c.update(cert_env=None),
    ],
)
def test_invalid_config_raises(mutation):
    config = valid_config()
    mutation(config)
    with pytest.raises(ConfigError):
        parse_config(config)


@pytest.mark.parametrize(
    "host", ["127.0.0.1", "192.168.50.21", "10.20.30.40", "0.0.0.0"]
)
def test_explicit_ipv4_bind_is_accepted(host):
    config = valid_config()
    config.update(bind_host=host, port=8787)
    parsed = parse_config(config)
    assert parsed.bind_host == host and parsed.port == 8787
    assert (parsed.bearer_env, parsed.cert_env, parsed.key_env) == (
        BEARER_ENV,
        CERT_ENV,
        KEY_ENV,
    )


@pytest.mark.parametrize(
    "host",
    [
        None,
        True,
        127001,
        "",
        " ",
        "localhost",
        "::1",
        "[::1]",
        "https://127.0.0.1",
        "127.0.0.1:8787",
        "127.1",
        "256.0.0.1",
        "127.00.0.1",
        " 127.0.0.1",
        "127.0.0.1 ",
        "127.0.0.1\n",
    ],
)
def test_malformed_or_non_ipv4_bind_is_rejected(host):
    config = valid_config()
    config["bind_host"] = host
    with pytest.raises(ConfigError):
        parse_config(config)


def test_port_boundaries_accepted():
    for port in (0, 8080, 65535):
        config = valid_config()
        config["port"] = port
        assert parse_config(config).port == port


def test_read_secret_env_missing_lists_names(monkeypatch):
    monkeypatch.delenv(BEARER_ENV, raising=False)
    monkeypatch.delenv(CERT_ENV, raising=False)
    monkeypatch.delenv(KEY_ENV, raising=False)
    with pytest.raises(ConfigError) as exc:
        read_secret_env(parse_config(valid_config()), dict())
    assert BEARER_ENV in str(exc.value)
    assert CERT_ENV in str(exc.value)
    assert "preflight-test-token" not in str(exc.value)


def test_read_secret_env_returns_values(monkeypatch):
    import os

    monkeypatch.setenv(BEARER_ENV, "secret-token")
    monkeypatch.setenv(CERT_ENV, "/certs/x.crt")
    monkeypatch.setenv(KEY_ENV, "/certs/x.key")
    bearer, cert, key = read_secret_env(parse_config(valid_config()), dict(os.environ))
    assert (bearer, cert, key) == ("secret-token", "/certs/x.crt", "/certs/x.key")
