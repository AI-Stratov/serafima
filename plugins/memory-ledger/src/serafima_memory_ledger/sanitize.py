"""Ingestion Gate: Unicode sanitization, secret masking, feedback-loop guard, and entity extraction."""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections.abc import Mapping, Sequence

from serafima_plugin_sdk.contracts.memory import MEMORY_RECALL_TAG_PREFIX

_BIDI_AND_TAG_CODEPOINTS = frozenset(
    {
        0x061C,
        0x200E,
        0x200F,
        0x202A,
        0x202B,
        0x202C,
        0x202D,
        0x202E,
        0x2066,
        0x2067,
        0x2068,
        0x2069,
    }
)

_SECRET_RULES: tuple[tuple[str, re.Pattern[str], str], ...] = (
    (
        "pem_key",
        re.compile(
            r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?-----END [A-Z0-9 ]*PRIVATE KEY-----",
            re.DOTALL,
        ),
        "[MASKED_PEM_KEY]",
    ),
    (
        "url_creds",
        re.compile(r"(https?://)([^:/\s@]+):([^@/\s]+)@"),
        r"\1[MASKED_CRED]@",
    ),
    (
        "bearer_auth",
        re.compile(r"\b(Bearer|Basic)\s+[A-Za-z0-9._~+/=-]{12,}", re.IGNORECASE),
        r"\1 [MASKED_TOKEN]",
    ),
    (
        "vendor_token",
        re.compile(
            r"\b(?:"
            + "glpat"
            + r"-[A-Za-z0-9_-]{12,}|ghp_[A-Za-z0-9]{20,}|gho_[A-Za-z0-9]{20,}"
            r"|github_pat_[A-Za-z0-9_]{20,}|sk-[A-Za-z0-9_-]{16,}"
            r"|xox[baprs]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{16})\b"
        ),
        "[MASKED_TOKEN]",
    ),
    (
        "kv_secret",
        re.compile(
            r"(?i)\b(password|passwd|api_key|apikey|secret_key|access_token|private_token|client_secret)"
            r"(\s*[:=]\s*['\"]?)([^\s'\",;]{4,})(['\"]?)"
        ),
        r"\1\2[MASKED_SECRET]\4",
    ),
)

_JIRA_ISSUE_RE = re.compile(r"(?<![A-Z0-9])([A-Z][A-Z0-9]{1,15}-\d+)\b")
_CANONICAL_REF_RE = re.compile(
    r"(?<![A-Za-z0-9_])(repo|service|issue|mr|pr):([A-Za-z0-9][A-Za-z0-9._/-]{0,127})"
)
_GITLAB_MR_URL_RE = re.compile(r"https?://[^\s/]+/([^\s?#]+?)/-/merge_requests/(\d+)\b")
_GITHUB_PR_URL_RE = re.compile(r"https?://[^\s/]+/([^/\s]+/[^/\s]+)/pull/(\d+)\b")
_MR_BANG_RE = re.compile(r"(?<![A-Za-z0-9])!(\d{1,8})\b")


def strip_invisible_unicode(text: str) -> tuple[str, bool]:
    """Remove invisible Cf/bidi/tag/control characters while preserving newlines and tabs."""
    out: list[str] = []
    changed = False
    for ch in text:
        code = ord(ch)
        if code in _BIDI_AND_TAG_CODEPOINTS or 0xE0000 <= code <= 0xE007F:
            changed = True
            continue
        cat = unicodedata.category(ch)
        if cat == "Cf":
            changed = True
            continue
        if cat == "Cc" and ch not in ("\n", "\r", "\t"):
            changed = True
            continue
        out.append(ch)
    return "".join(out), changed


def mask_secrets(text: str) -> tuple[str, list[str]]:
    """Mask common credentials and private keys before append-only storage."""
    masked = text
    kinds: list[str] = []
    for kind, pattern, repl in _SECRET_RULES:
        updated, count = pattern.subn(repl, masked)
        if count > 0:
            masked = updated
            kinds.append(kind)
    return masked, kinds


def detect_feedback_loop(text: str, provenance: Mapping[str, object]) -> bool:
    """Detect recalled ContextPack markers to block feedback-loop poisoning."""
    if MEMORY_RECALL_TAG_PREFIX in text:
        return True
    for key in ("recall_tag", "recalled_from"):
        val = provenance.get(key)
        if isinstance(val, str) and val.strip():
            return True
    if provenance.get("from_memory_recall") is True:
        return True
    return False


def canonical_content_hash(body_raw: str) -> str:
    normalized = " ".join(body_raw.split())
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def compute_idempotency_key(
    source_system: str, external_id: str, revision_or_hash: str
) -> str:
    raw = f"{source_system}|{external_id}|{revision_or_hash}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def extract_entity_refs(
    body_raw: str,
    source_uri: str,
    external_id: str,
    provided: Sequence[Mapping[str, str]] | None = None,
) -> list[dict[str, str]]:
    """Deterministically extract and deduplicate entity references."""
    seen: set[tuple[str, str]] = set()
    refs: list[dict[str, str]] = []

    def add(etype: str, eid: str, raw: str) -> None:
        clean_type = etype.strip().lower()
        clean_id = eid.strip()
        if not clean_type or not clean_id:
            return
        key = (clean_type, clean_id.lower())
        if key in seen:
            return
        seen.add(key)
        refs.append(
            {"type": clean_type, "id": clean_id, "raw": raw.strip() or clean_id}
        )

    for item in provided or ():
        add(item["type"], item["id"], item.get("raw", item["id"]))

    for text in (source_uri, external_id, body_raw):
        if not text:
            continue
        for match in _CANONICAL_REF_RE.finditer(text):
            add(match.group(1), match.group(2), match.group(0))
        for match in _JIRA_ISSUE_RE.finditer(text):
            add("issue", match.group(1), match.group(1))
        for match in _GITLAB_MR_URL_RE.finditer(text):
            repo, mr_iid = match.group(1), match.group(2)
            add("repo", repo, repo)
            add("mr", f"{repo}!{mr_iid}", f"!{mr_iid}")
        for match in _GITHUB_PR_URL_RE.finditer(text):
            repo, pr_num = match.group(1), match.group(2)
            add("repo", repo, repo)
            add("pr", f"{repo}#{pr_num}", f"#{pr_num}")
        for match in _MR_BANG_RE.finditer(text):
            add("mr", match.group(1), f"!{match.group(1)}")

    return refs
