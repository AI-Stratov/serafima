"""Asyncio wsproto WebSocket server matching the Stackchan ESP32 protocol."""

from __future__ import annotations

import asyncio
import hmac
import json
import socket
import ssl
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import cast
from urllib.parse import parse_qs, urlsplit

import wsproto
import wsproto.events
from serafima_plugin_api import JsonObject, ServiceError
from wsproto.utilities import ProtocolError

from serafima_bridge_stackchan.contracts import (
    MAX_SPEECH_FRAME_BYTES,
    MAX_TTS_WAV_BYTES,
    StackchanConfig,
    presence_to_pose,
    read_env_secret,
)
from serafima_bridge_stackchan.stt import transcribe_wav
from serafima_bridge_stackchan.tts import synthesize_wav

FeedReader = Callable[[], Awaitable[JsonObject]]
AssistantSubmitter = Callable[[str], Awaitable[str | None]]
AssistantReader = Callable[[str], Awaitable[str | None]]
MAX_CLIENTS = 4
MAX_HANDSHAKE_BYTES = 16 * 1024
MAX_TEXT_MESSAGE_BYTES = 64 * 1024
DEFAULT_PING_INTERVAL_SECONDS = 25.0
DEFAULT_IDLE_TIMEOUT_SECONDS = 60.0
_VOICE_TEXT_MAX_BYTES = 192
_DRAIN_TIMEOUT_SECONDS = 5.0
_TOUCH_REACTIONS: dict[str, str] = {
    "poke": "startled",
    "pet": "pleased",
    "braid": "pleased",
    "near": "noticed",
    "shake": "dizzy",
    "upturn": "upturned",
    "fall_forward": "fell_forward",
    "fall_back": "fell_back",
    "fall_left": "fell_left",
    "fall_right": "fell_right",
    "settle": "calmed",
}


def _same_origin(url_a: str | None, url_b: str | None) -> bool:
    if not url_a or not url_b:
        return False
    parts_a = urlsplit(url_a)
    parts_b = urlsplit(url_b)
    return (
        bool(parts_a.scheme)
        and bool(parts_a.netloc)
        and parts_a.scheme.lower() == parts_b.scheme.lower()
        and parts_a.netloc.lower() == parts_b.netloc.lower()
    )


def _fit_utf8(text: str, limit: int = _VOICE_TEXT_MAX_BYTES) -> str:
    raw = text.strip().encode("utf-8")
    if len(raw) <= limit:
        return raw.decode("utf-8")
    cut = raw[:limit]
    while cut and (cut[-1] & 0xC0) == 0x80:
        cut = cut[:-1]
    return cut.decode("utf-8", errors="ignore")


def _token_from_request(request: wsproto.events.Request) -> str | None:
    parsed = urlsplit(request.target)
    qs = parse_qs(parsed.query)
    if qs.get("token"):
        return qs["token"][0]
    for name, value in request.headers:
        if name.lower() == b"authorization":
            scheme, _, token = value.decode("latin-1").partition(" ")
            if scheme.lower() == "bearer" and token.strip():
                return token.strip()
    return None


def _reject_http_bytes(status_code: int, reason: bytes) -> bytes:
    return (
        f"HTTP/1.1 {status_code} {reason.decode('ascii')}\r\n"
        f"Content-Length: 0\r\n"
        f"Connection: close\r\n\r\n"
    ).encode("ascii")


def _ssl_context(config: StackchanConfig) -> ssl.SSLContext | None:
    cert_path = read_env_secret(config.cert_env)
    key_path = read_env_secret(config.key_env)
    if not cert_path and not key_path:
        if config.allow_insecure_ws:
            return None
        raise ServiceError(
            "stackchan_tls_config",
            "Для Стакчана требуются TLS-сертификат и ключ (cert_env/key_env)",
            {},
        )
    if not cert_path or not key_path:
        raise ServiceError(
            "stackchan_tls_config",
            "Для TLS-режима Стакчана требуются и cert_env, и key_env",
            {},
        )
    if not Path(cert_path).is_file() or not Path(key_path).is_file():
        raise ServiceError(
            "stackchan_tls_config",
            "Не найден файл сертификата или ключа для Стакчана",
            {},
        )
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(certfile=cert_path, keyfile=key_path)
    return ctx


