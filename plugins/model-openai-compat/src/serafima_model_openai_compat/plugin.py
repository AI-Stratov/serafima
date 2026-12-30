from __future__ import annotations

from collections.abc import Awaitable, Callable

from serafima_plugin_api import (
    CallContext,
    ConfigError,
    JsonObject,
    PluginEnv,
    ServiceError,
)
from serafima_plugin_sdk import load_contributions

from .client import OpenAICompatClient
from .config import load_credential, parse_config

PLUGIN_ID = "model-openai-compat"
_PACKAGE = "serafima_model_openai_compat"
_MANIFEST = "resources/contributions.toml"

Emit = Callable[[str, JsonObject], Awaitable[None]]


def create(config: JsonObject, env: PluginEnv) -> OpenAICompatModelPlugin:
    contributions = load_contributions(_PACKAGE, _MANIFEST, owner=env.artifact)
    return OpenAICompatModelPlugin(config, env, contributions)


class OpenAICompatModelPlugin:
    api_version = "0.1"
    plugin_id = PLUGIN_ID
    requires: dict[str, str] = {}

    def __init__(
        self, config: JsonObject, env: PluginEnv, contributions: tuple
    ) -> None:
        self._config = config
        self._env = env
        self.contributions = contributions
        self._client: OpenAICompatClient | None = None
        self.provides = {
            "model.complete.v0": self._complete,
            "model.embed.v1": self._embed,
        }

    async def open(self) -> None:
        if self._client is not None:
            return
        model_config = parse_config(self._config)
        token = load_credential(model_config.credential_env)
        self._client = OpenAICompatClient(model_config, token)

    async def close(self) -> None:
        client = self._client
        if client is None:
            return
        self._client = None
        await client.close()

    def _require_client(self) -> OpenAICompatClient:
        if self._client is None:
            raise ServiceError("unavailable", "клиент модели не открыт", {})
        return self._client

    async def _complete(self, payload: JsonObject, context: CallContext) -> JsonObject:
        client = self._require_client()

        def emit(kind: str, event: JsonObject) -> Awaitable[None]:
            return self._env.emit(kind, event, context)

        try:
            return (await client.complete(payload, emit=emit)).output
        except ConfigError as exc:
            raise ServiceError("bad_request", str(exc), {}) from exc

    async def _embed(self, payload: JsonObject, context: CallContext) -> JsonObject:
        client = self._require_client()

        def emit(kind: str, event: JsonObject) -> Awaitable[None]:
            return self._env.emit(kind, event, context)

        try:
            return await client.embed(payload, emit=emit)
        except ConfigError as exc:
            raise ServiceError("bad_request", str(exc), {}) from exc
