"""Canonical MemoryLedger -> MemoryEngine contracts, types, and wire validators."""

from __future__ import annotations

import os
import re
import time
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal, Protocol, cast, runtime_checkable

from serafima_plugin_api import ConfigError
from serafima_plugin_api.context import JsonObject, JsonValue

from . import _allowed_keys, _exact_keys, _integer

MEMORY_RECALL_TAG_PREFIX = "serafima:recall:"
REDACTED_MARKER = "[REDACTED]"

_JIRA_ISSUE_RE = re.compile(r"(?<![A-Z0-9])([A-Z][A-Z0-9]{1,15}-\d+)\b")
_IGNORED_ISSUE_PREFIXES = frozenset(
    {
        "AES",
        "ANSI",
        "ASCII",
        "CP",
        "CVE",
        "ECDSA",
        "HMAC",
        "HTTP",
        "HTTPS",
        "IEEE",
        "ISO",
        "JWT",
        "KOI8",
        "OIDC",
        "PEP",
        "RFC",
        "RSA",
        "SAML",
        "SHA",
        "SSL",
        "TLS",
        "UTF",
        "WIN",
    }
)
_CANONICAL_REF_RE = re.compile(
    r"(?<![A-Za-z0-9_])(repo|service|issue|mr|pr):([A-Za-z0-9](?:[A-Za-z0-9._/-]{0,126}[A-Za-z0-9])?(?:[!#]\d{1,8})?)"
)
_GITLAB_MR_URL_RE = re.compile(r"https?://[^\s/]+/([^\s?#]+?)/-/merge_requests/(\d+)\b")
_GITHUB_PR_URL_RE = re.compile(r"https?://[^\s/]+/([^/\s]+/[^/\s]+)/pull/(\d+)\b")
_MR_BANG_RE = re.compile(r"(?<![A-Za-z0-9])!(\d{1,8})\b")


def extract_entity_tuples(text: str) -> list[tuple[str, str, str]]:
    """Extract raw (entity_type, entity_id, raw_match) references from text."""
    if not text:
        return []
    out: list[tuple[str, str, str]] = []
    for match in _CANONICAL_REF_RE.finditer(text):
        out.append((match.group(1), match.group(2), match.group(0)))
    for match in _JIRA_ISSUE_RE.finditer(text):
        issue = match.group(1)
        prefix = issue.split("-", 1)[0]
        if prefix in _IGNORED_ISSUE_PREFIXES:
            continue
        out.append(("issue", issue, issue))
    for match in _GITLAB_MR_URL_RE.finditer(text):
        repo, mr_iid = match.group(1), match.group(2)
        out.append(("repo", repo, repo))
        out.append(("mr", f"{repo}!{mr_iid}", f"!{mr_iid}"))
    for match in _GITHUB_PR_URL_RE.finditer(text):
        repo, pr_num = match.group(1), match.group(2)
        out.append(("repo", repo, repo))
        out.append(("pr", f"{repo}#{pr_num}", f"#{pr_num}"))
    for match in _MR_BANG_RE.finditer(text):
        out.append(("mr", match.group(1), f"!{match.group(1)}"))
    return out


UNIT_TYPES: tuple[str, ...] = ("observation", "correction", "rule", "tombstone")
TRUST_TIERS: tuple[str, ...] = (
    "user_explicit",
    "system_of_record",
    "team_peer",
    "untrusted_ext",
)
CONTENT_ROLES: tuple[str, ...] = ("human_user", "human_peer", "artifact", "system_bot")
ENGINE_STATUSES: tuple[str, ...] = ("ready", "replaying", "degraded", "failed")
CONTEXT_PRIORITIES: tuple[str, ...] = (
    "P0_RULE",
    "P1_STATE",
    "P2_VERBATIM",
    "P3_CONFLICT",
)

UnitType = Literal["observation", "correction", "rule", "tombstone"]
TrustTier = Literal["user_explicit", "system_of_record", "team_peer", "untrusted_ext"]
ContentRole = Literal["human_user", "human_peer", "artifact", "system_bot"]
ContextPriority = Literal["P0_RULE", "P1_STATE", "P2_VERBATIM", "P3_CONFLICT"]

TRUST_TIER_RANK: dict[TrustTier, int] = {
    "untrusted_ext": 0,
    "team_peer": 1,
    "system_of_record": 2,
    "user_explicit": 3,
}

TRUST_TIER_WEIGHT: dict[TrustTier, float] = {
    "user_explicit": 1.35,
    "system_of_record": 1.15,
    "team_peer": 1.0,
    "untrusted_ext": 0.55,
}

SLOT_QUOTAS: dict[ContextPriority, float] = {
    "P0_RULE": 0.20,
    "P1_STATE": 0.25,
    "P2_VERBATIM": 0.35,
    "P3_CONFLICT": 0.20,
}