class _ClientSession:
    def __init__(
        self,
        server: StackchanServer,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        self._server = server
        self._reader = reader
        self._writer = writer
        self._ws = wsproto.WSConnection(wsproto.ConnectionType.SERVER)
        self._send_lock = asyncio.Lock()
        self._room_light = "full"
        self._last_pose_key: tuple[str, str] | None = None
        self._last_unread: int | None = None
        self._expected_speech_bytes: int | None = None
        self._speech_buf = bytearray()
        self._speech_task: asyncio.Task[None] | None = None
        self._text_chunks: list[str] = []
        self._text_bytes = 0
        self._speaking = False
        self._closed = False

    async def send_event(self, payload: JsonObject) -> None:
        await self._send_raw(
            wsproto.events.TextMessage(
                data=json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
            )
        )

    async def _send_raw(self, event: wsproto.events.Event) -> None:
        if self._closed:
            return
        async with self._send_lock:
            if self._closed:
                return
            data = self._ws.send(event)
            self._writer.write(data)
            await asyncio.wait_for(self._writer.drain(), timeout=_DRAIN_TIMEOUT_SECONDS)

    async def send_voice(self, text: str, wav_bytes: bytes | None = None) -> None:
        if self._closed:
            return
        clean = _fit_utf8(text)
        audio_len = len(wav_bytes) if wav_bytes is not None else 0
        header = json.dumps(
            {
                "type": "voice",
                "text": clean,
                "audio": audio_len,
                "reaction": False,
            },
            ensure_ascii=False,
            separators=(",", ":"),
        )
        async with self._send_lock:
            if self._closed:
                return
            self._writer.write(self._ws.send(wsproto.events.TextMessage(data=header)))
            if wav_bytes is not None and audio_len > 0:
                self._writer.write(
                    self._ws.send(wsproto.events.BytesMessage(data=wav_bytes))
                )
            await asyncio.wait_for(self._writer.drain(), timeout=_DRAIN_TIMEOUT_SECONDS)

    async def push_feed(self, feed: JsonObject) -> None:
        if self._closed:
            return
        presence = str(feed.get("presence_state") or "idle")
        total_open = int(cast(int, feed.get("total_open") or 0))
        if not self._speaking:
            face = presence_to_pose(presence, room_light=self._room_light)
            pose_key = (str(face["pose"]), str(face["light"]))
            if pose_key != self._last_pose_key:
                self._last_pose_key = pose_key
                await self.send_event(face)
        if total_open != self._last_unread:
            self._last_unread = total_open
            await self.send_event({"type": "unread", "count": max(0, total_open)})

    async def run(self) -> None:
        try:
            accepted = await self._handshake()
            if not accepted:
                return
            await self.send_event(
                {"type": "hello", "persona": {"name": self._server.persona_name}}
            )
            feed = self._server.latest_feed
            if feed is not None:
                await self.push_feed(feed)
            await self._read_loop()
        except (OSError, TimeoutError, asyncio.CancelledError, ProtocolError):
            pass
        finally:
            await self.close()

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._server.unregister(self)
        if self._speech_task is not None and not self._speech_task.done():
            self._speech_task.cancel()
        try:
            self._writer.close()
            await self._writer.wait_closed()
        except OSError:
            pass

    async def _handshake(self) -> bool:
        received = 0
        while True:
            chunk = await asyncio.wait_for(self._reader.read(8192), timeout=10.0)
            if not chunk:
                return False
            received += len(chunk)
            if received > MAX_HANDSHAKE_BYTES:
                self._writer.write(
                    _reject_http_bytes(431, b"Request Header Fields Too Large")
                )
                await self._writer.drain()
                return False
            self._ws.receive_data(chunk)
            for event in self._ws.events():
                if isinstance(event, wsproto.events.Request):
                    req_path = urlsplit(event.target).path
                    if req_path != self._server.ws_path:
                        self._writer.write(_reject_http_bytes(404, b"Not Found"))
                        await self._writer.drain()
                        return False
                    bearer = self._server.expected_bearer()
                    if not bearer:
                        self._writer.write(
                            _reject_http_bytes(503, b"Auth Not Configured")
                        )
                        await self._writer.drain()
                        return False
                    provided = _token_from_request(event)
                    if provided is None or not hmac.compare_digest(
                        provided.encode("utf-8"), bearer.encode("utf-8")
                    ):
                        self._writer.write(_reject_http_bytes(401, b"Unauthorized"))
                        await self._writer.drain()
                        return False
                    if not self._server.try_register(self):
                        self._writer.write(
                            _reject_http_bytes(503, b"Too Many Connections")
                        )
                        await self._writer.drain()
                        return False
                    self._writer.write(self._ws.send(wsproto.events.AcceptConnection()))
                    await self._writer.drain()
                    return True
                if isinstance(event, wsproto.events.CloseConnection):
                    return False

    async def _read_loop(self) -> None:
        ping_interval = self._server.ping_interval_seconds
        idle_timeout = self._server.idle_timeout_seconds
        last_heard = time.monotonic()
        last_ping = last_heard
        while not self._closed:
            now = time.monotonic()
            elapsed_idle = now - last_heard
            if elapsed_idle >= idle_timeout:
                return
            until_idle = idle_timeout - elapsed_idle
            until_ping = ping_interval - (now - last_ping)
            wait_timeout = (
                min(until_idle, until_ping)
                if until_ping > 0
                else min(until_idle, ping_interval)
            )
            try:
                chunk = await asyncio.wait_for(
                    self._reader.read(16384), timeout=wait_timeout
                )
            except TimeoutError:
                now = time.monotonic()
                if now - last_heard >= idle_timeout:
                    return
                if now - last_ping >= ping_interval:
                    await self._send_raw(wsproto.events.Ping())
                    last_ping = now
                continue
            if not chunk:
                break
            last_heard = time.monotonic()
            self._ws.receive_data(chunk)
            for event in self._ws.events():
                if isinstance(event, wsproto.events.Ping):
                    await self._send_raw(event.response())
                elif isinstance(event, wsproto.events.Pong):
                    continue
                elif isinstance(event, wsproto.events.CloseConnection):
                    try:
                        await self._send_raw(event.response())
                    except (OSError, ProtocolError):
                        pass
                    return
                elif isinstance(event, wsproto.events.TextMessage):
                    chunk_bytes = len(event.data.encode("utf-8"))
                    if self._text_bytes + chunk_bytes > MAX_TEXT_MESSAGE_BYTES:
                        self._text_chunks.clear()
                        self._text_bytes = 0
                        try:
                            await self._send_raw(
                                wsproto.events.CloseConnection(
                                    code=1009, reason="Message too big"
                                )
                            )
                        except (OSError, TimeoutError, ProtocolError):
                            pass
                        return
                    self._text_chunks.append(event.data)
                    self._text_bytes += chunk_bytes
                    if event.message_finished:
                        full_text = "".join(self._text_chunks)
                        self._text_chunks.clear()
                        self._text_bytes = 0
                        await self._handle_text(full_text)
                elif isinstance(event, wsproto.events.BytesMessage):
                    await self._handle_bytes(event.data)

    async def _handle_text(self, raw: str) -> None:
        try:
            msg = json.loads(raw)
        except ValueError:
            return
        if not isinstance(msg, dict):
            return
        msg_type = msg.get("type")
        if msg_type == "room":
            light = str(msg.get("light") or "bright")
            if light in {"dark", "dusk", "bright"}:
                self._room_light = light
                self._last_pose_key = None
                if self._server.latest_feed is not None:
                    await self.push_feed(self._server.latest_feed)
        elif msg_type == "touch":
            touch_name = str(msg.get("touch") or "")
            if touch_name in {"pet", "poke", "braid"} and self._server.stt_configured:
                await self.send_event(
                    {"type": "listen", "seconds": self._server.listen_seconds}
                )
            else:
                reaction = _TOUCH_REACTIONS.get(touch_name)
                if reaction is not None:
                    await self.send_event({"type": "react", "reaction": reaction})
        elif msg_type == "speech":
            size = msg.get("bytes")
            if (
                isinstance(size, bool)
                or not isinstance(size, int)
                or size < 0
                or size > MAX_SPEECH_FRAME_BYTES
            ):
                self._expected_speech_bytes = None
                self._speech_buf.clear()
                return
            self._speech_buf.clear()
            self._expected_speech_bytes = size if size > 0 else None

    async def _handle_bytes(self, data: bytes) -> None:
        expected = self._expected_speech_bytes
        if expected is None:
            return
        if len(self._speech_buf) + len(data) > MAX_SPEECH_FRAME_BYTES:
            self._speech_buf.clear()
            self._expected_speech_bytes = None
            return
        self._speech_buf.extend(data)
        if len(self._speech_buf) < expected:
            return
        wav = bytes(self._speech_buf[:expected])
        self._speech_buf.clear()
        self._expected_speech_bytes = None
        if self._speech_task is not None and not self._speech_task.done():
            return
        self._speech_task = self._server.track_task(self._process_speech(wav))

    async def _process_speech(self, wav_bytes: bytes) -> None:
        self._speaking = True
        try:
            await self.send_event(
                presence_to_pose("thinking", room_light=self._room_light)
            )
            self._last_pose_key = None
            try:
                transcript = await self._server.transcribe(wav_bytes)
            except ServiceError:
                await self.send_event(
                    presence_to_pose("degraded", room_light=self._room_light)
                )
                return
            if transcript:
                try:
                    turn_id = await self._server.submit_text(transcript)
                except Exception:
                    await self.send_event(
                        presence_to_pose("degraded", room_light=self._room_light)
                    )
                    return
                if turn_id is not None and self._server.can_reply_voice:
                    self._server.track_reply_task(
                        self._server.deliver_turn_reply(turn_id)
                    )
            if self._server.latest_feed is not None:
                self._speaking = False
                await self.push_feed(self._server.latest_feed)
            else:
                await self.send_event(
                    presence_to_pose("idle", room_light=self._room_light)
                )
        except (OSError, ProtocolError, asyncio.CancelledError):
            pass
        finally:
            self._speaking = False


class StackchanServer:
    def __init__(
        self,
        config: StackchanConfig,
        *,
        feed_reader: FeedReader,
        assistant_submitter: AssistantSubmitter,
        assistant_reader: AssistantReader | None = None,
        stt_transport=None,
        tts_transport=None,
        ping_interval_seconds: float = DEFAULT_PING_INTERVAL_SECONDS,
        idle_timeout_seconds: float = DEFAULT_IDLE_TIMEOUT_SECONDS,
    ) -> None:
        self._config = config
        self._feed_reader = feed_reader
        self._assistant_submitter = assistant_submitter
        self._assistant_reader = assistant_reader
        self._stt_transport = stt_transport
        self._tts_transport = tts_transport
        self._ping_interval_seconds = max(0.01, float(ping_interval_seconds))
        self._idle_timeout_seconds = max(0.01, float(idle_timeout_seconds))
        self._server: asyncio.Server | None = None
        self._sessions: set[_ClientSession] = set()
        self._tasks: set[asyncio.Task[None]] = set()
        self._reply_tasks: set[asyncio.Task[None]] = set()
        self.latest_feed: JsonObject | None = None
        self.bound_port: int | None = None
        self._stt_url = config.stt_url
        self._stt_token_override: str | None = None
        self._stt_token_overridden = False
        self._stt_model = config.stt_model
        self._stt_language = config.stt_language
        self._tts_url = config.tts_url
        self._tts_model = config.tts_model
        self._tts_voice = config.tts_voice
        self._ws_enabled = config.ws_enabled
        self._port = config.port
        self._persona_name = config.persona_name

    @property
    def ws_path(self) -> str:
        return self._config.ws_path

    @property
    def ws_enabled(self) -> bool:
        return self._ws_enabled

    @property
    def persona_name(self) -> str:
        return self._persona_name

    @property
    def listen_seconds(self) -> int:
        return self._config.listen_seconds

    @property
    def stt_configured(self) -> bool:
        return bool(self._stt_url)

    @property
    def stt_language(self) -> str:
        return self._stt_language

    @property
    def tts_configured(self) -> bool:
        return bool(self._tts_url)

    @property
    def can_reply_voice(self) -> bool:
        return self._assistant_reader is not None

    @property
    def client_count(self) -> int:
        return len(self._sessions)

    @property
    def ping_interval_seconds(self) -> float:
        return self._ping_interval_seconds

    @property
    def idle_timeout_seconds(self) -> float:
        return self._idle_timeout_seconds

    def configure_runtime(
        self,
        *,
        stt_url: str | None,
        stt_token: str | None,
        stt_token_managed: bool,
        stt_model: str,
        stt_language: str,
        tts_url: str | None,
        tts_model: str,
        tts_voice: str,
        ws_enabled: bool,
        port: int,
        persona_name: str,
    ) -> bool:
        prev_listener = (self._ws_enabled, self._port)
        self._stt_url = stt_url
        self._stt_token_override = stt_token
        self._stt_token_overridden = stt_token_managed
        self._stt_model = stt_model
        self._stt_language = stt_language
        self._tts_url = tts_url
        self._tts_model = tts_model
        self._tts_voice = tts_voice
        self._ws_enabled = ws_enabled
        self._port = port
        self._persona_name = persona_name
        return (self._ws_enabled, self._port) != prev_listener

    def expected_bearer(self) -> str | None:
        return read_env_secret(self._config.bearer_env)

    def _effective_stt_token(self) -> str | None:
        if self._stt_token_overridden:
            return self._stt_token_override
        return read_env_secret(self._config.stt_token_env)

    def _effective_tts_token(self) -> str | None:
        env_tok = read_env_secret(self._config.tts_token_env)
        if env_tok:
            return env_tok
        if _same_origin(self._tts_url, self._stt_url):
            return self._effective_stt_token()
        return None

    def track_task(self, coro) -> asyncio.Task[None]:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    def track_reply_task(self, coro) -> asyncio.Task[None]:
        task = self.track_task(coro)
        self._reply_tasks.add(task)
        task.add_done_callback(self._reply_tasks.discard)
        return task

    def try_register(self, session: _ClientSession) -> bool:
        if len(self._sessions) >= MAX_CLIENTS:
            return False
        self._sessions.add(session)
        return True

    def unregister(self, session: _ClientSession) -> None:
        had_sessions = bool(self._sessions)
        self._sessions.discard(session)
        if had_sessions and not self._sessions:
            for task in list(self._reply_tasks):
                if not task.done():
                    task.cancel()

    async def transcribe(self, wav_bytes: bytes, language: str | None = None) -> str:
        return await transcribe_wav(
            wav_bytes,
            url=self._stt_url,
            token=self._effective_stt_token(),
            model=self._stt_model,
            language=language or self._stt_language,
            timeout_seconds=self._config.stt_timeout_seconds,
            transport=self._stt_transport,
        )

    async def synthesize(self, text: str) -> tuple[bytes | None, str | None]:
        if not self._tts_url:
            return None, None
        try:
            wav = await synthesize_wav(
                text,
                url=self._tts_url,
                token=self._effective_tts_token(),
                model=self._tts_model,
                voice=self._tts_voice,
                timeout_seconds=self._config.stt_timeout_seconds,
                max_bytes=MAX_TTS_WAV_BYTES,
                transport=self._tts_transport,
            )
            return wav, None
        except ServiceError as exc:
            return None, exc.message

    async def speak_text(self, text: str) -> JsonObject:
        wav_bytes, tts_error = await self.synthesize(text)
        sessions = list(self._sessions)

        async def _deliver(session: _ClientSession) -> None:
            await session.send_voice(text, wav_bytes)
            if wav_bytes is not None:
                await session.send_event({"type": "spoke", "chars": len(text)})

        outcomes = await asyncio.gather(
            *(_deliver(session) for session in sessions),
            return_exceptions=True,
        )
        delivered = 0
        for session, outcome in zip(sessions, outcomes, strict=True):
            if isinstance(outcome, (OSError, ProtocolError, TimeoutError)):
                await session.close()
            elif isinstance(outcome, BaseException):
                await session.close()
            else:
                delivered += 1
        return {
            "spoken": delivered > 0 and wav_bytes is not None,
            "clients": delivered,
            "with_audio": wav_bytes is not None,
            "tts_error": tts_error,
        }

    async def submit_text(self, text: str) -> str | None:
        return await self._assistant_submitter(text)

    async def deliver_turn_reply(self, turn_id: str) -> None:
        if self._assistant_reader is None:
            return
        try:
            reply_text = await self._assistant_reader(turn_id)
            if reply_text and self._sessions:
                await self.speak_text(reply_text)
        except asyncio.CancelledError:
            raise
        except Exception:
            pass

    async def start(self) -> None:
        if not self._ws_enabled:
            return
        if not self.expected_bearer():
            raise ServiceError(
                "stackchan_auth_config",
                "Для WebSocket Стакчана требуется непустой bearer_env",
                {},
            )
        ssl_ctx = _ssl_context(self._config)
        self._server = await asyncio.start_server(
            self._accept_client,
            host=self._config.bind_host,
            port=self._port,
            ssl=ssl_ctx,
        )
        sockets = self._server.sockets
        if sockets:
            self.bound_port = int(sockets[0].getsockname()[1])

    def preflight_listener(self, ws_enabled: bool, port: int) -> None:
        if not ws_enabled:
            return
        if not self.expected_bearer():
            raise ServiceError(
                "stackchan_auth_config",
                "Для WebSocket Стакчана требуется непустой bearer_env",
                {},
            )
        _ssl_context(self._config)
        if port > 0 and (
            not self._ws_enabled or port != self._port or self.bound_port is None
        ):
            try:
                sock = socket.create_server(
                    (self._config.bind_host, port), reuse_port=False
                )
            except OSError as exc:
                raise ServiceError(
                    "stackchan_listener_failed",
                    f"Не удалось занять порт {port} для WebSocket Стакчана: {exc}",
                    {},
                ) from exc
            else:
                sock.close()

    async def restart_listener(self) -> None:
        await self.stop()
        await self.start()

    def _accept_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        session = _ClientSession(self, reader, writer)
        self.track_task(session.run())

    async def poll_and_broadcast(self) -> None:
        feed = await self._feed_reader()
        self.latest_feed = feed
        sessions = list(self._sessions)
        outcomes = await asyncio.gather(
            *(session.push_feed(feed) for session in sessions),
            return_exceptions=True,
        )
        for session, outcome in zip(sessions, outcomes, strict=True):
            if isinstance(outcome, BaseException):
                await session.close()

    async def stop(self) -> None:
        for session in list(self._sessions):
            await session.close()
        for task in list(self._tasks):
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks.clear()
        self._reply_tasks.clear()
        self._sessions.clear()
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None
        self.bound_port = None
