"""FTS5 query sanitization and deterministic entity hint extraction."""

from __future__ import annotations

import re
from collections.abc import Sequence

_WORD_RE = re.compile(r"[a-zA-Zа-яА-ЯёЁ0-9]+")
_JIRA_ISSUE_RE = re.compile(r"(?<![A-Z0-9])([A-Z][A-Z0-9]{1,15}-\d+)\b")
_CANONICAL_REF_RE = re.compile(
    r"(?<![A-Za-z0-9_])(repo|service|issue|mr|pr):([A-Za-z0-9][A-Za-z0-9._/-]{0,127})"
)
_GITLAB_MR_URL_RE = re.compile(r"https?://[^\s/]+/([^\s?#]+?)/-/merge_requests/(\d+)\b")
_GITHUB_PR_URL_RE = re.compile(r"https?://[^\s/]+/([^/\s]+/[^/\s]+)/pull/(\d+)\b")
_MR_BANG_RE = re.compile(r"(?<![A-Za-z0-9])!(\d{1,8})\b")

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

    for match in _CANONICAL_REF_RE.finditer(query_text):
        add(f"{match.group(1)}:{match.group(2)}")
    for match in _JIRA_ISSUE_RE.finditer(query_text):
        add(f"issue:{match.group(1)}")
    for match in _GITLAB_MR_URL_RE.finditer(query_text):
        repo, iid = match.group(1), match.group(2)
        add(f"repo:{repo}")
        add(f"mr:{repo}!{iid}")
    for match in _GITHUB_PR_URL_RE.finditer(query_text):
        repo, num = match.group(1), match.group(2)
        add(f"repo:{repo}")
        add(f"pr:{repo}#{num}")
    for match in _MR_BANG_RE.finditer(query_text):
        add(f"mr:{match.group(1)}")

    return tuple(entities)