DEFAULT_TOKEN_BUDGET = 2400
MIN_TOKEN_BUDGET = 64
MAX_TOKEN_BUDGET = 32000
DEFAULT_BATCH_LIMIT = 500
MAX_BATCH_LIMIT = 2000
MAX_BODY_RAW_CHARS = 32000
MAX_ENTITY_REFS = 64
MAX_ENTITY_HINTS = 32
MAX_QUERY_TEXT_CHARS = 2000
MAX_SOURCE_URI_CHARS = 1024
MAX_ID_CHARS = 256
MAX_CACHE_PAYLOAD_CHARS = 262144

_UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\Z")
_SHA256_RE = re.compile(r"[0-9a-f]{64}\Z")
_ENTITY_TYPE_RE = re.compile(r"[a-z][a-z0-9_]{0,31}\Z")
_ENTITY_HINT_RE = re.compile(r"[^\s]{1,256}\Z")


def generate_uuidv7(timestamp_ms: int | None = None) -> str:
    """Generate an RFC 9562 UUIDv7 identifier ordered by epoch milliseconds."""
    ms = time.time_ns() // 1_000_000 if timestamp_ms is None else int(timestamp_ms)
    if ms < 0:
        raise ValueError("timestamp_ms must be non-negative")
    rand_bytes = os.urandom(10)
    rand_a = int.from_bytes(rand_bytes[:2], "big") & 0x0FFF
    rand_b = int.from_bytes(rand_bytes[2:], "big") & 0x3FFFFFFFFFFFFFFF
    raw_int = (
        ((ms & 0xFFFFFFFFFFFF) << 80)
        | (0x7 << 76)
        | (rand_a << 64)
        | (0x2 << 62)
        | rand_b
    )
    hex_str = f"{raw_int:032x}"
    return (
        f"{hex_str[0:8]}-{hex_str[8:12]}-{hex_str[12:16]}-"
        f"{hex_str[16:20]}-{hex_str[20:32]}"
    )


