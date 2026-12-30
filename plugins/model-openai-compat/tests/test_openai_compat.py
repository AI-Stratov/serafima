from __future__ import annotations

import json

import httpx
import pytest
from serafima_plugin_api import ConfigError, ServiceError

from serafima_model_openai_compat.client import OpenAICompatClient
from serafima_model_openai_compat.config import (
    load_credential,
    parse_config,
    resolve_chat_url,
    resolve_embeddings_url,
)

BASE_CONFIG = {
    "endpoint_url": "http://127.0.0.1:11434/v1",
    "model_alias": "qwen2.5:7b",
    "ca_file": None,
    "connect_timeout_seconds": 5,
    "read_idle_timeout_seconds": 30,
    "request_deadline_seconds": 60,
    "max_concurrent_requests": 2,
    "max_request_bytes": 512000,
    "max_response_bytes": 1048576,
}


def test_keyless_config_and_url_normalization() -> None:
    cfg = parse_config(BASE_CONFIG)
    assert cfg.credential_env is None
    assert load_credential(cfg.credential_env) is None
    assert cfg.chat_endpoint_url == "http://127.0.0.1:11434/v1/chat/completions"
    assert cfg.embeddings_endpoint_url == "http://127.0.0.1:11434/v1/embeddings"
    assert cfg.resolved_embedding_model == "qwen2.5:7b"

    assert (
        resolve_chat_url("https://api.example/v1/chat/completions")
        == "https://api.example/v1/chat/completions"
    )
    assert (
        resolve_embeddings_url("https://api.example/v1/chat/completions")
        == "https://api.example/v1/embeddings"
    )
    with_override = parse_config(
        {
            **BASE_CONFIG,
            "embeddings_url": "http://127.0.0.1:11435/v1/embeddings",
            "embedding_model": "bge-m3",
        }
    )
    assert (
        with_override.embeddings_endpoint_url == "http://127.0.0.1:11435/v1/embeddings"
    )
    assert with_override.resolved_embedding_model == "bge-m3"

    with pytest.raises(ConfigError):
        parse_config({**BASE_CONFIG, "embeddings_url": "ftp://bad/url"})


@pytest.mark.asyncio
async def test_keyless_json_completion_and_embeddings() -> None:
    seen_headers: list[dict[str, str]] = []
    seen_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_headers.append(dict(request.headers))
        seen_urls.append(str(request.url))
        if request.url.path.endswith("/chat/completions"):
            return httpx.Response(
                200,
                headers={"content-type": "application/json"},
                json={
                    "model": "qwen2.5:7b",
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": "Готово"},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {
                        "prompt_tokens": 10,
                        "completion_tokens": 4,
                        "total_tokens": 14,
                    },
                },
            )
        body = json.loads(request.content.decode("utf-8"))
        assert body["model"] == "qwen2.5:7b"
        return httpx.Response(
            200,
            headers={"content-type": "application/json"},
            json={
                "model": "qwen2.5:7b",
                "data": [
                    {"index": 1, "embedding": [0.0, 1.0, 0.5]},
                    {"index": 0, "embedding": [1.0, 0.0, 0.25]},
                ],
            },
        )

    cfg = parse_config(BASE_CONFIG)
    client = OpenAICompatClient(cfg, token=None, transport=httpx.MockTransport(handler))
    try:
        res = await client.complete(
            {
                "messages": [
                    {"role": "system", "content": "You are concise."},
                    {"role": "user", "content": "Say ok"},
                ],
                "tools": [],
                "max_output_tokens": 64,
            }
        )
        assert res.output["finish_reason"] == "stop"
        assert res.output["message"]["content"] == "Готово"
        assert res.diagnostics.usage is not None
        assert res.diagnostics.usage["total_tokens"] == 14
        assert "authorization" not in seen_headers[0]
        assert seen_urls[0] == "http://127.0.0.1:11434/v1/chat/completions"

        emb = await client.embed({"input": ["первый текст", "второй текст"]})
        assert emb["dimensions"] == 3
        assert emb["embeddings"] == [[1.0, 0.0, 0.25], [0.0, 1.0, 0.5]]
        assert seen_urls[1] == "http://127.0.0.1:11434/v1/embeddings"

        with pytest.raises(ServiceError) as exc:
            await client.embed({"input": []})
        assert exc.value.code == "bad_request"
    finally:
        await client.close()
