from __future__ import annotations

import math
import os
import re
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from serafima_plugin_api import ConfigError, JsonObject
from serafima_plugin_sdk.contracts.action_gate import (
    ActionGatePolicy,
    parse_action_gate_policy,
)


@dataclass(frozen=True, slots=True)
class GitLabConfig:
    base_url: str
    credential_env: str | None = None
    credential_file: str | None = None
    ca_file: str | None = None
    http_timeout_seconds: float = 30
    review_deadline_seconds: float = 300
    max_response_bytes: int = 8 * 1024 * 1024
    max_snapshot_bytes: int = 32 * 1024 * 1024
    max_pages: int = 200
    max_context_chars: int = 120000
    max_output_tokens: int = 8192
    action_gate: ActionGatePolicy = field(default_factory=ActionGatePolicy)


def parse_config(value: JsonObject) -> GitLabConfig:
    if not isinstance(value, dict):
        raise ConfigError("config должен быть объектом")
    fields = GitLabConfig.__dataclass_fields__
    if set(value) - set(fields):
        raise ConfigError("config содержит неизвестные поля")
    base_url = value.get("base_url")
    credential_env = value.get("credential_env")
    credential_file = value.get("credential_file")
    if not isinstance(base_url, str):
        raise ConfigError("base_url должен быть HTTP(S) адресом GitLab")
    try:
        parsed = urlsplit(base_url)
        port = parsed.port
    except ValueError as exc:
        raise ConfigError("base_url должен быть HTTP(S) адресом GitLab") from exc
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or port == 0
        or any(part in {".", ".."} for part in parsed.path.split("/"))
        or any(char.isspace() for char in base_url)
    ):
        raise ConfigError("base_url должен быть HTTP(S) адресом GitLab без userinfo")
    if (credential_env is None) == (credential_file is None):
        raise ConfigError(
            "нужен ровно один источник: credential_env или credential_file"
        )
    if credential_env is not None and (
        not isinstance(credential_env, str)
        or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,127}", credential_env)
    ):
        raise ConfigError("credential_env должен быть именем переменной окружения")
    if credential_file is not None and (
        not isinstance(credential_file, str)
        or not os.path.isabs(credential_file)
        or "\x00" in credential_file
    ):
        raise ConfigError("credential_file должен быть абсолютным путём")
    ca_file = value.get("ca_file")
    if ca_file is not None and (
        not isinstance(ca_file, str) or not os.path.isabs(ca_file)
    ):
        raise ConfigError("ca_file должен быть абсолютным путём или null")
    arguments: dict = {
        "base_url": base_url.rstrip("/"),
        "credential_env": credential_env,
        "credential_file": credential_file,
        "ca_file": ca_file,
        "action_gate": parse_action_gate_policy(
            value.get("action_gate"), "config.action_gate"
        ),
    }
    for key in fields:
        if key in arguments or key not in value:
            continue
        item = value[key]
        if key.endswith("_seconds"):
            if isinstance(item, bool) or not isinstance(item, (int, float)):
                raise ConfigError(f"{key} должен быть конечным положительным числом")
            try:
                seconds = float(item)
            except OverflowError as exc:
                raise ConfigError(
                    f"{key} должен быть конечным положительным числом"
                ) from exc
            if not math.isfinite(seconds) or seconds <= 0:
                raise ConfigError(f"{key} должен быть конечным положительным числом")
            arguments[key] = seconds
        else:
            if isinstance(item, bool) or not isinstance(item, int) or item <= 0:
                raise ConfigError(f"{key} должен быть положительным целым числом")
            arguments[key] = item
    return GitLabConfig(**arguments)