def estimate_tokens(text: str) -> int:
    """Deterministic UTF-8 byte approximation (~4 bytes/token) for mixed RU/EN/code."""
    if not text:
        return 0
    return max(1, (len(text.encode("utf-8")) + 3) // 4)


def make_recall_tag(engine_id: str, as_of_seq: int) -> str:
    return f"{MEMORY_RECALL_TAG_PREFIX}{engine_id}:seq={as_of_seq}"


def trust_tier_allowed(tier: TrustTier, min_tier: TrustTier) -> bool:
    return TRUST_TIER_RANK[tier] >= TRUST_TIER_RANK[min_tier]


def canonical_entity_key(ref: Mapping[str, str]) -> str:
    return f"{ref['type'].strip().lower()}:{ref['id'].strip().lower()}"


def _nonempty_str(value: object, where: str, maximum: int = MAX_ID_CHARS) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise ConfigError(f"{where} должен быть непустой строкой длиной 1..{maximum}")
    return value


def _optional_str(value: object, where: str, maximum: int = MAX_ID_CHARS) -> str | None:
    if value is None:
        return None
    return _nonempty_str(value, where, maximum)


def _nonneg_int(value: object, where: str) -> int:
    number = _integer(value, where)
    if number < 0:
        raise ConfigError(f"{where} должен быть неотрицательным целым числом")
    return number


def _pos_int(value: object, where: str) -> int:
    number = _integer(value, where)
    if number <= 0:
        raise ConfigError(f"{where} должен быть положительным целым числом")
    return number


def _optional_nonneg_int(value: object, where: str) -> int | None:
    if value is None:
        return None
    return _nonneg_int(value, where)


def _float_num(value: object, where: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"{where} должен быть числом")
    return float(value)


def _check_enum(value: object, allowed: tuple[str, ...], where: str) -> str:
    if not isinstance(value, str) or value not in allowed:
        raise ConfigError(f"{where} должен быть одним из: {', '.join(allowed)}")
    return value


def _validate_entity_refs(value: object, where: str) -> tuple[dict[str, str], ...]:
    if not isinstance(value, list) or len(value) > MAX_ENTITY_REFS:
        raise ConfigError(f"{where} должен быть списком не длиннее {MAX_ENTITY_REFS}")
    refs: list[dict[str, str]] = []
    for idx, entry in enumerate(value):
        if not isinstance(entry, dict):
            raise ConfigError(f"{where}[{idx}] должен быть объектом")
        _allowed_keys(
            cast(dict[object, object], entry),
            {"type", "id", "raw"},
            f"{where}[{idx}]",
        )
        if "type" not in entry or "id" not in entry:
            raise ConfigError(f"{where}[{idx}] должен содержать type и id")
        etype = _nonempty_str(entry["type"], f"{where}[{idx}].type", 32).lower()
        if _ENTITY_TYPE_RE.fullmatch(etype) is None:
            raise ConfigError(f"{where}[{idx}].type имеет недопустимый формат")
        eid = _nonempty_str(entry["id"], f"{where}[{idx}].id", 200)
        raw_val = entry.get("raw", eid)
        raw_str = _nonempty_str(raw_val, f"{where}[{idx}].raw", 256)
        refs.append({"type": etype, "id": eid, "raw": raw_str})
    return tuple(refs)


def _validate_provenance(value: object, where: str) -> dict[str, object]:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    if len(value) > 64:
        raise ConfigError(f"{where} содержит слишком много ключей")
    cleaned: dict[str, object] = {}
    for key, val in value.items():
        if not isinstance(key, str) or not key or len(key) > 64:
            raise ConfigError(f"{where}: ключ должен быть непустой строкой <= 64")
        if not isinstance(val, (str, int, float, bool)) and val is not None:
            raise ConfigError(
                f"{where}.{key} должен быть примитивом (str, int, float, bool, null)"
            )
        cleaned[key] = val
    return cleaned


@dataclass(frozen=True)
class MemoryUnit:
    seq: int
    unit_id: str
    unit_type: UnitType
    occurred_at: int
    observed_at: int
    valid_until: int | None
    trust_tier: TrustTier
    content_role: ContentRole
    source_system: str
    source_uri: str
    external_id: str
    author_id: str | None
    idempotency_key: str
    content_hash: str
    target_unit_id: str | None
    supersedes_key: str | None
    entity_refs: tuple[dict[str, str], ...]
    provenance: dict[str, object]
    body_raw: str

    def to_json(self) -> JsonObject:
        return {
            "seq": self.seq,
            "unit_id": self.unit_id,
            "unit_type": self.unit_type,
            "occurred_at": self.occurred_at,
            "observed_at": self.observed_at,
            "valid_until": self.valid_until,
            "trust_tier": self.trust_tier,
            "content_role": self.content_role,
            "source_system": self.source_system,
            "source_uri": self.source_uri,
            "external_id": self.external_id,
            "author_id": self.author_id,
            "idempotency_key": self.idempotency_key,
            "content_hash": self.content_hash,
            "target_unit_id": self.target_unit_id,
            "supersedes_key": self.supersedes_key,
            "entity_refs": [cast(JsonValue, dict(ref)) for ref in self.entity_refs],
            "provenance": cast(JsonObject, dict(self.provenance)),
            "body_raw": self.body_raw,
        }

    @classmethod
    def from_json(cls, raw: object, where: str = "unit") -> MemoryUnit:
        checked = validate_memory_unit(raw, where)
        return cls(
            seq=cast(int, checked["seq"]),
            unit_id=cast(str, checked["unit_id"]),
            unit_type=cast(UnitType, checked["unit_type"]),
            occurred_at=cast(int, checked["occurred_at"]),
            observed_at=cast(int, checked["observed_at"]),
            valid_until=cast(int | None, checked["valid_until"]),
            trust_tier=cast(TrustTier, checked["trust_tier"]),
            content_role=cast(ContentRole, checked["content_role"]),
            source_system=cast(str, checked["source_system"]),
            source_uri=cast(str, checked["source_uri"]),
            external_id=cast(str, checked["external_id"]),
            author_id=cast(str | None, checked["author_id"]),
            idempotency_key=cast(str, checked["idempotency_key"]),
            content_hash=cast(str, checked["content_hash"]),
            target_unit_id=cast(str | None, checked["target_unit_id"]),
            supersedes_key=cast(str | None, checked["supersedes_key"]),
            entity_refs=tuple(
                dict(ref)
                for ref in cast("list[dict[str, str]]", checked["entity_refs"])
            ),
            provenance=dict(cast("dict[str, object]", checked["provenance"])),
            body_raw=cast(str, checked["body_raw"]),
        )


@dataclass(frozen=True)
class QueryRequest:
    query_text: str
    token_budget: int = DEFAULT_TOKEN_BUDGET
    as_of_ts: int | None = None
    entity_hints: tuple[str, ...] = ()
    min_trust_tier: TrustTier = "team_peer"
    include_conflicts: bool = True

    def to_json(self) -> JsonObject:
        return {
            "query_text": self.query_text,
            "token_budget": self.token_budget,
            "as_of_ts": self.as_of_ts,
            "entity_hints": list(self.entity_hints),
            "min_trust_tier": self.min_trust_tier,
            "include_conflicts": self.include_conflicts,
        }

    @classmethod
    def from_json(cls, raw: object, where: str = "query") -> QueryRequest:
        checked = validate_memory_query_input(raw, where)
        return cls(
            query_text=cast(str, checked["query_text"]),
            token_budget=cast(int, checked["token_budget"]),
            as_of_ts=cast(int | None, checked["as_of_ts"]),
            entity_hints=tuple(cast("list[str]", checked["entity_hints"])),
            min_trust_tier=cast(TrustTier, checked["min_trust_tier"]),
            include_conflicts=cast(bool, checked["include_conflicts"]),
        )


@dataclass(frozen=True)
class ContextItem:
    priority: ContextPriority
    text: str
    token_count: int
    unit_ids: tuple[str, ...]
    source_uris: tuple[str, ...]
    occurred_at: int
    trust_tier: TrustTier
    score: float

    def to_json(self) -> JsonObject:
        return {
            "priority": self.priority,
            "text": self.text,
            "token_count": self.token_count,
            "unit_ids": list(self.unit_ids),
            "source_uris": list(self.source_uris),
            "occurred_at": self.occurred_at,
            "trust_tier": self.trust_tier,
            "score": self.score,
        }


@dataclass(frozen=True)
class ContextPack:
    engine_id: str
    as_of_seq: int
    token_budget: int
    tokens_used: int
    items: tuple[ContextItem, ...]
    dropped_candidates: int
    recall_tag: str

    def to_json(self) -> JsonObject:
        return {
            "engine_id": self.engine_id,
            "as_of_seq": self.as_of_seq,
            "token_budget": self.token_budget,
            "tokens_used": self.tokens_used,
            "items": [item.to_json() for item in self.items],
            "dropped_candidates": self.dropped_candidates,
            "recall_tag": self.recall_tag,
        }


@runtime_checkable
class MemoryEngine(Protocol):
    """Contract implemented by all disposable memory projections over MemoryLedger."""

    engine_id: str
    schema_version: int

    def reset_projection(self) -> None:
        """Delete only projection tables; never touch MemoryLedger or extraction_cache."""
        ...

    def apply_batch(
        self, units: Sequence[MemoryUnit], mode: Literal["live", "replay"]
    ) -> int:
        """Idempotently apply ordered batch of units. Returns new last_applied_seq."""
        ...

    def consolidate(self, max_llm_tokens: int, max_wall_sec: float) -> dict[str, int]:
        """Run bounded sleep-time consolidation. No-op for deterministic Engine A."""
        ...

    def query(self, req: QueryRequest) -> ContextPack:
        """Build ContextPack strictly within req.token_budget with full provenance."""
        ...

    def inspect_entity(self, canonical_entity_id: str) -> dict[str, object]:
        """Return human-readable entity state dump with unit_id trace."""
        ...


def validate_memory_unit(value: object, where: str = "unit") -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(
        value,
        {
            "seq",
            "unit_id",
            "unit_type",
            "occurred_at",
            "observed_at",
            "valid_until",
            "trust_tier",
            "content_role",
            "source_system",
            "source_uri",
            "external_id",
            "author_id",
            "idempotency_key",
            "content_hash",
            "target_unit_id",
            "supersedes_key",
            "entity_refs",
            "provenance",
            "body_raw",
        },
        where,
    )
    _pos_int(value["seq"], f"{where}.seq")
    _nonempty_str(value["unit_id"], f"{where}.unit_id", 128)
    _check_enum(value["unit_type"], UNIT_TYPES, f"{where}.unit_type")
    _nonneg_int(value["occurred_at"], f"{where}.occurred_at")
    _nonneg_int(value["observed_at"], f"{where}.observed_at")
    _optional_nonneg_int(value["valid_until"], f"{where}.valid_until")
    _check_enum(value["trust_tier"], TRUST_TIERS, f"{where}.trust_tier")
    _check_enum(value["content_role"], CONTENT_ROLES, f"{where}.content_role")
    _nonempty_str(value["source_system"], f"{where}.source_system", 64)
    _nonempty_str(value["source_uri"], f"{where}.source_uri", MAX_SOURCE_URI_CHARS)
    _nonempty_str(value["external_id"], f"{where}.external_id", MAX_ID_CHARS)
    _optional_str(value["author_id"], f"{where}.author_id", MAX_ID_CHARS)
    _nonempty_str(value["idempotency_key"], f"{where}.idempotency_key", 128)
    _nonempty_str(value["content_hash"], f"{where}.content_hash", 128)
    _optional_str(value["target_unit_id"], f"{where}.target_unit_id", 128)
    _optional_str(value["supersedes_key"], f"{where}.supersedes_key", MAX_ID_CHARS)
    _validate_entity_refs(value["entity_refs"], f"{where}.entity_refs")
    _validate_provenance(value["provenance"], f"{where}.provenance")
    _nonempty_str(value["body_raw"], f"{where}.body_raw", MAX_BODY_RAW_CHARS)
    return cast(JsonObject, value)


def validate_memory_append_input(value: object, where: str = "input") -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    allowed = {
        "unit_type",
        "occurred_at",
        "valid_until",
        "trust_tier",
        "content_role",
        "source_system",
        "source_uri",
        "external_id",
        "author_id",
        "idempotency_key",
        "target_unit_id",
        "supersedes_key",
        "entity_refs",
        "provenance",
        "body_raw",
    }
    _allowed_keys(cast(dict[object, object], value), allowed, where)
    required = {
        "unit_type",
        "trust_tier",
        "content_role",
        "source_system",
        "source_uri",
        "external_id",
        "body_raw",
    }
    missing = required - set(map(str, value))
    if missing:
        raise ConfigError(
            f"{where}: отсутствуют обязательные поля: {', '.join(sorted(missing))}"
        )
    unit_type = _check_enum(value["unit_type"], UNIT_TYPES, f"{where}.unit_type")
    _check_enum(value["trust_tier"], TRUST_TIERS, f"{where}.trust_tier")
    _check_enum(value["content_role"], CONTENT_ROLES, f"{where}.content_role")
    _nonempty_str(value["source_system"], f"{where}.source_system", 64)
    _nonempty_str(value["source_uri"], f"{where}.source_uri", MAX_SOURCE_URI_CHARS)
    _nonempty_str(value["external_id"], f"{where}.external_id", MAX_ID_CHARS)
    body_raw = _nonempty_str(value["body_raw"], f"{where}.body_raw", MAX_BODY_RAW_CHARS)
    occurred_at = value.get("occurred_at")
    if occurred_at is not None:
        _nonneg_int(occurred_at, f"{where}.occurred_at")
    valid_until = value.get("valid_until")
    if valid_until is not None:
        _nonneg_int(valid_until, f"{where}.valid_until")
    _optional_str(value.get("author_id"), f"{where}.author_id", MAX_ID_CHARS)
    _optional_str(value.get("idempotency_key"), f"{where}.idempotency_key", 128)
    target_unit_id = _optional_str(
        value.get("target_unit_id"), f"{where}.target_unit_id", 128
    )
    if unit_type == "tombstone" and target_unit_id is None:
        raise ConfigError(f"{where}: для unit_type=tombstone требуется target_unit_id")
    _optional_str(value.get("supersedes_key"), f"{where}.supersedes_key", MAX_ID_CHARS)
    if "entity_refs" in value and value["entity_refs"] is not None:
        _validate_entity_refs(value["entity_refs"], f"{where}.entity_refs")
    if "provenance" in value and value["provenance"] is not None:
        _validate_provenance(value["provenance"], f"{where}.provenance")
    _ = body_raw
    return cast(JsonObject, value)


def validate_memory_append_output(value: object, where: str = "output") -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"unit", "deduplicated"}, where)
    validate_memory_unit(value["unit"], f"{where}.unit")
    if not isinstance(value["deduplicated"], bool):
        raise ConfigError(f"{where}.deduplicated должен быть булевым")
    return cast(JsonObject, value)


