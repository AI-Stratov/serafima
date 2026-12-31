"""Typed pydantic-settings configuration loader for personal Serafima."""

from __future__ import annotations

import json
import os
from collections.abc import Mapping, MutableMapping
from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field, ValidationError, field_validator
from pydantic_settings import (
    BaseSettings,
    EnvSettingsSource,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
)
from serafima_plugin_api import ConfigError, JsonObject
from serafima_plugin_sdk.fs_security import default_data_dir, default_knowledge_dir

AgentEngineKind = Literal["basic", "langgraph"]


class _NonBlankEnvSettingsSource(EnvSettingsSource):
    def _load_env_vars(self) -> Mapping[str, str | None]:
        raw = super()._load_env_vars()
        return {
            key: value
            for key, value in raw.items()
            if not (isinstance(value, str) and not value.strip())
        }


class SerafimaSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="SERAFIMA_",
        extra="ignore",
        populate_by_name=True,
    )

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        return (
            init_settings,
            _NonBlankEnvSettingsSource(settings_cls),
            dotenv_settings,
            file_secret_settings,
        )

    @field_validator("agent_engine", mode="before")
    @classmethod
    def _normalize_agent_engine(cls, value: object) -> object:
        if isinstance(value, str):
            stripped = value.strip().lower()
            return stripped or "langgraph"
        return value

    @field_validator("model_request_deadline_seconds", mode="before")
    @classmethod
    def _normalize_model_request_deadline(cls, value: object) -> object:
        if isinstance(value, str) and value.strip().lower() in ("none", "null", "off"):
            return None
        return value

    model_endpoint_url: str = Field(
        default="",
        validation_alias=AliasChoices(
            "SERAFIMA_MODEL_ENDPOINT_URL",
            "SERAFIMA_MODEL_BASE_URL",
            "OPENAI_BASE_URL",
        ),
    )
    model_alias: str = Field(
        default="",
        validation_alias=AliasChoices(
            "SERAFIMA_MODEL_NAME",
            "SERAFIMA_MODEL_ALIAS",
            "OPENAI_MODEL",
        ),
    )
    model_credential_env: str = ""
    embedding_endpoint_url: str = ""
    embedding_model: str = ""
    model_ca_file: str = ""

    model_key_file: str = ""
    bearer_file: str = ""
    stackchan_bearer_file: str = ""
    stt_key_file: str = ""

    data_dir: str = ""
    knowledge_dir: str = ""
    overlay_module: str = ""

    gitlab_connection_dir: str = ""
    jira_connection_dir: str = ""
    confluence_connection_dir: str = ""
    voice_connection_dir: str = ""
    sentry_connection_dir: str = ""
    mail_calendar_connection_dir: str = ""
    telegram_connection_dir: str = ""

    gitlab_base_url: str = ""
    gitlab_credential_env: str = "SERAFIMA_GITLAB_TOKEN"
    jira_base_url: str = ""
    jira_token_env: str = "SERAFIMA_JIRA_TOKEN"

    gateway_bind_host: str = "127.0.0.1"
    gateway_port: int = Field(default=8787, ge=0, le=65535)
    server_id_env: str = "SERAFIMA_NEXT_SERVER_ID"
    bearer_env: str = "SERAFIMA_NEXT_BEARER"
    cert_env: str = "SERAFIMA_NEXT_TLS_CERT"
    key_env: str = "SERAFIMA_NEXT_TLS_KEY"

    stackchan_bind_host: str = ""
    stackchan_port: int = Field(default=0, ge=0, le=65535)
    stackchan_bearer_env: str = "SERAFIMA_STACKCHAN_BEARER"
    stt_url: str = ""
    stt_token_env: str = "SERAFIMA_STT_TOKEN"
    stt_model: str = "whisper-1"

    mcp_servers_json: str = ""
    agent_engine: AgentEngineKind = "langgraph"
    memory_engine: str = "fts"
    host_trace_payloads: str = "0"
    trace_dir: str = ""

    model_max_output_tokens: int = Field(default=32768, ge=256)
    model_request_deadline_seconds: float | None = Field(default=900.0, gt=0)
    model_read_idle_timeout_seconds: float | None = Field(default=None, gt=0)
    model_stream: bool = True
    model_max_retries: int = Field(default=3, ge=0)
    model_temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    agent_max_model_calls: int = Field(default=12, ge=1)
    agent_max_tool_calls: int = Field(default=12, ge=1)

    a1_reasoning_echo: bool = True
    a1_reasoning_wire_field: Literal["reasoning_content", "reasoning"] = (
        "reasoning_content"
    )
    a2_idempotency_guard: bool = True
    a3_microcompact: bool = True
    a4_gate_mode: Literal["confirm", "autonomous_gated", "taint_only", "off"] = (
        "confirm"
    )
    a5_conflict_pairs: bool = True
    a6_verify_citations: bool = True

    def resolve_model_endpoint(self) -> str:
        endpoint = self.model_endpoint_url.strip()
        if not endpoint:
            raise ConfigError(
                "Не задан endpoint модели: укажите SERAFIMA_MODEL_ENDPOINT_URL "
                "(или подключите overlay-модуль через SERAFIMA_OVERLAY_MODULE)"
            )
        return endpoint

    def resolve_model_alias(self) -> str:
        return self.model_alias.strip() or "local-model"

    def resolve_credential_env(
        self, environ: Mapping[str, str] | None = None
    ) -> str | None:
        explicit = self.model_credential_env.strip()
        if explicit:
            return explicit
        env = os.environ if environ is None else environ
        return next(
            (
                name
                for name in ("SERAFIMA_MODEL_API_KEY", "OPENAI_API_KEY")
                if env.get(name, "").strip()
            ),
            None,
        )

    def resolve_data_dir(self) -> Path:
        raw = self.data_dir.strip()
        return (Path(raw) if raw else default_data_dir()).resolve()

    def resolve_knowledge_dir(self) -> Path:
        raw = self.knowledge_dir.strip()
        return (Path(raw) if raw else default_knowledge_dir()).resolve()

    def resolve_trace_db_path(self, data_dir: Path) -> Path:
        raw = self.trace_dir.strip()
        if raw:
            trace_root = Path(raw).resolve()
            trace_root.mkdir(parents=True, exist_ok=True)
            return trace_root / "host.sqlite3"
        return data_dir / "host.sqlite3"

    def apply_secret_files(self, env: MutableMapping[str, str] | None = None) -> None:
        target = os.environ if env is None else env
        pairs = (
            (
                self.model_key_file,
                self.model_credential_env.strip() or "SERAFIMA_MODEL_API_KEY",
            ),
            (
                self.bearer_file,
                self.bearer_env.strip() or "SERAFIMA_NEXT_BEARER",
            ),
            (
                self.stackchan_bearer_file,
                self.stackchan_bearer_env.strip() or "SERAFIMA_STACKCHAN_BEARER",
            ),
            (
                self.stt_key_file,
                self.stt_token_env.strip() or "SERAFIMA_STT_TOKEN",
            ),
        )
        for file_path, target_var in pairs:
            if target.get(target_var, "").strip():
                continue
            path_raw = file_path.strip()
            if not path_raw:
                continue
            target[target_var] = Path(path_raw).read_text(encoding="utf-8").strip()

    def parse_mcp_servers(self) -> list[JsonObject] | None:
        raw = self.mcp_servers_json.strip()
        if not raw:
            return None
        try:
            parsed = json.loads(raw)
        except ValueError as exc:
            raise ConfigError(
                "SERAFIMA_MCP_SERVERS_JSON должен содержать валидный JSON-массив"
            ) from exc
        if not isinstance(parsed, list) or not all(
            isinstance(item, dict) for item in parsed
        ):
            raise ConfigError(
                "SERAFIMA_MCP_SERVERS_JSON должен быть JSON-массивом объектов"
            )
        return parsed

    def resolve_memory_engine(self) -> tuple[str, str]:
        from serafima_plugin_sdk.contracts.memory import discover_memory_engines

        name = self.memory_engine.strip() or "fts"
        engines = discover_memory_engines()
        if name in engines:
            return engines[name]
        if name == "fts":
            return (
                "serafima-memory-engine-fts",
                "serafima_memory_engine_fts.plugin:create",
            )
        raise ConfigError(
            f"Неизвестный memory_engine '{name}'; доступные: {sorted(engines)}"
        )


def load_settings() -> SerafimaSettings:
    try:
        return SerafimaSettings()
    except ValidationError as exc:
        raise ConfigError(f"Некорректная конфигурация окружения: {exc}") from exc
