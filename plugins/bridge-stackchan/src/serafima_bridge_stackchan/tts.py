"""OpenAI-compatible TTS client and synthetic WAV helpers for Stackchan."""

from __future__ import annotations

import array
import io
import struct
import sys
import wave

import httpx
from serafima_plugin_api import ServiceError

from serafima_bridge_stackchan.contracts import MAX_TTS_WAV_BYTES

_MIN_SAMPLE_RATE = 8000
_MAX_SAMPLE_RATE = 48000
_MAX_CHANNELS = 8


def dummy_silence_wav(duration_ms: int = 200) -> bytes:
    sample_rate = 16000
    samples = max(1, (sample_rate * duration_ms) // 1000)
    data_size = samples * 2
    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        36 + data_size,
        b"WAVE",
        b"fmt ",
        16,
        1,
        1,
        sample_rate,
        sample_rate * 2,
        2,
        16,
        b"data",
        data_size,
    )
    return header + (b"\x00\x00" * samples)


def _bad_audio(message: str) -> ServiceError:
    return ServiceError("tts_bad_audio", message, {})


def _pcm_to_mono_int16(
    frames: bytes, *, nchannels: int, sampwidth: int, nframes: int
) -> bytes:
    if sampwidth == 2 and nchannels == 1:
        return frames

    out = array.array("h")
    if sampwidth == 2:
        src = array.array("h")
        src.frombytes(frames)
        if sys.byteorder != "little":
            src.byteswap()
        for idx in range(0, len(src), nchannels):
            acc = 0
            for ch in range(nchannels):
                acc += src[idx + ch]
            sample = acc // nchannels
            out.append(max(-32768, min(32767, sample)))
    elif sampwidth == 1:
        frame_bytes = nchannels
        for idx in range(0, nframes * frame_bytes, frame_bytes):
            acc = 0
            for ch in range(nchannels):
                acc += (frames[idx + ch] - 128) << 8
            sample = acc // nchannels
            out.append(max(-32768, min(32767, sample)))
    else:
        shift = 8 if sampwidth == 3 else 16
        frame_bytes = nchannels * sampwidth
        mv = memoryview(frames)
        for base in range(0, nframes * frame_bytes, frame_bytes):
            acc = 0
            for ch in range(nchannels):
                off = base + ch * sampwidth
                val = int.from_bytes(mv[off : off + sampwidth], "little", signed=True)
                acc += val >> shift
            sample = acc // nchannels
            out.append(max(-32768, min(32767, sample)))

    if sys.byteorder != "little":
        out.byteswap()
    return out.tobytes()


def normalize_tts_wav(raw: bytes, *, max_bytes: int = MAX_TTS_WAV_BYTES) -> bytes:
    if len(raw) < 44 or raw[:4] != b"RIFF" or raw[8:12] != b"WAVE":
        raise _bad_audio("TTS-сервис вернул некорректный WAV")

    try:
        with wave.open(io.BytesIO(raw), "rb") as wf:
            comptype = wf.getcomptype()
            nchannels = wf.getnchannels()
            sampwidth = wf.getsampwidth()
            framerate = wf.getframerate()
            nframes = wf.getnframes()
            frames = wf.readframes(nframes)
    except (wave.Error, EOFError, struct.error, ValueError) as exc:
        raise _bad_audio("TTS-сервис вернул повреждённый WAV") from exc

    if (
        comptype != "NONE"
        or not 1 <= nchannels <= _MAX_CHANNELS
        or sampwidth not in (1, 2, 3, 4)
        or not _MIN_SAMPLE_RATE <= framerate <= _MAX_SAMPLE_RATE
        or nframes <= 0
        or len(frames) != nframes * nchannels * sampwidth
    ):
        raise _bad_audio("Неподдерживаемый формат WAV от TTS-сервиса")

    if sampwidth == 2 and nchannels == 1 and len(raw) == 44 + len(frames):
        normalized = raw
    else:
        mono_pcm = _pcm_to_mono_int16(
            frames, nchannels=nchannels, sampwidth=sampwidth, nframes=nframes
        )
        out_buf = io.BytesIO()
        with wave.open(out_buf, "wb") as out_wf:
            out_wf.setnchannels(1)
            out_wf.setsampwidth(2)
            out_wf.setframerate(framerate)
            out_wf.writeframes(mono_pcm)
        normalized = out_buf.getvalue()

    if len(normalized) > max_bytes:
        raise _bad_audio("Аудиоответ TTS превышает допустимый размер")
    return normalized


async def synthesize_wav(
    text: str,
    *,
    url: str | None,
    token: str | None,
    model: str,
    voice: str,
    timeout_seconds: float = 30.0,
    max_bytes: int = MAX_TTS_WAV_BYTES,
    transport: httpx.AsyncBaseTransport | None = None,
) -> bytes:
    if not url:
        raise ServiceError(
            "tts_not_configured", "Сервис синтеза речи (TTS) не настроен", {}
        )
    headers: dict[str, str] = {"Accept": "audio/wav"}
    if token:
        headers["Authorization"] = f"Bearer {token}"

    timeout = httpx.Timeout(
        connect=10.0,
        read=timeout_seconds,
        write=10.0,
        pool=10.0,
    )
    raw_limit = max(max_bytes, max_bytes * 8)
    try:
        async with httpx.AsyncClient(
            timeout=timeout,
            transport=transport,
            follow_redirects=False,
            trust_env=False,
        ) as client:
            async with client.stream(
                "POST",
                url,
                headers=headers,
                json={
                    "model": model,
                    "voice": voice,
                    "input": text,
                    "response_format": "wav",
                },
            ) as response:
                status = response.status_code
                if 300 <= status < 400:
                    raise ServiceError(
                        "tts_unavailable",
                        "TTS-сервис вернул перенаправление",
                        {},
                    )
                if status in (401, 403):
                    raise ServiceError(
                        "tts_auth_failed", "TTS-сервис отклонил токен доступа", {}
                    )
                if status >= 400:
                    raise ServiceError(
                        "tts_unavailable", f"TTS-сервис вернул HTTP {status}", {}
                    )
                content_length = response.headers.get("content-length")
                if content_length is not None and content_length.isdigit():
                    if int(content_length) > raw_limit:
                        raise _bad_audio("Аудиоответ TTS превышает допустимый размер")
                buf = bytearray()
                async for chunk in response.aiter_bytes():
                    if len(buf) + len(chunk) > raw_limit:
                        raise _bad_audio("Аудиоответ TTS превышает допустимый размер")
                    buf.extend(chunk)
    except ServiceError:
        raise
    except httpx.TimeoutException as exc:
        raise ServiceError("tts_timeout", "TTS-сервис не ответил вовремя", {}) from exc
    except httpx.HTTPError as exc:
        raise ServiceError(
            "tts_unavailable", "Не удалось связаться с TTS-сервисом", {}
        ) from exc

    return normalize_tts_wav(bytes(buf), max_bytes=max_bytes)
