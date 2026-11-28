"""Plugin entrypoint for serafima.bridge.stackchan."""

from __future__ import annotations

import asyncio
import time
import uuid
from dataclasses import dataclass
from typing import cast

from serafima_plugin_api import CallContext, JsonObject, PluginEnv, ServiceError
from serafima_plugin_sdk import load_ui_package

from serafima_bridge_stackchan.connection import (
    ManagedVoiceConnectionStore,
    connection_directory,
)
from serafima_bridge_stackchan.contracts import (
    MAX_WAV_BYTES,
    StackchanConfig,
    decode_base64_wav,
    parse_config,
    read_env_secret,
    validate_chunk_input,
    validate_request_lookup_input,
    validate_speak_input,
    validate_transcribe_input,
)
from serafima_bridge_stackchan.server import StackchanServer
from serafima_bridge_stackchan.tts import dummy_silence_wav

_PACKAGE = "serafima_bridge_stackchan"
_MANIFEST = "resources/ui.toml"
MAX_RECEIPTS = 128
MAX_PENDING_UPLOADS = 4
_REPLY_POLL_TIMEOUT_SECONDS = 120.0
_REPLY_POLL_INTERVAL_SECONDS = 0.5


@dataclass
class _PendingUpload:
    total: int
    parts: dict[int, str]
    approx_chars: int = 0
    updated_at: float = 0.0


