"""FTS5 query sanitization and deterministic entity hint extraction."""

from __future__ import annotations

import re
from collections.abc import Sequence

from serafima_plugin_sdk.contracts.memory import extract_entity_tuples

_WORD_RE = re.compile(r"[a-zA-Zа-яА-ЯёЁ0-9]+")

MAX_FTS_TOKENS = 24
STOP_WORDS: frozenset[str] = frozenset(
    {
        "в",
        "во",
        "на",
        "и",
        "с",
        "со",
        "к",
        "ко",
        "о",
        "об",
        "у",
        "а",
        "но",
        "из",
        "от",
        "до",
        "по",
        "за",
        "не",
        "ни",
        "что",
        "как",
        "это",
        "или",
        "для",
        "при",
        "без",
        "под",
        "над",
        "про",
        "бы",
        "же",
        "ли",
        "то",
        "a",
        "an",
        "the",
        "in",
        "on",
        "at",
        "to",
        "of",
        "for",
        "by",
        "with",
        "from",
        "is",
        "are",
        "was",
        "were",
        "be",
        "or",
        "and",
        "not",
        "as",
        "it",
        "this",
        "that",
    }
)


def sanitize_fts5_query(query_text: str) -> str | None:
    """Build a syntax-safe FTS5 OR query from arbitrary user text (C++, -, quotes, NEAR)."""
    if not query_text or not query_text.strip():
        return None
    seen: set[str] = set()
    terms: list[str] = []
    for match in _WORD_RE.finditer(query_text):
        raw = match.group(0)
        lowered = raw.lower()
        if lowered in STOP_WORDS or lowered in seen:
            continue
        seen.add(lowered)
        escaped = raw.replace('"', '""')
        terms.append(f'"{escaped}"')
        if len(terms) >= MAX_FTS_TOKENS:
            break
    if not terms:
        return None
    return " OR ".join(terms)


def extract_query_entities(
    query_text: str, entity_hints: Sequence[str] = ()
) -> tuple[str, ...]:
    """Normalize explicit entity_hints and extract canonical entity keys from query_text."""
    seen: set[str] = set()
    entities: list[str] = []

    def add(canonical: str) -> None:
        norm = canonical.strip().lower()
        if norm and norm not in seen:
            seen.add(norm)
            entities.append(norm)

    for hint in entity_hints:
        add(hint)

    for etype, eid, _raw in extract_entity_tuples(query_text):
        add(f"{etype}:{eid}")

    return tuple(entities)
