from __future__ import annotations

import math
import os
import re
from dataclasses import dataclass
from typing import cast
from urllib.parse import urlsplit

from serafima_plugin_api import ConfigError
from serafima_plugin_api.context import JsonObject

_ENV_NAME_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,127}\Z")

_CONFIG_KEYS = {
    "endpoint_url",
    "model_alias",
    "credential_env",
    "ca_file",
    "connect_timeout_seconds",
    "read_idle_timeout_seconds",
    "request_deadline_seconds",
    "max_concurrent_requests",
    "max_request_bytes",
    "max_response_bytes",
}


@dataclass(frozen=True)
class ModelConfig:
    endpoint_url: str
    model_alias: str
    credential_env: str
    ca_file: str | None
    connect_timeout_seconds: float
    read_idle_timeout_seconds: float
    request_deadline_seconds: float
    max_concurrent_requests: int
    max_request_bytes: int
    max_response_bytes: int


def parse_config(config: JsonObject) -> ModelConfig:
    if not isinstance(config, dict):
        raise ConfigError("config должен быть объектом")
    unknown = set(map(str, config)) - _CONFIG_KEYS
    if unknown:
        raise ConfigError(f"config: неизвестные поля: {', '.join(sorted(unknown))}")
    missing = _CONFIG_KEYS - set(map(str, config))
    if missing:
        raise ConfigError(f"config: отсутствуют поля: {', '.join(sorted(missing))}")
    return ModelConfig(
        endpoint_url=_endpoint_url(config["endpoint_url"]),
        model_alias=_model_alias(config["model_alias"]),
        credential_env=_credential_env(config["credential_env"]),
        ca_file=_ca_file(config["ca_file"]),
        connect_timeout_seconds=_positive_number(
            config["connect_timeout_seconds"], "connect_timeout_seconds"
        ),
        read_idle_timeout_seconds=_positive_number(
            config["read_idle_timeout_seconds"], "read_idle_timeout_seconds"
        ),
        request_deadline_seconds=_positive_number(
            config["request_deadline_seconds"], "request_deadline_seconds"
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
    )


def load_credential(env_name: str) -> str:
    value = os.environ.get(env_name)
    if value is None:
        raise ConfigError(f"переменная окружения {env_name} не задана")
    if not value or value.strip() != value or "\n" in value or "\r" in value:
        raise ConfigError(
            f"значение {env_name} пустое либо содержит пробелы по краям или перевод строки"
        )
    return value


def _endpoint_url(value: object) -> str:
    if not isinstance(value, str) or not value:
        raise ConfigError("config.endpoint_url должен быть непустой строкой")
    parts = urlsplit(value)
    if parts.scheme not in ("http", "https"):
        raise ConfigError("config.endpoint_url должен быть http(s) URL")
    if not parts.netloc or parts.username is not None or parts.password is not None:
        raise ConfigError("config.endpoint_url должен быть URL без userinfo")
    if parts.query or parts.fragment:
        raise ConfigError("config.endpoint_url не должен содержать query и fragment")
    if not parts.path:
        raise ConfigError("config.endpoint_url должен содержать путь endpoint'а")
    return value


def _model_alias(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ConfigError("config.model_alias должен быть непустой строкой")
    if len(value) > 128:
        raise ConfigError("config.model_alias должен быть строкой до 128 символов")
    return value


def _credential_env(value: object) -> str:
    if not isinstance(value, str) or _ENV_NAME_RE.fullmatch(value) is None:
        raise ConfigError(
            "config.credential_env должен быть именем переменной окружения"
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
