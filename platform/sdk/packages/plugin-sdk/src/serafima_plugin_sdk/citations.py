"""Groundedness verification and citation extraction for replies and cards."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from urllib.parse import urlsplit

_SRC_TAG_RE = re.compile(r"\[src:([^\]]+)\]")
_URL_RE = re.compile(r"https?://[^\s<>()\[\]\"']+")
_ISSUE_RE = re.compile(r"\b([A-Z][A-Z0-9]{1,15}-\d{1,8})\b")
_MR_RE = re.compile(r"(?<![A-Za-z0-9_])!(\d{1,8})\b")
_TRAILING_PUNCT = ".,;:!?)]}>"
_TECH_STANDARD_PREFIXES = frozenset(
    {
        "UTF",
        "SHA",
        "MD",
        "AES",
        "RSA",
        "TLS",
        "SSL",
        "ISO",
        "HTTP",
        "HTTPS",
        "X86",
        "ARM",
        "BASE",
        "CRC",
        "HMAC",
        "UUID",
        "EC",
        "ES",
    }
)


def _is_issue_token(token: str) -> bool:
    prefix = token.split("-", 1)[0]
    return prefix not in _TECH_STANDARD_PREFIXES


@dataclass(frozen=True)
class GroundednessReport:
    verified: tuple[str, ...]
    ungrounded: tuple[str, ...]
    grounded_ratio: float
    passed: bool
    sanitized_text: str
    has_citations: bool = False


def _normalize_url(raw: str) -> str:
    cleaned = raw.rstrip(_TRAILING_PUNCT)
    try:
        parts = urlsplit(cleaned)
    except ValueError:
        return cleaned.lower()
    host = (parts.netloc or "").lower()
    path = parts.path.rstrip("/")
    query = f"?{parts.query}" if parts.query else ""
    fragment = f"#{parts.fragment}" if parts.fragment else ""
    return f"{parts.scheme.lower()}://{host}{path}{query}{fragment}"


def extract_references(text: str) -> list[str]:
    if not text:
        return []
    found: list[str] = []
    seen: set[str] = set()

    def _add(item: str) -> None:
        cleaned = item.strip().rstrip(_TRAILING_PUNCT)
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            found.append(cleaned)

    for match in _SRC_TAG_RE.finditer(text):
        _add(match.group(1))
    for match in _URL_RE.finditer(text):
        _add(match.group(0))
    for match in _ISSUE_RE.finditer(text):
        issue = match.group(1)
        if _is_issue_token(issue):
            _add(issue)
    for match in _MR_RE.finditer(text):
        _add(f"!{match.group(1)}")
    return found


def verify_groundedness(
    text: str,
    allowed_sources: Sequence[str],
    *,
    strip_ungrounded_urls: bool = False,
    require_citations: bool = False,
) -> GroundednessReport:
    refs = extract_references(text)
    if not refs:
        return GroundednessReport(
            verified=(),
            ungrounded=(),
            grounded_ratio=0.0 if require_citations else 1.0,
            passed=not require_citations,
            sanitized_text=text,
            has_citations=False,
        )

    normalized_urls: set[str] = set()
    allowed_tokens: set[str] = set()
    for src in allowed_sources:
        if not src:
            continue
        low = src.strip().lower()
        allowed_tokens.add(low)
        for url in _URL_RE.findall(src):
            normalized_urls.add(_normalize_url(url))
        for issue in _ISSUE_RE.findall(src):
            if _is_issue_token(issue):
                allowed_tokens.add(issue.lower())
        for mr in _MR_RE.findall(src):
            allowed_tokens.add(f"!{mr}")
        for tag in _SRC_TAG_RE.findall(src):
            allowed_tokens.add(tag.strip().lower())

    verified: list[str] = []
    ungrounded: list[str] = []
    ungrounded_urls: set[str] = set()

    for ref in refs:
        low = ref.lower()
        if low.startswith(("http://", "https://")):
            norm = _normalize_url(ref)
            ok = norm in normalized_urls
            if not ok:
                ungrounded_urls.add(ref)
        else:
            ok = low in allowed_tokens
        if ok:
            verified.append(ref)
        else:
            ungrounded.append(ref)

    sanitized = text
    if strip_ungrounded_urls and ungrounded_urls:
        for url in sorted(ungrounded_urls, key=len, reverse=True):
            sanitized = sanitized.replace(url, "[unverified-link]")

    ratio = len(verified) / len(refs)
    return GroundednessReport(
        verified=tuple(verified),
        ungrounded=tuple(ungrounded),
        grounded_ratio=round(ratio, 4),
        passed=not ungrounded,
        sanitized_text=sanitized,
        has_citations=True,
    )