class StackchanBridgePlugin:
    api_version = "0.1"
    plugin_id = "serafima.bridge.stackchan"
    requires: dict[str, str] = {
        "suggestions_feed": "suggestions.feed.v1",
        "assistant_ensure": "assistant.conversation.ensure.v1",
        "assistant_submit": "assistant.submit.v1",
    }

    def __init__(
        self,
        config: StackchanConfig,
        env: PluginEnv,
        *,
        stt_transport=None,
        tts_transport=None,
        with_reply_tts: bool = False,
    ) -> None:
        self._config = config
        self._env = env
        if with_reply_tts:
            self.requires = {
                **self.requires,
                "assistant_get": "assistant.get.v2",
            }
        self._connection_store = (
            ManagedVoiceConnectionStore(connection_directory(config.connection_dir_env))
            if config.connection_dir_env is not None
            else None
        )
        self._stop_event: asyncio.Event | None = None
        self._wake_event: asyncio.Event | None = None
        self._receipts: dict[str, JsonObject] = {}
        self._receipt_order: list[str] = []
        self._uploads: dict[str, _PendingUpload] = {}
        self._upload_order: list[str] = []
        self._server = StackchanServer(
            config,
            feed_reader=self._read_feed,
            assistant_submitter=self._submit_speech_prompt,
            assistant_reader=self._read_turn_reply if with_reply_tts else None,
            stt_transport=stt_transport,
            tts_transport=tts_transport,
        )
        self.contributions = load_ui_package(_PACKAGE, _MANIFEST, owner=env.artifact)
        self.provides = {
            "stackchan.status.v1": self._status,
            "stackchan.speak.v1": self._speak,
            "voice.chunk.v1": self._upload_chunk,
            "voice.transcribe.v1": self._transcribe,
            "voice.stt.check.v1": self._check_stt,
            "voice.connection.status.v1": self._connection_status,
            "voice.settings.update.v1": self._update_settings,
            "voice.settings.request.v1": self._lookup_settings_request,
            "voice.command.request.v1": self._lookup_request,
        }

    def _sync_runtime(self) -> tuple[bool, JsonObject]:
        if self._connection_store is None:
            env_token = read_env_secret(self._config.stt_token_env)
            listener_changed = self._server.configure_runtime(
                stt_url=self._config.stt_url,
                stt_token=None,
                stt_token_managed=False,
                stt_model=self._config.stt_model,
                stt_language=self._config.stt_language,
                tts_url=self._config.tts_url,
                tts_model=self._config.tts_model,
                tts_voice=self._config.tts_voice,
                ws_enabled=self._config.ws_enabled,
                port=self._config.port,
                persona_name=self._config.persona_name,
            )
            status_obj: JsonObject = {
                "managed": False,
                "stt_configured": bool(self._config.stt_url),
                "tts_configured": bool(self._config.tts_url),
                "stt_token_configured": bool(env_token),
                "stt_url": self._config.stt_url,
                "stt_model": self._config.stt_model,
                "stt_language": self._config.stt_language,
                "tts_url": self._config.tts_url,
                "tts_model": self._config.tts_model,
                "tts_voice": self._config.tts_voice,
                "ws_enabled": self._config.ws_enabled,
                "listening": self._server.bound_port is not None,
                "port": self._server.bound_port or self._config.port,
                "ws_path": self._config.ws_path,
                "persona_name": self._config.persona_name,
                "connected_clients": self._server.client_count,
                "token_revision": "v1",
                "settings_revision": "s1",
            }
            return listener_changed, status_obj

        snap = self._connection_store.snapshot()
        eff_stt_url = (
            snap.stt_url
            if snap.stt_url is not None or snap.settings_revision != "s1"
            else self._config.stt_url
        )
        eff_stt_model = snap.stt_model or self._config.stt_model
        eff_stt_language = snap.stt_language or self._config.stt_language
        eff_tts_url = (
            snap.tts_url
            if snap.tts_url is not None or snap.settings_revision != "s1"
            else self._config.tts_url
        )
        eff_tts_model = snap.tts_model or self._config.tts_model
        eff_tts_voice = snap.tts_voice or self._config.tts_voice
        eff_ws_enabled = (
            snap.ws_enabled if snap.ws_enabled is not None else self._config.ws_enabled
        )
        eff_port = snap.port if snap.port is not None else self._config.port
        eff_persona = snap.persona_name or self._config.persona_name
        token_removed = snap.token_revision != "v1" and snap.stt_token is None
        eff_token_managed = snap.stt_token is not None or token_removed
        env_token = read_env_secret(self._config.stt_token_env)
        stt_token_configured = (
            snap.stt_token is not None if eff_token_managed else bool(env_token)
        )

        listener_changed = self._server.configure_runtime(
            stt_url=eff_stt_url,
            stt_token=snap.stt_token,
            stt_token_managed=eff_token_managed,
            stt_model=eff_stt_model,
            stt_language=eff_stt_language,
            tts_url=eff_tts_url,
            tts_model=eff_tts_model,
            tts_voice=eff_tts_voice,
            ws_enabled=eff_ws_enabled,
            port=eff_port,
            persona_name=eff_persona,
        )
        status_obj = {
            "managed": True,
            "stt_configured": bool(eff_stt_url),
            "tts_configured": bool(eff_tts_url),
            "stt_token_configured": stt_token_configured,
            "stt_url": eff_stt_url,
            "stt_model": eff_stt_model,
            "stt_language": eff_stt_language,
            "tts_url": eff_tts_url,
            "tts_model": eff_tts_model,
            "tts_voice": eff_tts_voice,
            "ws_enabled": eff_ws_enabled,
            "listening": self._server.bound_port is not None,
            "port": (
                self._server.bound_port
                if self._server.bound_port is not None
                else eff_port
            ),
            "ws_path": self._config.ws_path,
            "persona_name": eff_persona,
            "connected_clients": self._server.client_count,
            "token_revision": snap.token_revision,
            "settings_revision": snap.settings_revision,
        }
        return listener_changed, status_obj

    async def _read_feed(self) -> JsonObject:
        return await self._env.call("suggestions_feed", {"limit": 3}, None)

    async def _submit_speech_prompt(self, text: str) -> str | None:
        cid = self._config.conversation_id
        await self._env.call("assistant_ensure", {"conversation_id": cid}, None)
        res = await self._env.call(
            "assistant_submit",
            {
                "conversation_id": cid,
                "input_id": f"st-{uuid.uuid4().hex[:12]}",
                "text": text,
                "source_ref": "stackchan:voice",
                "reply_to": {"route": "text", "destination": cid},
                "mode": "queued",
            },
            None,
        )
        if isinstance(res, dict):
            turn_id = res.get("turn_id")
            if isinstance(turn_id, str) and turn_id:
                return turn_id
        return None

    async def _read_turn_reply(self, turn_id: str) -> str | None:
        cid = self._config.conversation_id
        deadline = time.monotonic() + _REPLY_POLL_TIMEOUT_SECONDS
        while time.monotonic() < deadline:
            stop_event = self._stop_event
            if stop_event is not None and stop_event.is_set():
                return None
            res = await self._env.call(
                "assistant_get",
                {"conversation_id": cid, "turn_id": turn_id},
                None,
            )
            state = res.get("state") if isinstance(res, dict) else None
            if state == "answered":
                text = res.get("text")
                if not isinstance(text, str) and isinstance(res.get("reply"), dict):
                    text = cast(JsonObject, res["reply"]).get("text")
                return text.strip() if isinstance(text, str) and text.strip() else None
            if state in {"failed", "cancelled", "interrupted"}:
                return None
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            wait_for_s = min(_REPLY_POLL_INTERVAL_SECONDS, remaining)
            if stop_event is None:
                await asyncio.sleep(wait_for_s)
            else:
                try:
                    await asyncio.wait_for(stop_event.wait(), timeout=wait_for_s)
                    return None
                except TimeoutError:
                    pass
        return None

    async def open(self) -> None:
        self._stop_event = asyncio.Event()
        self._wake_event = asyncio.Event()
        self._sync_runtime()
        try:
            await self._server.start()
        except (OSError, ServiceError):
            if self._connection_store is None:
                raise

    async def run(self) -> None:
        stop_event = self._stop_event
        wake_event = self._wake_event
        if stop_event is None or wake_event is None:
            return
        while not stop_event.is_set():
            wake_event.clear()
            self._prune_uploads()
            if self._server.ws_enabled:
                try:
                    await self._server.poll_and_broadcast()
                except (ServiceError, OSError):
                    pass
                timeout: float | None = self._config.poll_interval_seconds
            else:
                timeout = self._config.upload_ttl_seconds
            stop_wait = asyncio.create_task(stop_event.wait())
            wake_wait = asyncio.create_task(wake_event.wait())
            try:
                await asyncio.wait(
                    {stop_wait, wake_wait},
                    timeout=timeout,
                    return_when=asyncio.FIRST_COMPLETED,
                )
            finally:
                pending = [t for t in (stop_wait, wake_wait) if not t.done()]
                for t in pending:
                    t.cancel()
                if pending:
                    await asyncio.gather(*pending, return_exceptions=True)

    async def close(self) -> None:
        if self._stop_event is not None:
            self._stop_event.set()
            self._stop_event = None
        if self._wake_event is not None:
            self._wake_event.set()
            self._wake_event = None
        await self._server.stop()

    def _prune_uploads(self) -> None:
        cutoff = time.monotonic() - self._config.upload_ttl_seconds
        expired = [
            uid for uid, bucket in self._uploads.items() if bucket.updated_at <= cutoff
        ]
        for uid in expired:
            self._uploads.pop(uid, None)
            if uid in self._upload_order:
                self._upload_order.remove(uid)

    def _save_receipt(self, request_id: str | None, response: JsonObject) -> None:
        if request_id is None:
            return
        if request_id not in self._receipts:
            self._receipt_order.append(request_id)
            while len(self._receipt_order) > MAX_RECEIPTS:
                evicted = self._receipt_order.pop(0)
                self._receipts.pop(evicted, None)
        self._receipts[request_id] = response

    async def _status(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        if not isinstance(payload, dict) or payload:
            raise ServiceError("bad_request", "status не принимает аргументы", {})
        self._sync_runtime()
        return {
            "ws_enabled": self._server.ws_enabled,
            "listening": self._server.bound_port is not None,
            "port": self._server.bound_port,
            "ws_path": self._config.ws_path,
            "connected_clients": self._server.client_count,
            "stt_configured": self._server.stt_configured,
            "tts_configured": self._server.tts_configured,
        }

    async def _connection_status(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        if not isinstance(payload, dict) or payload:
            raise ServiceError(
                "bad_request", "connection_status не принимает аргументы", {}
            )
        _, status_obj = self._sync_runtime()
        return status_obj

    async def _update_settings(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        if self._connection_store is None:
            raise ServiceError(
                "unsupported", "Динамическая настройка голоса не включена", {}
            )
        if isinstance(payload, dict):
            req_id = payload.get("request_id")
            not_replayed = (
                not isinstance(req_id, str)
                or not req_id
                or self._connection_store.settings_request(req_id)["status"]
                == "not_recorded"
            )
            if not_replayed:
                cand_ws = payload.get("ws_enabled", self._server.ws_enabled)
                cand_port = payload.get("port")
                if isinstance(cand_ws, bool) and (
                    cand_port is None
                    or (isinstance(cand_port, int) and not isinstance(cand_port, bool))
                ):
                    snap = self._connection_store.snapshot()
                    target_port = (
                        cand_port
                        if cand_port is not None
                        else (snap.port if snap.port is not None else self._config.port)
                    )
                    if 0 <= target_port <= 65535:
                        self._server.preflight_listener(cand_ws, target_port)
        receipt = self._connection_store.update_settings(payload)
        listener_changed, _ = self._sync_runtime()
        if listener_changed:
            try:
                await self._server.restart_listener()
            except (OSError, ServiceError) as exc:
                raise ServiceError(
                    "stackchan_listener_failed",
                    f"Не удалось перезапустить WebSocket Стакчана: {exc}",
                    {},
                ) from exc
        if self._wake_event is not None:
            self._wake_event.set()
        return receipt

    async def _lookup_settings_request(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        request_id = validate_request_lookup_input(payload)
        if self._connection_store is None:
            return {"status": "not_recorded"}
        return self._connection_store.settings_request(request_id)

    async def _check_stt(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        if not isinstance(payload, dict) or payload:
            raise ServiceError("bad_request", "check_stt не принимает аргументы", {})
        _, status_obj = self._sync_runtime()
        started = time.monotonic()
        await self._server.transcribe(dummy_silence_wav(), None)
        latency_ms = int((time.monotonic() - started) * 1000)
        return {
            "ok": True,
            "stt_url": status_obj["stt_url"],
            "stt_model": status_obj["stt_model"],
            "latency_ms": latency_ms,
        }

    async def _speak(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        request_id, text = validate_speak_input(payload)
        if request_id is not None and request_id in self._receipts:
            return cast(JsonObject, self._receipts[request_id])
        self._sync_runtime()
        response = await self._server.speak_text(text)
        self._save_receipt(request_id, response)
        return response

    async def _upload_chunk(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        self._prune_uploads()
        req = validate_chunk_input(payload)
        raw_req_id = payload.get("request_id")
        req_id = raw_req_id if isinstance(raw_req_id, str) else None
        if req_id is not None and req_id in self._receipts:
            return cast(JsonObject, self._receipts[req_id])
        max_b64_total = ((MAX_WAV_BYTES + 2) // 3) * 4 + 16
        now = time.monotonic()
        bucket = self._uploads.get(req.upload_id)
        if bucket is None:
            while len(self._upload_order) >= MAX_PENDING_UPLOADS:
                old_id = self._upload_order.pop(0)
                self._uploads.pop(old_id, None)
            bucket = _PendingUpload(total=req.total, parts={}, updated_at=now)
            self._uploads[req.upload_id] = bucket
            self._upload_order.append(req.upload_id)
        elif bucket.total != req.total:
            raise ServiceError("bad_request", "total фрагментов не совпадает", {})

        prev = bucket.parts.get(req.index)
        next_chars = (
            bucket.approx_chars - (len(prev) if prev else 0) + len(req.chunk_b64)
        )
        if next_chars > max_b64_total:
            self._uploads.pop(req.upload_id, None)
            if req.upload_id in self._upload_order:
                self._upload_order.remove(req.upload_id)
            raise ServiceError(
                "bad_request", "Аудиозапись превышает допустимый размер", {}
            )
        bucket.parts[req.index] = req.chunk_b64
        bucket.approx_chars = next_chars
        bucket.updated_at = now
        response: JsonObject = {
            "status": "ok",
            "upload_id": req.upload_id,
            "received": len(bucket.parts),
            "total": bucket.total,
        }
        self._save_receipt(req_id, response)
        return response

    def _take_uploaded_wav(self, upload_id: str) -> bytes:
        self._prune_uploads()
        bucket = self._uploads.get(upload_id)
        if bucket is None:
            raise ServiceError("not_found", f"Загрузка не найдена: {upload_id}", {})
        if len(bucket.parts) != bucket.total or any(
            i not in bucket.parts for i in range(bucket.total)
        ):
            raise ServiceError("bad_request", "Загружены не все фрагменты аудио", {})
        self._uploads.pop(upload_id, None)
        if upload_id in self._upload_order:
            self._upload_order.remove(upload_id)
        joined = "".join(bucket.parts[i] for i in range(bucket.total))
        return decode_base64_wav(joined)

    async def _transcribe(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        self._sync_runtime()
        request = validate_transcribe_input(
            payload, default_language=self._server.stt_language
        )
        if request.request_id is not None and request.request_id in self._receipts:
            return cast(JsonObject, self._receipts[request.request_id])
        wav_bytes = (
            request.wav_bytes
            if request.wav_bytes is not None
            else self._take_uploaded_wav(cast(str, request.upload_id))
        )
        text = await self._server.transcribe(wav_bytes, request.language)
        response: JsonObject = {"status": "ok", "text": text}
        self._save_receipt(request.request_id, response)
        return response

    async def _lookup_request(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        request_id = validate_request_lookup_input(payload)
        return self._receipts.get(
            request_id, {"status": "unknown", "request_id": request_id}
        )


def create(config: JsonObject, env: PluginEnv) -> StackchanBridgePlugin:
    return StackchanBridgePlugin(parse_config(config), env)


def create_with_tts(config: JsonObject, env: PluginEnv) -> StackchanBridgePlugin:
    return StackchanBridgePlugin(parse_config(config), env, with_reply_tts=True)
