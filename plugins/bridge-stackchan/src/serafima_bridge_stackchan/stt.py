"""OpenAI-compatible STT client for voice input and Stackchan."""

from __future__ import annotations

import json

import httpx
from serafima_plugin_api import ServiceError

from serafima_bridge_stackchan.contracts import validate_wav_bytes

MAX_STT_RESPONSE_BYTES = 1024 * 1024


async def transcribe_wav(
    wav_bytes: bytes,
    *,
    url: str | None,
    token: str | None,
    model: str,
    language: str,
    timeout_seconds: float = 30.0,
    transport: httpx.AsyncBaseTransport | None = None,
) -> str:
    validate_wav_bytes(wav_bytes)
    if not url:
        raise ServiceError(
            "stt_not_configured", "Голосовой сервис не настроен на сервере", {}
        )
    headers: dict[str, str] = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"

    timeout = httpx.Timeout(
        connect=10.0,
        read=timeout_seconds,
        write=timeout_seconds,
        pool=10.0,
    )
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
                data={"model": model, "language": language},
                files={"file": ("voice.wav", wav_bytes, "audio/wav")},
            ) as response:
                if 300 <= response.status_code < 400:
                    raise ServiceError(
                        "stt_unavailable",
                        "Голосовой сервис вернул перенаправление",
                        {},
                    )
                if response.status_code == 401 or response.status_code == 403:
                    raise ServiceError(
                        "stt_auth_failed",
                        "Голосовой сервис отклонил токен доступа",
                        {},
                    )
                if response.status_code >= 400:
                    raise ServiceError(
                        "stt_unavailable",
                        f"Голосовой сервис вернул HTTP {response.status_code}",
                        {},
                    )
                content_length = response.headers.get("content-length")
                if content_length is not None:
                    try:
                        if int(content_length) > MAX_STT_RESPONSE_BYTES:
                            raise ServiceError(
                                "stt_bad_response",
                                "Ответ голосового сервиса превышает 1 МиБ",
                                {},
                            )
                    except ValueError:
                        pass
                chunks = bytearray()
                async for chunk in response.aiter_bytes():
                    if len(chunks) + len(chunk) > MAX_STT_RESPONSE_BYTES:
                        raise ServiceError(
                            "stt_bad_response",
                            "Ответ голосового сервиса превышает 1 МиБ",
                            {},
                        )
                    chunks.extend(chunk)
    except httpx.TimeoutException as exc:
        raise ServiceError(
            "stt_timeout", "Голосовой сервис не ответил вовремя", {}
        ) from exc
    except httpx.HTTPError as exc:
        raise ServiceError(
            "stt_unavailable", "Не удалось связаться с голосовым сервисом", {}
        ) from exc

    try:
        payload = json.loads(bytes(chunks).decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise ServiceError(
            "stt_bad_response", "Голосовой сервис вернул некорректный JSON", {}
        ) from exc
    text = payload.get("text") if isinstance(payload, dict) else None
    if not isinstance(text, str):
        raise ServiceError(
            "stt_bad_response", "В ответе голосового сервиса нет поля text", {}
        )
    return text.strip()
