from __future__ import annotations

import math
import os
import re
from dataclasses import dataclass
from typing import cast
from urllib.parse import urlsplit, urlunsplit

from serafima_plugin_api import ConfigError
from serafima_plugin_api.context import JsonObject

_ENV_NAME_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,127}\Z")
_CHAT_SUFFIX = "/chat/completions"
_EMBEDDINGS_SUFFIX = "/embeddings"

_REQUIRED_KEYS = {
    "endpoint_url",
    "model_alias",
    "ca_file",
    "connect_timeout_seconds",
    "read_idle_timeout_seconds",
    "request_deadline_seconds",
    "max_concurrent_requests",
    "max_request_bytes",
    "max_response_bytes",
}
_OPTIONAL_KEYS = {
    "credential_env",
    "embeddings_url",
    "embedding_model",
    "reasoning_echo",
    "reasoning_wire_field",
    "include_stream_usage",
    "temperature",
    "stream",
    "max_retries",
    "retry_base_delay_seconds",
}
_REASONING_WIRE_FIELDS = ("reasoning_content", "reasoning")
_CONFIG_KEYS = _REQUIRED_KEYS | _OPTIONAL_KEYS


@dataclass(frozen=True)
class ModelConfig:
    endpoint_url: str
    model_alias: str
    credential_env: str | None
    ca_file: str | None
    connect_timeout_seconds: float
    read_idle_timeout_seconds: float
    request_deadline_seconds: float | None
    max_concurrent_requests: int
    max_request_bytes: int
    max_response_bytes: int
    embeddings_url: str | None = None
    embedding_model: str | None = None
    reasoning_echo: bool = True
    reasoning_wire_field: str = "reasoning_content"
    include_stream_usage: bool = False
    temperature: float | None = None
    stream: bool = True
    max_retries: int = 3
    retry_base_delay_seconds: float = 0.5

    @property
    def chat_endpoint_url(self) -> str:
        return resolve_chat_url(self.endpoint_url)

    @property
    def chat_base_url(self) -> str:
        return _strip_suffix_to_base_url(self.chat_endpoint_url, _CHAT_SUFFIX)

    @property
    def embeddings_endpoint_url(self) -> str:
        if self.embeddings_url is not None:
            return self.embeddings_url
        return resolve_embeddings_url(self.endpoint_url)

    @property
    def embeddings_base_url(self) -> str:
        return _strip_suffix_to_base_url(
            self.embeddings_endpoint_url, _EMBEDDINGS_SUFFIX
        )

    @property
    def resolved_embedding_model(self) -> str:
        return self.embedding_model or self.model_alias


def _strip_suffix_to_base_url(url: str, suffix: str) -> str:
    parts = urlsplit(url)
    path = parts.path.rstrip("/")
    if path.endswith(suffix):
        path = path[: -len(suffix)]
    if not path:
        path = "/v1"
    return urlunsplit((parts.scheme, parts.netloc, path, "", ""))


def resolve_chat_url(raw_url: str) -> str:
    parts = urlsplit(raw_url)
    path = parts.path.rstrip("/")
    if path.endswith(_CHAT_SUFFIX):
        return urlunsplit((parts.scheme, parts.netloc, path, "", ""))
    if not path:
        path = "/v1"
    return urlunsplit((parts.scheme, parts.netloc, f"{path}{_CHAT_SUFFIX}", "", ""))


def resolve_embeddings_url(raw_url: str) -> str:
    parts = urlsplit(raw_url)
    path = parts.path.rstrip("/")
    if path.endswith(_CHAT_SUFFIX):
        base = path[: -len(_CHAT_SUFFIX)] or "/v1"
        return urlunsplit(
            (parts.scheme, parts.netloc, f"{base}{_EMBEDDINGS_SUFFIX}", "", "")
        )
    if path.endswith(_EMBEDDINGS_SUFFIX):
        return urlunsplit((parts.scheme, parts.netloc, path, "", ""))
    if not path:
        path = "/v1"
    return urlunsplit(
        (parts.scheme, parts.netloc, f"{path}{_EMBEDDINGS_SUFFIX}", "", "")
    )


