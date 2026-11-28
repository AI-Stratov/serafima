"""Closed contracts and input validators for serafima.bridge.stackchan."""

from __future__ import annotations

import base64
import binascii
import os
import re
from dataclasses import dataclass
from typing import cast

from serafima_plugin_api import ConfigError, JsonObject, ServiceError
from serafima_plugin_sdk.connection_store import normalize_http_url

MAX_WAV_BYTES = 4 * 1024 * 1024
MAX_SPEECH_FRAME_BYTES = 2 * 1024 * 1024
MAX_TTS_WAV_BYTES = 512 * 1024
MAX_TTS_TEXT_CHARS = 500
MAX_CHUNK_B64_LEN = 32768
MAX_CHUNK_COUNT = 256
DEFAULT_LISTEN_SECONDS = 8
DEFAULT_UPLOAD_TTL_SECONDS = 120.0
DEFAULT_BEARER_ENV = "SERAFIMA_STACKCHAN_BEARER"
_ID_RE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._:-]{0,127}\Z")


@dataclass(frozen=True)
class StackchanConfig:
    ws_enabled: bool
    allow_insecure_ws: bool
    bind_host: str
    port: int
    ws_path: str
    bearer_env: str | None
    cert_env: str | None
    key_env: str | None
    poll_interval_seconds: float
    listen_seconds: int
    persona_name: str
    stt_url: str | None
    stt_token_env: str | None
    stt_model: str
    stt_language: str
    stt_timeout_seconds: float
    conversation_id: str
    connection_dir_env: str | None = None
    tts_url: str | None = None
    tts_token_env: str | None = None
    tts_model: str = "tts-1"
    tts_voice: str = "alloy"
    upload_ttl_seconds: float = DEFAULT_UPLOAD_TTL_SECONDS


@dataclass(frozen=True)
class UploadChunkRequest:
    upload_id: str
    index: int
    total: int
    chunk_b64: str


@dataclass(frozen=True)
class TranscribeRequest:
    request_id: str | None
    wav_bytes: bytes | None
    upload_id: str | None
    language: str