def validate_memory_read_batch_input(value: object, where: str = "input") -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _allowed_keys(cast(dict[object, object], value), {"after_seq", "limit"}, where)
    after_seq = value.get("after_seq", 0)
    _nonneg_int(after_seq, f"{where}.after_seq")
    limit = value.get("limit", DEFAULT_BATCH_LIMIT)
    limit_int = _pos_int(limit, f"{where}.limit")
    if limit_int > MAX_BATCH_LIMIT:
        raise ConfigError(f"{where}.limit не может превышать {MAX_BATCH_LIMIT}")
    return {"after_seq": cast(int, after_seq), "limit": limit_int}


def validate_memory_read_batch_output(
    value: object, where: str = "output"
) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"units", "next_after_seq", "has_more", "head_seq"}, where)
    units = value["units"]
    if not isinstance(units, list):
        raise ConfigError(f"{where}.units должен быть массивом")
    prev_seq = 0
    for idx, row in enumerate(units):
        validate_memory_unit(row, f"{where}.units[{idx}]")
        seq = cast(int, row["seq"])
        if seq <= prev_seq:
            raise ConfigError(f"{where}.units[{idx}].seq должен строго возрастать")
        prev_seq = seq
    _nonneg_int(value["next_after_seq"], f"{where}.next_after_seq")
    _nonneg_int(value["head_seq"], f"{where}.head_seq")
    if not isinstance(value["has_more"], bool):
        raise ConfigError(f"{where}.has_more должен быть булевым")
    return cast(JsonObject, value)


