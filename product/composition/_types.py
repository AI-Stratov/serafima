"""Shared composition primitives and gateway helpers for Serafima profiles."""

from __future__ import annotations

import os
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path

from serafima_plugin_api import JsonObject

DEFAULT_CONVERSATION_ID = "default"
DEFAULT_CONVERSATIONS: tuple[dict[str, str], ...] = (
    {"conversation_id": DEFAULT_CONVERSATION_ID, "title": "Сима"},
)


@dataclass(frozen=True)
class Provider:
    distribution: str
    factory: str
    config: JsonObject


def entry(
    instance: str, provider: Provider, bindings: Mapping[str, str] | None = None
) -> JsonObject:
    return {
        "id": instance,
        "distribution": provider.distribution,
        "factory": provider.factory,
        "config": deepcopy(provider.config),
        "bindings": dict(bindings or {}),
    }


def build_ui_gateway_config(
    *,
    server_id_env: str,
    bind_host: str,
    port: int,
    bearer_env: str,
    cert_env: str,
    key_env: str,
) -> JsonObject:
    return {
        "server_id_env": server_id_env,
        "bind_host": bind_host,
        "port": port,
        "bearer_env": bearer_env,
        "cert_env": cert_env,
        "key_env": key_env,
        "conversations": [dict(item) for item in DEFAULT_CONVERSATIONS],
        "default_conversation_id": DEFAULT_CONVERSATION_ID,
    }


def ensure_protected_dir(raw_path: str) -> Path | None:
    cleaned = raw_path.strip()
    if not cleaned:
        return None
    target = Path(cleaned)
    target.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(target, 0o700)
    return target
