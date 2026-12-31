"""Tests for typed pydantic-settings loader in product/settings.py."""

from __future__ import annotations

import pytest
from serafima_plugin_api import ConfigError

from settings import load_settings


def test_settings_defaults_and_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in (
        "SERAFIMA_MODEL_ENDPOINT_URL",
        "SERAFIMA_MODEL_BASE_URL",
        "OPENAI_BASE_URL",
        "SERAFIMA_MODEL_NAME",
        "SERAFIMA_MODEL_ALIAS",
        "OPENAI_MODEL",
        "SERAFIMA_AGENT_ENGINE",
        "SERAFIMA_GATEWAY_PORT",
        "SERAFIMA_GATEWAY_BIND_HOST",
        "SERAFIMA_MCP_SERVERS_JSON",
    ):
        monkeypatch.delenv(key, raising=False)

    s = load_settings()
    assert s.agent_engine == "langgraph"
    assert s.gateway_bind_host == "127.0.0.1"
    assert s.gateway_port == 8787
    assert s.model_request_deadline_seconds == 900.0
    assert s.resolve_model_alias() == "local-model"
    assert s.parse_mcp_servers() is None
    with pytest.raises(ConfigError, match="SERAFIMA_MODEL_ENDPOINT_URL"):
        s.resolve_model_endpoint()

    monkeypatch.setenv("SERAFIMA_MODEL_REQUEST_DEADLINE_SECONDS", "none")
    assert load_settings().model_request_deadline_seconds is None


def test_settings_openai_fallbacks_and_validation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("SERAFIMA_MODEL_ENDPOINT_URL", raising=False)
    monkeypatch.delenv("SERAFIMA_MODEL_BASE_URL", raising=False)
    monkeypatch.setenv("OPENAI_BASE_URL", "http://127.0.0.1:11434/v1")
    monkeypatch.setenv("OPENAI_MODEL", "qwen2.5:7b")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.delenv("SERAFIMA_MODEL_API_KEY", raising=False)
    monkeypatch.delenv("SERAFIMA_MODEL_CREDENTIAL_ENV", raising=False)
    monkeypatch.setenv("SERAFIMA_AGENT_ENGINE", "basic")
    monkeypatch.setenv(
        "SERAFIMA_MCP_SERVERS_JSON",
        '[{"alias":"demo","transport":"http","url":"http://127.0.0.1:9000/mcp"}]',
    )

    s = load_settings()
    assert s.resolve_model_endpoint() == "http://127.0.0.1:11434/v1"
    assert s.resolve_model_alias() == "qwen2.5:7b"
    assert s.resolve_credential_env() == "OPENAI_API_KEY"
    assert s.agent_engine == "basic"
    assert s.parse_mcp_servers() == [
        {"alias": "demo", "transport": "http", "url": "http://127.0.0.1:9000/mcp"}
    ]

    monkeypatch.setenv("SERAFIMA_GATEWAY_PORT", "99999")
    with pytest.raises(ConfigError):
        load_settings()

    monkeypatch.setenv("SERAFIMA_GATEWAY_PORT", "8787")
    monkeypatch.setenv("SERAFIMA_AGENT_ENGINE", "unknown")
    with pytest.raises(ConfigError):
        load_settings()

    monkeypatch.setenv("SERAFIMA_AGENT_ENGINE", "langgraph")
    monkeypatch.setenv("SERAFIMA_MCP_SERVERS_JSON", "{not-json")
    with pytest.raises(ConfigError):
        load_settings().parse_mcp_servers()


def test_settings_blank_alias_fallthrough_and_secret_files(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    monkeypatch.setenv("SERAFIMA_MODEL_ENDPOINT_URL", "   ")
    monkeypatch.setenv("SERAFIMA_MODEL_BASE_URL", "http://localhost:11434/v1")
    monkeypatch.setenv("SERAFIMA_MODEL_NAME", "")
    monkeypatch.setenv("SERAFIMA_MODEL_ALIAS", "qwen-local")
    monkeypatch.setenv("SERAFIMA_AGENT_ENGINE", " BASIC ")
    monkeypatch.setenv("SERAFIMA_GATEWAY_PORT", "")

    s = load_settings()
    assert s.resolve_model_endpoint() == "http://localhost:11434/v1"
    assert s.resolve_model_alias() == "qwen-local"
    assert s.agent_engine == "basic"
    assert s.gateway_port == 8787

    monkeypatch.setenv("SERAFIMA_AGENT_ENGINE", "")
    assert load_settings().agent_engine == "langgraph"

    secret_file = tmp_path / "model.key"
    secret_file.write_text("secret-from-file\n", encoding="utf-8")
    monkeypatch.setenv("SERAFIMA_MODEL_KEY_FILE", str(secret_file))
    monkeypatch.setenv("SERAFIMA_MODEL_CREDENTIAL_ENV", "CUSTOM_LLM_KEY")
    env: dict[str, str] = {"CUSTOM_LLM_KEY": "   "}
    load_settings().apply_secret_files(env)
    assert env["CUSTOM_LLM_KEY"] == "secret-from-file"