def parse_config(config: JsonObject) -> ModelConfig:
    if not isinstance(config, dict):
        raise ConfigError("config должен быть объектом")
    unknown = set(map(str, config)) - _CONFIG_KEYS
    if unknown:
        raise ConfigError(f"config: неизвестные поля: {', '.join(sorted(unknown))}")
    missing = _REQUIRED_KEYS - set(map(str, config))
    if missing:
        raise ConfigError(f"config: отсутствуют поля: {', '.join(sorted(missing))}")
    endpoint = _endpoint_url(config["endpoint_url"], "endpoint_url")
    embeddings_raw = config.get("embeddings_url")
    embeddings_url = (
        None
        if embeddings_raw is None
        else _endpoint_url(embeddings_raw, "embeddings_url")
    )
    embedding_model_raw = config.get("embedding_model")
    embedding_model = (
        None
        if embedding_model_raw is None
        else _model_alias(embedding_model_raw, "embedding_model")
    )
    reasoning_echo_raw = config.get("reasoning_echo", True)
    if type(reasoning_echo_raw) is not bool:
        raise ConfigError("config.reasoning_echo должен быть булевым")
    reasoning_field_raw = config.get("reasoning_wire_field", "reasoning_content")
    if (
        not isinstance(reasoning_field_raw, str)
        or reasoning_field_raw not in _REASONING_WIRE_FIELDS
    ):
        raise ConfigError(
            "config.reasoning_wire_field должен быть reasoning_content или reasoning"
        )
    stream_usage_raw = config.get("include_stream_usage", False)
    if type(stream_usage_raw) is not bool:
        raise ConfigError("config.include_stream_usage должен быть булевым")
    stream_raw = config.get("stream", True)
    if type(stream_raw) is not bool:
        raise ConfigError("config.stream должен быть булевым")
    max_retries_raw = config.get("max_retries", 3)
    if (
        isinstance(max_retries_raw, bool)
        or not isinstance(max_retries_raw, int)
        or max_retries_raw < 0
    ):
        raise ConfigError("config.max_retries должен быть целым числом >= 0")
    retry_base_raw = config.get("retry_base_delay_seconds", 0.5)
    if (
        isinstance(retry_base_raw, bool)
        or not isinstance(retry_base_raw, (int, float))
        or not math.isfinite(float(retry_base_raw))
        or float(retry_base_raw) < 0.0
    ):
        raise ConfigError(
            "config.retry_base_delay_seconds должен быть конечным числом >= 0"
        )
    temperature_raw = config.get("temperature")
    temperature: float | None = None
    if temperature_raw is not None:
        if (
            isinstance(temperature_raw, bool)
            or not isinstance(temperature_raw, (int, float))
            or not math.isfinite(float(temperature_raw))
            or not 0.0 <= float(temperature_raw) <= 2.0
        ):
            raise ConfigError("config.temperature должен быть числом 0.0..2.0 или null")
        temperature = float(temperature_raw)
    return ModelConfig(
        endpoint_url=endpoint,
        model_alias=_model_alias(config["model_alias"], "model_alias"),
        credential_env=_credential_env(config.get("credential_env")),
        ca_file=_ca_file(config["ca_file"]),
        connect_timeout_seconds=_positive_number(
            config["connect_timeout_seconds"], "connect_timeout_seconds"
        ),
        read_idle_timeout_seconds=_positive_number(
            config["read_idle_timeout_seconds"], "read_idle_timeout_seconds"
        ),
        request_deadline_seconds=(
            None
            if config["request_deadline_seconds"] is None
            else _positive_number(
                config["request_deadline_seconds"], "request_deadline_seconds"
            )
        ),
        max_concurrent_requests=_positive_int(
            config["max_concurrent_requests"], "max_concurrent_requests"
        ),
        max_request_bytes=_positive_int(
            config["max_request_bytes"], "max_request_bytes"
        ),
        max_response_bytes=_positive_int(
            config["max_response_bytes"], "max_response_bytes"
        ),
        embeddings_url=embeddings_url,
        embedding_model=embedding_model,
        reasoning_echo=reasoning_echo_raw,
        reasoning_wire_field=reasoning_field_raw,
        include_stream_usage=stream_usage_raw,
        temperature=temperature,
        stream=stream_raw,
        max_retries=max_retries_raw,
        retry_base_delay_seconds=float(retry_base_raw),
    )


def load_credential(env_name: str | None) -> str | None:
    from serafima_plugin_sdk.contracts._primitives import load_env_secret

    return load_env_secret(env_name)


def _endpoint_url(value: object, field_name: str) -> str:
    if not isinstance(value, str) or not value:
        raise ConfigError(f"config.{field_name} должен быть непустой строкой")
    parts = urlsplit(value)
    if parts.scheme not in ("http", "https"):
        raise ConfigError(f"config.{field_name} должен быть http(s) URL")
    if not parts.netloc or parts.username is not None or parts.password is not None:
        raise ConfigError(f"config.{field_name} должен быть URL без userinfo")
    if parts.query or parts.fragment:
        raise ConfigError(f"config.{field_name} не должен содержать query и fragment")
    if not parts.path:
        raise ConfigError(f"config.{field_name} должен содержать путь endpoint'а")
    return value


def _model_alias(value: object, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"config.{field_name} должен быть непустой строкой")
    if len(value) > 128:
        raise ConfigError(f"config.{field_name} должен быть строкой до 128 символов")
    return value


def _credential_env(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or _ENV_NAME_RE.fullmatch(value) is None:
        raise ConfigError(
            "config.credential_env должен быть именем переменной окружения или null"
        )
    return value


def _ca_file(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value:
        raise ConfigError("config.ca_file должен быть абсолютным путём или null")
    if not os.path.isabs(value):
        raise ConfigError("config.ca_file должен быть абсолютным путём или null")
    return value


def _positive_number(value: object, key: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"config.{key} должен быть конечным положительным числом")
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise ConfigError(f"config.{key} должен быть конечным положительным числом")
    return number


def _positive_int(value: object, key: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ConfigError(f"config.{key} должен быть положительным целым числом")
    return cast(int, value)