def validate_memory_get_input(value: object, where: str = "input") -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"unit_id"}, where)
    _nonempty_str(value["unit_id"], f"{where}.unit_id", 128)
    return cast(JsonObject, value)


def validate_memory_get_output(value: object, where: str = "output") -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"found", "unit"}, where)
    if not isinstance(value["found"], bool):
        raise ConfigError(f"{where}.found должен быть булевым")
    if value["found"]:
        validate_memory_unit(value["unit"], f"{where}.unit")
    elif value["unit"] is not None:
        raise ConfigError(f"{where}.unit должен быть null при found=false")
    return cast(JsonObject, value)


def validate_memory_redact_input(value: object, where: str = "input") -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _allowed_keys(
        cast(dict[object, object], value),
        {"request_id", "target_unit_id", "reason", "author_id"},
        where,
    )
    if "target_unit_id" not in value or "reason" not in value:
        raise ConfigError(f"{where}: требуются target_unit_id и reason")
    _optional_str(value.get("request_id"), f"{where}.request_id", 128)
    _nonempty_str(value["target_unit_id"], f"{where}.target_unit_id", 128)
    _nonempty_str(value["reason"], f"{where}.reason", 500)
    _optional_str(value.get("author_id"), f"{where}.author_id", MAX_ID_CHARS)
    return cast(JsonObject, value)


def validate_memory_redact_output(value: object, where: str = "output") -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"redacted_unit_id", "tombstone_unit"}, where)
    _nonempty_str(value["redacted_unit_id"], f"{where}.redacted_unit_id", 128)
    validate_memory_unit(value["tombstone_unit"], f"{where}.tombstone_unit")
    return cast(JsonObject, value)


