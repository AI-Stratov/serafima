#!/usr/bin/env python3
"""Minimal local OpenAI-compatible STT HTTP service powered by faster-whisper."""

from __future__ import annotations

import asyncio
import io
import os
import wave

import numpy as np
import uvicorn
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from faster_whisper import WhisperModel

MAX_AUDIO_BYTES = 4 * 1024 * 1024
MODEL_NAME = os.environ.get("SERAFIMA_WHISPER_MODEL", "tiny")
COMPUTE_TYPE = os.environ.get("SERAFIMA_WHISPER_COMPUTE", "int8")
CPU_THREADS = int(os.environ.get("SERAFIMA_WHISPER_THREADS", "2"))

app = FastAPI(title="Serafima Local STT")
_model: WhisperModel | None = None
_infer_lock = asyncio.Lock()


def _get_model() -> WhisperModel:
    global _model
    if _model is None:
        _model = WhisperModel(
            MODEL_NAME,
            device="cpu",
            compute_type=COMPUTE_TYPE,
            cpu_threads=CPU_THREADS,
        )
    return _model


def _transcribe_sync(wav_bytes: bytes, language: str | None) -> str:
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as reader:
            channels = reader.getnchannels()
            sample_width = reader.getsampwidth()
            rate = reader.getframerate()
            if channels < 1 or rate < 8000 or sample_width != 2:
                raise HTTPException(status_code=400, detail="invalid wav format")
            raw_frames = reader.readframes(reader.getnframes())
    except wave.Error as exc:
        raise HTTPException(status_code=400, detail="invalid wav stream") from exc

    audio = np.frombuffer(raw_frames, dtype="<i2").astype(np.float32) / 32768.0
    if channels > 1:
        audio = audio.reshape(-1, channels).mean(axis=1)
    if rate != 16000 and audio.size > 0:
        target_len = max(1, int(round(audio.size * 16000.0 / float(rate))))
        audio = np.interp(
            np.linspace(0.0, float(audio.size - 1), num=target_len),
            np.arange(audio.size, dtype=np.float32),
            audio,
        ).astype(np.float32)

    model = _get_model()
    segments, _ = model.transcribe(
        audio,
        language=language or None,
        beam_size=1,
        vad_filter=True,
    )
    return " ".join(seg.text.strip() for seg in segments if seg.text.strip()).strip()


@app.get("/health")
async def health() -> dict[str, object]:
    return {"ok": True, "model": MODEL_NAME, "loaded": _model is not None}


@app.post("/v1/audio/transcriptions")
async def transcribe(
    file: UploadFile = File(...),
    model: str = Form("whisper-1"),
    language: str = Form("ru"),
) -> dict[str, str]:
    del model
    raw = await file.read(MAX_AUDIO_BYTES + 1)
    if len(raw) > MAX_AUDIO_BYTES:
        raise HTTPException(status_code=413, detail="audio exceeds 4MiB")
    async with _infer_lock:
        text = await asyncio.to_thread(_transcribe_sync, raw, language.strip() or None)
    return {"text": text}


if __name__ == "__main__":
    host = os.environ.get("SERAFIMA_STT_BIND_HOST", "127.0.0.1")
    port = int(os.environ.get("SERAFIMA_STT_PORT", "8791"))
    uvicorn.run(app, host=host, port=port, log_level="warning")
