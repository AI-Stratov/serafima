"""Plugin entrypoint for model-openai-compat with optional UI token streaming."""

from __future__ import annotations

import time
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
_STREAM_FLUSH_CHARS = 24
_STREAM_FLUSH_SECONDS = 0.04

Emit = Callable[[str, JsonObject], Awaitable[None]]


def create(config: JsonObject, env: PluginEnv) -> OpenAICompatModelPlugin:
    contributions = load_contributions(_PACKAGE, _MANIFEST, owner=env.artifact)
    return OpenAICompatModelPlugin(config, env, contributions)


def create_streaming(config: JsonObject, env: PluginEnv) -> OpenAICompatStreamingPlugin:
    contributions = load_contributions(_PACKAGE, _MANIFEST, owner=env.artifact)
    return OpenAICompatStreamingPlugin(config, env, contributions)


def _extract_stream_target(
    payload: JsonObject,
) -> tuple[JsonObject, tuple[str, str] | None]:
    if "stream_target" not in payload:
        return payload, None
    cleaned = {k: v for k, v in payload.items() if k != "stream_target"}
    raw = payload.get("stream_target")
    if isinstance(raw, dict):
        cid = raw.get("conversation_id")
        tid = raw.get("turn_id")
        if isinstance(cid, str) and cid and isinstance(tid, str) and tid:
            return cleaned, (cid, tid)
    return cleaned, None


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
            "model.complete.v1": self._complete,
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

    async def _push_stream(
        self,
        context: CallContext,
        conversation_id: str,
        turn_id: str,
        delta: str,
        seq: int,
        *,
        reset: bool = False,
        done: bool = False,
    ) -> None:
        _ = (context, conversation_id, turn_id, delta, seq, reset, done)

    async def _complete(self, payload: JsonObject, context: CallContext) -> JsonObject:
        client = self._require_client()
        cleaned, target = _extract_stream_target(payload)

        def emit(kind: str, event: JsonObject) -> Awaitable[None]:
            return self._env.emit(kind, event, context)

        buf: list[str] = []
        seq = 0
        last_flush = time.monotonic()
        emitted_any = False

        async def _flush(*, force: bool = False) -> None:
            nonlocal seq, last_flush, emitted_any
            if target is None or not buf:
                return
            chunk = "".join(buf)
            now = time.monotonic()
            if (
                not force
                and len(chunk) < _STREAM_FLUSH_CHARS
                and (now - last_flush) < _STREAM_FLUSH_SECONDS
            ):
                return
            buf.clear()
            last_flush = now
            seq += 1
            emitted_any = True
            await self._push_stream(
                context,
                target[0],
                target[1],
                chunk,
                seq,
                reset=(seq == 1),
            )

        async def on_delta(text: str) -> None:
            if target is None or not text:
                return
            buf.append(text)
            await _flush(force=False)

        try:
            call_result = await client.complete(
                cleaned,
                emit=emit,
                on_delta=on_delta if target is not None else None,
            )
            if target is not None:
                await _flush(force=True)
                if emitted_any and call_result.output.get("finish_reason") == "stop":
                    seq += 1
                    await self._push_stream(
                        context, target[0], target[1], "", seq, done=True
                    )
            return call_result.output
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


class OpenAICompatStreamingPlugin(OpenAICompatModelPlugin):
    requires = {"stream_push": "gateway.ui.push.v1"}

    async def _push_stream(
        self,
        context: CallContext,
        conversation_id: str,
        turn_id: str,
        delta: str,
        seq: int,
        *,
        reset: bool = False,
        done: bool = False,
    ) -> None:
        try:
            await self._env.call(
                "stream_push",
                {
                    "topic": "text.stream",
                    "payload": {
                        "conversation_id": conversation_id,
                        "turn_id": turn_id,
                        "delta": delta,
                        "seq": seq,
                        "reset": reset,
                        "done": done,
                    },
                },
                context,
            )
        except (ServiceError, RuntimeError, OSError):
            return