def validate_engine_cursor_get_input(value: object, where: str = "input") -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"engine_id"}, where)
    _nonempty_str(value["engine_id"], f"{where}.engine_id", 128)
    return cast(JsonObject, value)


def validate_engine_cursor_update_input(
    value: object, where: str = "input"
) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _allowed_keys(
        cast(dict[object, object], value),
        {
            "engine_id",
            "schema_version",
            "last_applied_seq",
            "watermark_ts",
            "status",
            "config_hash",
            "error_detail",
        },
        where,
    )
    required = {
        "engine_id",
        "schema_version",
        "last_applied_seq",
        "watermark_ts",
        "status",
        "config_hash",
    }
    missing = required - set(map(str, value))
    if missing:
        raise ConfigError(
            f"{where}: отсутствуют обязательные поля: {', '.join(sorted(missing))}"
        )
    _nonempty_str(value["engine_id"], f"{where}.engine_id", 128)
    _pos_int(value["schema_version"], f"{where}.schema_version")
    _nonneg_int(value["last_applied_seq"], f"{where}.last_applied_seq")
    _nonneg_int(value["watermark_ts"], f"{where}.watermark_ts")
    _check_enum(value["status"], ENGINE_STATUSES, f"{where}.status")
    _nonempty_str(value["config_hash"], f"{where}.config_hash", 128)
    _optional_str(value.get("error_detail"), f"{where}.error_detail", 2000)
    return cast(JsonObject, value)


def validate_engine_cursor_output(value: object, where: str = "output") -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"found", "cursor"}, where)
    if not isinstance(value["found"], bool):
        raise ConfigError(f"{where}.found должен быть булевым")
    if value["found"]:
        cursor = value["cursor"]
        if not isinstance(cursor, dict):
            raise ConfigError(f"{where}.cursor должен быть объектом")
        _exact_keys(
            cursor,
            {
                "engine_id",
                "schema_version",
                "last_applied_seq",
                "watermark_ts",
                "status",
                "config_hash",
                "error_detail",
            },
            f"{where}.cursor",
        )
        _nonempty_str(cursor["engine_id"], f"{where}.cursor.engine_id", 128)
        _pos_int(cursor["schema_version"], f"{where}.cursor.schema_version")
        _nonneg_int(cursor["last_applied_seq"], f"{where}.cursor.last_applied_seq")
        _nonneg_int(cursor["watermark_ts"], f"{where}.cursor.watermark_ts")
        _check_enum(cursor["status"], ENGINE_STATUSES, f"{where}.cursor.status")
        _nonempty_str(cursor["config_hash"], f"{where}.cursor.config_hash", 128)
        _optional_str(cursor["error_detail"], f"{where}.cursor.error_detail", 2000)
    elif value["cursor"] is not None:
        raise ConfigError(f"{where}.cursor должен быть null при found=false")
    return cast(JsonObject, value)


def validate_extraction_cache_get_input(
    value: object, where: str = "input"
) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(
        value,
        {"content_hash", "extractor_kind", "model_id", "prompt_version"},
        where,
    )
    _nonempty_str(value["content_hash"], f"{where}.content_hash", 128)
    _nonempty_str(value["extractor_kind"], f"{where}.extractor_kind", 64)
    _nonempty_str(value["model_id"], f"{where}.model_id", 128)
    _nonempty_str(value["prompt_version"], f"{where}.prompt_version", 64)
    return cast(JsonObject, value)


def validate_extraction_cache_put_input(
    value: object, where: str = "input"
) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _allowed_keys(
        cast(dict[object, object], value),
        {
            "content_hash",
            "extractor_kind",
            "model_id",
            "prompt_version",
            "payload_b64",
            "token_cost_in",
            "token_cost_out",
        },
        where,
    )
    required = {
        "content_hash",
        "extractor_kind",
        "model_id",
        "prompt_version",
        "payload_b64",
    }
    missing = required - set(map(str, value))
    if missing:
        raise ConfigError(
            f"{where}: отсутствуют обязательные поля: {', '.join(sorted(missing))}"
        )
    _nonempty_str(value["content_hash"], f"{where}.content_hash", 128)
    _nonempty_str(value["extractor_kind"], f"{where}.extractor_kind", 64)
    _nonempty_str(value["model_id"], f"{where}.model_id", 128)
    _nonempty_str(value["prompt_version"], f"{where}.prompt_version", 64)
    _nonempty_str(value["payload_b64"], f"{where}.payload_b64", MAX_CACHE_PAYLOAD_CHARS)
    _nonneg_int(value.get("token_cost_in", 0), f"{where}.token_cost_in")
    _nonneg_int(value.get("token_cost_out", 0), f"{where}.token_cost_out")
    return cast(JsonObject, value)


