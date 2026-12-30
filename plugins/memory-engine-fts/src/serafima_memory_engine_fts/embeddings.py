"""Deterministic offline semantic embedder and optional remote model.embed.v1 adapter."""

from __future__ import annotations

import hashlib
import logging
import math
import re
from collections.abc import Awaitable, Callable, Sequence
from typing import Literal, cast

from serafima_plugin_api import CallContext, JsonObject

from serafima_memory_engine_fts.query_parser import STOP_WORDS

_LOGGER = logging.getLogger(__name__)

EmbeddingMode = Literal["off", "local", "remote"]
EmbedCaller = Callable[[JsonObject, CallContext | None], Awaitable[JsonObject]]

_TOKEN_RE = re.compile(r"[a-zA-Zа-яА-ЯёЁ0-9_]{2,}")
DEFAULT_DIMENSIONS = 256


def cosine_similarity(left: Sequence[float], right: Sequence[float]) -> float:
    if not left or not right or len(left) != len(right):
        return 0.0
    dot = 0.0
    for a, b in zip(left, right, strict=True):
        dot += a * b
    return float(dot)


def _hash_feature(feature: str, dims: int) -> tuple[int, float]:
    digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
    bucket = int.from_bytes(digest[:4], "little") % dims
    sign = 1.0 if (digest[4] & 1) == 0 else -1.0
    return bucket, sign


class LocalSemanticEmbedder:
    """Zero-network hashed word + character subword n-gram embedder (RU/EN morphology)."""

    def __init__(self, dimensions: int = DEFAULT_DIMENSIONS) -> None:
        self._dims = max(64, int(dimensions))

    @property
    def dimensions(self) -> int:
        return self._dims

    def embed_one(self, text: str) -> list[float]:
        vec = [0.0] * self._dims
        if not text:
            return vec
        tokens = [
            tok
            for tok in _TOKEN_RE.findall(text.lower().replace("ё", "е"))
            if tok not in STOP_WORDS
        ]
        if not tokens:
            return vec
        for tok in tokens:
            idx, sign = _hash_feature(f"w:{tok}", self._dims)
            vec[idx] += sign * 1.4
            padded = f"<{tok}>"
            for n in (3, 4):
                if len(padded) >= n:
                    for i in range(len(padded) - n + 1):
                        sub = padded[i : i + n]
                        s_idx, s_sign = _hash_feature(f"c{n}:{sub}", self._dims)
                        vec[s_idx] += s_sign * 0.6
        norm = math.sqrt(sum(v * v for v in vec))
        if norm <= 0.0:
            return vec
        return [round(v / norm, 6) for v in vec]

    def embed_batch(self, texts: Sequence[str]) -> list[list[float]]:
        return [self.embed_one(item) for item in texts]


class RemoteEmbedder:
    """Calls optional model.embed.v1 binding; fails loudly when strict=True."""

    def __init__(
        self,
        caller: EmbedCaller,
        fallback: LocalSemanticEmbedder | None = None,
        *,
        strict: bool = False,
    ) -> None:
        self._caller = caller
        self._fallback = fallback or LocalSemanticEmbedder()
        self._strict = strict
        self.fallback_count = 0

    async def embed_batch(
        self, texts: Sequence[str], context: CallContext | None = None
    ) -> list[list[float]]:
        if not texts:
            return []
        try:
            response = await self._caller({"input": list(texts)}, context)
            raw = response.get("embeddings")
            if not isinstance(raw, list) or len(raw) != len(texts):
                raise ValueError("invalid embeddings response shape")
            out: list[list[float]] = []
            for row in raw:
                if not isinstance(row, list) or not row:
                    raise ValueError("empty embedding")
                vec = [float(x) for x in cast(list[float], row)]
                norm = math.sqrt(sum(v * v for v in vec))
                out.append([v / norm for v in vec] if norm > 0.0 else vec)
            return out
        except Exception as exc:
            if self._strict:
                raise
            self.fallback_count += 1
            _LOGGER.warning("RemoteEmbedder fallback #%d: %s", self.fallback_count, exc)
            return self._fallback.embed_batch(texts)