def _nonempty(value: object, where: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{where} должен быть непустой строкой")
    return value.strip()


def _optional_str(value: object, where: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ConfigError(f"{where} должен быть строкой или null")
    cleaned = value.strip()
    return cleaned or None


def parse_config(raw: object) -> StackchanConfig:
    if not isinstance(raw, dict):
        raise ConfigError("config должен быть объектом")
    allowed = {
        "ws_enabled",
        "allow_insecure_ws",
        "bind_host",
        "port",
        "ws_path",
        "bearer_env",
        "cert_env",
        "key_env",
        "poll_interval_seconds",
        "listen_seconds",
        "persona_name",
        "stt_url",
        "stt_token_env",
        "stt_model",
        "stt_language",
        "stt_timeout_seconds",
        "conversation_id",
        "connection_dir_env",
        "tts_url",
        "tts_token_env",
        "tts_model",
        "tts_voice",
        "upload_ttl_seconds",
    }
    unknown = set(raw) - allowed
    if unknown:
        raise ConfigError(f"неизвестные поля config: {', '.join(sorted(unknown))}")

    ws_enabled = raw.get("ws_enabled", False)
    if not isinstance(ws_enabled, bool):
        raise ConfigError("config.ws_enabled должен быть bool")
    allow_insecure_ws = raw.get("allow_insecure_ws", False)
    if not isinstance(allow_insecure_ws, bool):
        raise ConfigError("config.allow_insecure_ws должен быть bool")

    bind_host = _nonempty(raw.get("bind_host", "0.0.0.0"), "config.bind_host")
    port = raw.get("port", 0)
    if isinstance(port, bool) or not isinstance(port, int) or not 0 <= port <= 65535:
        raise ConfigError("config.port должен быть целым числом 0..65535")
    ws_path = _nonempty(raw.get("ws_path", "/stackchan/v1/ws"), "config.ws_path")
    if not ws_path.startswith("/"):
        ws_path = f"/{ws_path}"

    poll_interval = raw.get("poll_interval_seconds", 5.0)
    if (
        isinstance(poll_interval, bool)
        or not isinstance(poll_interval, (int, float))
        or poll_interval < 0.2
    ):
        raise ConfigError("config.poll_interval_seconds должен быть >= 0.2")

    listen_seconds = raw.get("listen_seconds", DEFAULT_LISTEN_SECONDS)
    if (
        isinstance(listen_seconds, bool)
        or not isinstance(listen_seconds, int)
        or not 1 <= listen_seconds <= 15
    ):
        raise ConfigError("config.listen_seconds должен быть 1..15")

    stt_timeout = raw.get("stt_timeout_seconds", 30.0)
    if (
        isinstance(stt_timeout, bool)
        or not isinstance(stt_timeout, (int, float))
        or stt_timeout <= 0
    ):
        raise ConfigError("config.stt_timeout_seconds должен быть > 0")

    upload_ttl = raw.get("upload_ttl_seconds", DEFAULT_UPLOAD_TTL_SECONDS)
    if (
        isinstance(upload_ttl, bool)
        or not isinstance(upload_ttl, (int, float))
        or upload_ttl <= 0
    ):
        raise ConfigError("config.upload_ttl_seconds должен быть > 0")

    return StackchanConfig(
        ws_enabled=ws_enabled,
        allow_insecure_ws=allow_insecure_ws,
        bind_host=bind_host,
        port=port,
        ws_path=ws_path,
        bearer_env=_optional_str(
            raw.get("bearer_env", DEFAULT_BEARER_ENV), "config.bearer_env"
        ),
        cert_env=_optional_str(raw.get("cert_env"), "config.cert_env"),
        key_env=_optional_str(raw.get("key_env"), "config.key_env"),
        poll_interval_seconds=float(poll_interval),
        listen_seconds=listen_seconds,
        persona_name=_nonempty(
            raw.get("persona_name", "Серафима"), "config.persona_name"
        ),
        stt_url=(
            normalize_http_url(
                _optional_str(raw.get("stt_url"), "config.stt_url"),
                label="config.stt_url",
                on_error=ConfigError,
            )
        ),
        stt_token_env=_optional_str(raw.get("stt_token_env"), "config.stt_token_env"),
        stt_model=_nonempty(raw.get("stt_model", "whisper-1"), "config.stt_model"),
        stt_language=_nonempty(raw.get("stt_language", "ru"), "config.stt_language"),
        stt_timeout_seconds=float(stt_timeout),
        conversation_id=_nonempty(
            raw.get("conversation_id", "default"), "config.conversation_id"
        ),
        connection_dir_env=_optional_str(
            raw.get("connection_dir_env"), "config.connection_dir_env"
        ),
        tts_url=(
            normalize_http_url(
                _optional_str(raw.get("tts_url"), "config.tts_url"),
                label="config.tts_url",
                on_error=ConfigError,
            )
        ),
        tts_token_env=_optional_str(raw.get("tts_token_env"), "config.tts_token_env"),
        tts_model=_nonempty(raw.get("tts_model", "tts-1"), "config.tts_model"),
        tts_voice=_nonempty(raw.get("tts_voice", "alloy"), "config.tts_voice"),
        upload_ttl_seconds=float(upload_ttl),
    )


def presence_to_pose(presence_state: str, *, room_light: str = "full") -> JsonObject:
    pose_map = {
        "idle": "waiting",
        "working": "working",
        "thinking": "thinking",
        "attention": "urgent",
        "degraded": "trouble",
    }
    light_map = {"dark": "low", "dusk": "soft", "bright": "full"}
    pose = pose_map.get(presence_state, "waiting")
    light = light_map.get(room_light, "full")
    return {"type": "face", "pose": pose, "light": light}


def read_env_secret(name: str | None) -> str | None:
    if not name:
        return None
    val = os.environ.get(name, "").strip()
    return val or None


def validate_wav_bytes(raw: bytes) -> bytes:
    if len(raw) < 44 or raw[:4] != b"RIFF" or raw[8:12] != b"WAVE":
        raise ServiceError("bad_request", "Ожидается корректный WAV-файл", {})
    if len(raw) > MAX_WAV_BYTES:
        raise ServiceError("bad_request", "Аудиозапись превышает допустимый размер", {})
    return raw


def decode_base64_wav(encoded: str) -> bytes:
    try:
        wav_bytes = base64.b64decode(encoded.strip(), validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ServiceError(
            "bad_request", "Аудио-данные base64 некорректны", {}
        ) from exc
    return validate_wav_bytes(wav_bytes)


def validate_chunk_input(payload: object) -> UploadChunkRequest:
    if not isinstance(payload, dict):
        raise ServiceError("bad_request", "input должен быть объектом", {})
    unknown = set(payload) - {"request_id", "upload_id", "index", "total", "data_b64"}
    if unknown:
        raise ServiceError(
            "bad_request", f"неизвестные поля input: {', '.join(sorted(unknown))}", {}
        )
    upload_id = payload.get("upload_id")
    if not isinstance(upload_id, str) or _ID_RE.fullmatch(upload_id) is None:
        raise ServiceError("bad_request", "upload_id содержит недопустимые символы", {})
    index = payload.get("index")
    total = payload.get("total")
    if (
        isinstance(total, bool)
        or not isinstance(total, int)
        or not 1 <= total <= MAX_CHUNK_COUNT
    ):
        raise ServiceError("bad_request", f"total должен быть 1..{MAX_CHUNK_COUNT}", {})
    if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < total:
        raise ServiceError("bad_request", "index должен быть 0..total-1", {})
    data_b64 = payload.get("data_b64")
    if (
        not isinstance(data_b64, str)
        or not data_b64.strip()
        or len(data_b64) > MAX_CHUNK_B64_LEN
    ):
        raise ServiceError("bad_request", "data_b64 некорректен", {})
    return UploadChunkRequest(
        upload_id=upload_id,
        index=index,
        total=total,
        chunk_b64=data_b64.strip(),
    )


def validate_transcribe_input(
    payload: object, *, default_language: str
) -> TranscribeRequest:
    if not isinstance(payload, dict):
        raise ServiceError("bad_request", "input должен быть объектом", {})
    unknown = set(payload) - {"request_id", "audio_b64", "upload_id", "language"}
    if unknown:
        raise ServiceError(
            "bad_request", f"неизвестные поля input: {', '.join(sorted(unknown))}", {}
        )
    request_id = payload.get("request_id")
    if request_id is not None and (
        not isinstance(request_id, str) or _ID_RE.fullmatch(request_id) is None
    ):
        raise ServiceError(
            "bad_request", "request_id содержит недопустимые символы", {}
        )

    audio_b64 = payload.get("audio_b64")
    upload_id = payload.get("upload_id")
    has_audio = isinstance(audio_b64, str) and bool(audio_b64.strip())
    has_upload = isinstance(upload_id, str) and bool(upload_id.strip())
    if has_audio == has_upload:
        raise ServiceError(
            "bad_request", "Нужно передать либо audio_b64, либо upload_id", {}
        )

    wav_bytes: bytes | None = None
    clean_upload_id: str | None = None
    if has_audio:
        wav_bytes = decode_base64_wav(cast(str, audio_b64))
    else:
        raw_up = cast(str, upload_id).strip()
        if _ID_RE.fullmatch(raw_up) is None:
            raise ServiceError(
                "bad_request", "upload_id содержит недопустимые символы", {}
            )
        clean_upload_id = raw_up

    lang_raw = payload.get("language", default_language)
    if not isinstance(lang_raw, str) or not 2 <= len(lang_raw.strip()) <= 16:
        raise ServiceError(
            "bad_request", "language должен быть строкой 2..16 симв.", {}
        )
    return TranscribeRequest(
        request_id=cast(str | None, request_id),
        wav_bytes=wav_bytes,
        upload_id=clean_upload_id,
        language=lang_raw.strip(),
    )


def validate_request_lookup_input(payload: object) -> str:
    if not isinstance(payload, dict) or set(payload) != {"request_id"}:
        raise ServiceError("bad_request", "Ожидается единственное поле request_id", {})
    request_id = payload.get("request_id")
    if not isinstance(request_id, str) or _ID_RE.fullmatch(request_id) is None:
        raise ServiceError(
            "bad_request", "request_id содержит недопустимые символы", {}
        )
    return request_id


def validate_speak_input(payload: object) -> tuple[str | None, str]:
    if not isinstance(payload, dict):
        raise ServiceError("bad_request", "input должен быть объектом", {})
    unknown = set(payload) - {"request_id", "text"}
    if unknown:
        raise ServiceError(
            "bad_request", f"неизвестные поля input: {', '.join(sorted(unknown))}", {}
        )
    request_id = payload.get("request_id")
    if request_id is not None and (
        not isinstance(request_id, str) or _ID_RE.fullmatch(request_id) is None
    ):
        raise ServiceError(
            "bad_request", "request_id содержит недопустимые символы", {}
        )
    text = payload.get("text")
    if (
        not isinstance(text, str)
        or not text.strip()
        or len(text.strip()) > MAX_TTS_TEXT_CHARS
    ):
        raise ServiceError(
            "bad_request",
            f"text должен быть непустой строкой до {MAX_TTS_TEXT_CHARS} симв.",
            {},
        )
    return cast(str | None, request_id), text.strip()