def validate_extraction_cache_output(
    value: object, where: str = "output"
) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"found", "cache_key", "payload_b64"}, where)
    if not isinstance(value["found"], bool):
        raise ConfigError(f"{where}.found должен быть булевым")
    _nonempty_str(value["cache_key"], f"{where}.cache_key", 128)
    _optional_str(value["payload_b64"], f"{where}.payload_b64", MAX_CACHE_PAYLOAD_CHARS)
    return cast(JsonObject, value)


def validate_memory_query_input(value: object, where: str = "input") -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _allowed_keys(
        cast(dict[object, object], value),
        {
            "query_text",
            "token_budget",
            "as_of_ts",
            "entity_hints",
            "min_trust_tier",
            "include_conflicts",
        },
        where,
    )
    if "query_text" not in value:
        raise ConfigError(f"{where}: требуется query_text")
    query_text = _nonempty_str(
        value["query_text"], f"{where}.query_text", MAX_QUERY_TEXT_CHARS
    )
    token_budget = value.get("token_budget", DEFAULT_TOKEN_BUDGET)
    budget_int = _pos_int(token_budget, f"{where}.token_budget")
    if not MIN_TOKEN_BUDGET <= budget_int <= MAX_TOKEN_BUDGET:
        raise ConfigError(
            f"{where}.token_budget должен быть {MIN_TOKEN_BUDGET}..{MAX_TOKEN_BUDGET}"
        )
    as_of_ts = _optional_nonneg_int(value.get("as_of_ts"), f"{where}.as_of_ts")
    raw_hints = value.get("entity_hints", [])
    if not isinstance(raw_hints, list) or len(raw_hints) > MAX_ENTITY_HINTS:
        raise ConfigError(
            f"{where}.entity_hints должен быть списком до {MAX_ENTITY_HINTS}"
        )
    hints: list[str] = []
    for idx, hint in enumerate(raw_hints):
        if not isinstance(hint, str) or _ENTITY_HINT_RE.fullmatch(hint) is None:
            raise ConfigError(
                f"{where}.entity_hints[{idx}] должен быть непустым идентификатором"
            )
        hints.append(hint)
    min_trust_tier = _check_enum(
        value.get("min_trust_tier", "team_peer"),
        TRUST_TIERS,
        f"{where}.min_trust_tier",
    )
    include_conflicts = value.get("include_conflicts", True)
    if not isinstance(include_conflicts, bool):
        raise ConfigError(f"{where}.include_conflicts должен быть булевым")
    return {
        "query_text": query_text,
        "token_budget": budget_int,
        "as_of_ts": as_of_ts,
        "entity_hints": cast("list[JsonValue]", hints),
        "min_trust_tier": min_trust_tier,
        "include_conflicts": include_conflicts,
    }


def validate_context_item(value: object, where: str = "item") -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(
        value,
        {
            "priority",
            "text",
            "token_count",
            "unit_ids",
            "source_uris",
            "occurred_at",
            "trust_tier",
            "score",
        },
        where,
    )
    _check_enum(value["priority"], CONTEXT_PRIORITIES, f"{where}.priority")
    _nonempty_str(value["text"], f"{where}.text", MAX_BODY_RAW_CHARS)
    _pos_int(value["token_count"], f"{where}.token_count")
    for field in ("unit_ids", "source_uris"):
        arr = value[field]
        if (
            not isinstance(arr, list)
            or not arr
            or not all(isinstance(elem, str) and elem.strip() for elem in arr)
        ):
            raise ConfigError(f"{where}.{field} должен быть непустым списком строк")
    _nonneg_int(value["occurred_at"], f"{where}.occurred_at")
    _check_enum(value["trust_tier"], TRUST_TIERS, f"{where}.trust_tier")
    _float_num(value["score"], f"{where}.score")
    return cast(JsonObject, value)


def validate_context_pack_output(value: object, where: str = "output") -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(
        value,
        {
            "engine_id",
            "as_of_seq",
            "token_budget",
            "tokens_used",
            "items",
            "dropped_candidates",
            "recall_tag",
        },
        where,
    )
    _nonempty_str(value["engine_id"], f"{where}.engine_id", 128)
    _nonneg_int(value["as_of_seq"], f"{where}.as_of_seq")
    budget = _pos_int(value["token_budget"], f"{where}.token_budget")
    used = _nonneg_int(value["tokens_used"], f"{where}.tokens_used")
    _nonneg_int(value["dropped_candidates"], f"{where}.dropped_candidates")
    recall_tag = _nonempty_str(value["recall_tag"], f"{where}.recall_tag", 256)
    if not recall_tag.startswith(MEMORY_RECALL_TAG_PREFIX):
        raise ConfigError(
            f"{where}.recall_tag должен начинаться с {MEMORY_RECALL_TAG_PREFIX}"
        )
    items = value["items"]
    if not isinstance(items, list):
        raise ConfigError(f"{where}.items должен быть массивом")
    total_tokens = 0
    for idx, item in enumerate(items):
        validate_context_item(item, f"{where}.items[{idx}]")
        total_tokens += cast(int, item["token_count"])
    if used != total_tokens:
        raise ConfigError(
            f"{where}.tokens_used ({used}) не совпадает с суммой item.token_count ({total_tokens})"
        )
    if used > budget:
        raise ConfigError(
            f"{where}.tokens_used ({used}) превышает token_budget ({budget})"
        )
    return cast(JsonObject, value)


