from __future__ import annotations

from pathlib import Path

import pytest
from serafima_plugin_api import ConfigError

from serafima_model_openai_compat.config import load_credential, parse_config

from conftest import ALIAS

CONFIG = {
    "endpoint_url": "https://gateway.example.invalid/v1/chat/completions",
    "model_alias": ALIAS,
    "credential_env": "SERAFIMA_GLM_TOKEN",
    "ca_file": None,
    "connect_timeout_seconds": 15,
    "read_idle_timeout_seconds": 120,
    "request_deadline_seconds": 300,
    "max_concurrent_requests": 2,
    "max_request_bytes": 900000,
    "max_response_bytes": 4194304,
}


def test_full_config_parses() -> None:
    config = parse_config(CONFIG)
    assert config.endpoint_url == CONFIG["endpoint_url"]
    assert config.model_alias == ALIAS
    assert config.credential_env == "SERAFIMA_GLM_TOKEN"
    assert config.ca_file is None
    assert config.max_request_bytes == 900000
    assert config.max_response_bytes == 4194304
    assert config.stream is True
    assert config.max_retries == 3
    assert config.retry_base_delay_seconds == 0.5

    nonstream = parse_config(
        {
            **CONFIG,
            "request_deadline_seconds": None,
            "stream": False,
            "max_retries": 2,
            "retry_base_delay_seconds": 0.0,
        }
    )
    assert nonstream.request_deadline_seconds is None
    assert nonstream.stream is False
    assert nonstream.max_retries == 2
    assert nonstream.retry_base_delay_seconds == 0.0
    for bad in (
        {"stream": "false"},
        {"max_retries": -1},
        {"max_retries": True},
        {"retry_base_delay_seconds": -0.1},
    ):
        with pytest.raises(ConfigError):
            parse_config({**CONFIG, **bad})


def test_ca_file_absolute_path(tmp_path: Path) -> None:
    ca_path = str((tmp_path / "corp-ca.pem").resolve())
    config = parse_config({**CONFIG, "ca_file": ca_path})
    assert config.ca_file == ca_path
    with pytest.raises(ConfigError):
        parse_config({**CONFIG, "ca_file": "relative/ca.pem"})
    with pytest.raises(ConfigError):
        parse_config({**CONFIG, "ca_file": ""})


def test_endpoint_constraints() -> None:
    good = "https://gw.example.invalid/api/chat/completions"
    assert parse_config({**CONFIG, "endpoint_url": good}).endpoint_url == good
    for bad in (
        "ftp://gw.example.invalid/chat/completions",
        "https://user:secret@gw.example.invalid/chat/completions",
        "https://gw.example.invalid/chat/completions?api-version=1",
        "https://gw.example.invalid/chat/completions#frag",
        "https://gw.example.invalid",
        "gw.example.invalid/chat/completions",
    ):
        with pytest.raises(ConfigError):
            parse_config({**CONFIG, "endpoint_url": bad})


def test_alias_bounds() -> None:
    with pytest.raises(ConfigError):
        parse_config({**CONFIG, "model_alias": ""})
    with pytest.raises(ConfigError):
        parse_config({**CONFIG, "model_alias": "   "})
    with pytest.raises(ConfigError):
        parse_config({**CONFIG, "model_alias": "x" * 129})


def test_credential_env_name_pattern() -> None:
    with pytest.raises(ConfigError):
        parse_config({**CONFIG, "credential_env": "1BAD-NAME"})
    with pytest.raises(ConfigError):
        parse_config({**CONFIG, "credential_env": "x" * 129})


def test_numeric_limits() -> None:
    assert (
        parse_config({**CONFIG, "connect_timeout_seconds": 2.5}).connect_timeout_seconds
        == 2.5
    )
    for key in (
        "connect_timeout_seconds",
        "read_idle_timeout_seconds",
        "request_deadline_seconds",
        "max_concurrent_requests",
        "max_request_bytes",
        "max_response_bytes",
    ):
        with pytest.raises(ConfigError):
            parse_config({**CONFIG, key: True})
        with pytest.raises(ConfigError):
            parse_config({**CONFIG, key: 0})


def test_unknown_and_missing_fields_rejected() -> None:
    with pytest.raises(ConfigError):
        parse_config({**CONFIG, "retry": 3})
    incomplete = dict(CONFIG)
    del incomplete["max_response_bytes"]
    with pytest.raises(ConfigError):
        parse_config(incomplete)


def test_load_credential_value_never_leaks(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SERAFIMA_GLM_TOKEN", "secret-value")
    assert load_credential("SERAFIMA_GLM_TOKEN") == "secret-value"
    monkeypatch.delenv("SERAFIMA_GLM_TOKEN")
    with pytest.raises(ConfigError) as missing:
        load_credential("SERAFIMA_GLM_TOKEN")
    assert "secret-value" not in str(missing.value)
    for bad in (" padded", "padded ", "two\nlines"):
        monkeypatch.setenv("SERAFIMA_GLM_TOKEN", bad)
        with pytest.raises(ConfigError) as exc_info:
            load_credential("SERAFIMA_GLM_TOKEN")
        assert "secret-value" not in str(exc_info.value)
        assert bad not in str(exc_info.value)
    monkeypatch.setenv("SERAFIMA_GLM_TOKEN", "")
    with pytest.raises(ConfigError):
        load_credential("SERAFIMA_GLM_TOKEN")