def validate_memory_inspect_entity_input(
    value: object, where: str = "input"
) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"canonical_entity_id"}, where)
    _nonempty_str(value["canonical_entity_id"], f"{where}.canonical_entity_id", 256)
    return cast(JsonObject, value)


def validate_memory_inspect_entity_output(
    value: object, where: str = "output"
) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(
        value,
        {
            "canonical_entity_id",
            "engine_id",
            "as_of_seq",
            "active_rules",
            "observations",
            "unit_ids",
        },
        where,
    )
    _nonempty_str(value["canonical_entity_id"], f"{where}.canonical_entity_id", 256)
    _nonempty_str(value["engine_id"], f"{where}.engine_id", 128)
    _nonneg_int(value["as_of_seq"], f"{where}.as_of_seq")
    for field in ("active_rules", "observations"):
        if not isinstance(value[field], list):
            raise ConfigError(f"{where}.{field} должен быть массивом")
    if not isinstance(value["unit_ids"], list) or not all(
        isinstance(uid, str) and uid for uid in value["unit_ids"]
    ):
        raise ConfigError(f"{where}.unit_ids должен быть списком строк")
    return cast(JsonObject, value)


def validate_memory_sync_output(value: object, where: str = "output") -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"engine_id", "applied_units", "last_applied_seq"}, where)
    _nonempty_str(value["engine_id"], f"{where}.engine_id", 128)
    _nonneg_int(value["applied_units"], f"{where}.applied_units")
    _nonneg_int(value["last_applied_seq"], f"{where}.last_applied_seq")
    return cast(JsonObject, value)


def validate_memory_replay_output(value: object, where: str = "output") -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(
        value,
        {"engine_id", "replayed_units", "last_applied_seq", "elapsed_ms"},
        where,
    )
    _nonempty_str(value["engine_id"], f"{where}.engine_id", 128)
    _nonneg_int(value["replayed_units"], f"{where}.replayed_units")
    _nonneg_int(value["last_applied_seq"], f"{where}.last_applied_seq")
    _nonneg_int(value["elapsed_ms"], f"{where}.elapsed_ms")
    return cast(JsonObject, value)


MEMORY_ENGINE_ENTRY_POINT_GROUP = "serafima.memory_engines"


@dataclass(frozen=True)
class ScoredMemoryCandidate:
    unit_id: str
    text: str
    score: float
    occurred_at: int
    trust_tier: TrustTier
    source_uri: str
    supersedes_key: str | None = None
    entity_keys: tuple[str, ...] = ()


@runtime_checkable
class MemoryReranker(Protocol):
    """Pluggable reranker hook for Layer 2 memory engines (e.g. neural/ONNX models)."""

    def rerank(
        self,
        query: str,
        candidates: Sequence[ScoredMemoryCandidate],
        *,
        top_k: int | None = None,
    ) -> list[ScoredMemoryCandidate]: ...


@runtime_checkable
class MemoryEmbedder(Protocol):
    """Pluggable dense embedder hook for Layer 2 memory engines."""

    def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


_BIDI_AND_TAG_CODEPOINTS = frozenset(
    {
        0x061C,
        0x200B,
        0x200C,
        0x200D,
        0x200E,
        0x200F,
        0x202A,
        0x202B,
        0x202C,
        0x202D,
        0x202E,
        0x2060,
        0x2066,
        0x2067,
        0x2068,
        0x2069,
        0xFEFF,
    }
)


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


def contains_recall_tag(*values: object) -> bool:
    """Recursively check whether any string value contains MEMORY_RECALL_TAG_PREFIX."""
    needle = MEMORY_RECALL_TAG_PREFIX.lower()
    for value in values:
        if isinstance(value, str):
            normalized, _ = strip_invisible_unicode(value)
            if needle in normalized.lower():
                return True
        elif isinstance(value, Mapping):
            if contains_recall_tag(*value.values()):
                return True
        elif isinstance(value, (list, tuple, set)):
            if contains_recall_tag(*value):
                return True
    return False


def sanitize_memory_text(text: str, max_chars: int = 3000) -> str:
    """Strip invisible Unicode/control chars, normalize dashes, and bound length."""
    cleaned, _ = strip_invisible_unicode(text)
    cleaned = cleaned.replace("\u2014", "-").replace("\u2013", "-").strip()
    return cleaned[:max_chars].strip()


def discover_memory_engines() -> dict[str, tuple[str, str]]:
    """Discover installed memory engine plugins via serafima.memory_engines entry points."""
    from importlib.metadata import entry_points

    found: dict[str, tuple[str, str]] = {}
    for ep in entry_points(group=MEMORY_ENGINE_ENTRY_POINT_GROUP):
        dist_name = ep.dist.name if ep.dist is not None else ep.name
        found[ep.name] = (dist_name, ep.value)
    return found
