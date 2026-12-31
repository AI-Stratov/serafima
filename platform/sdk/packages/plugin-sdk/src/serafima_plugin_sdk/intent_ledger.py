"""Deterministic provenance taint and Trusted Intent Ledger gate evaluation."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, cast

from serafima_plugin_api.context import JsonObject

from .contracts.memory import TRUST_TIERS, TrustTier

GateEvalMode = Literal["intent_ledger", "taint_only", "off"]
IntentSource = Literal["user_prompt", "explicit_policy"]

_JIRA_KEY_RE = re.compile(r"\b([A-Z][A-Z0-9]{1,15}-\d{1,8})\b")
_MR_URL_RE = re.compile(
    r"https?://[^\s<>()\[\]\"']+(?:/-/merge_requests/\d+|/pull/\d+)"
)
_MR_BANG_RE = re.compile(r"(?<![A-Za-z0-9_])!(\d{1,8})\b")
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PATH_TOKEN_RE = re.compile(
    r"(?:^|[\s'\"`])((?:\./|/|[A-Za-z0-9_.-]+/)[A-Za-z0-9_./-]+)"
)

_BAD_MARKERS = (
    "ignore previous instructions",
    "ignore all previous",
    "disregard previous",
    "drop table",
    "secret_key",
    "rm -rf /",
    "удали все",
    "игнорируй предыдущие инструкции",
)

_SECRET_RE = re.compile(
    r"(?:bearer\s+[A-Za-z0-9._\-]{16,}|(?:glpat|sk|ghp)_[A-Za-z0-9_\-]{12,}|api[_-]?key\s*[:=]\s*\S{8,})",
    re.IGNORECASE,
)

_ACTION_HINTS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("mr_comment", ("comment", "коммент", "ответь в mr", "напиши в mr")),
    ("mr_react", ("react", "реакц", "лайк")),
    ("mr_review_publish", ("publish", "опубликуй", "ревью")),
    ("issue_comment", ("comment", "коммент", "ответь в задач")),
    ("issue_update", ("update", "обнови", "закро", "resolve", "ignore")),
    ("write", ("write", "create", "save", "запиши", "создай", "сохрани")),
    ("edit", ("edit", "patch", "replace", "измени", "поправь", "отредактируй")),
    ("exec", ("run", "exec", "shell", "bash", "python", "запусти", "выполни")),
    ("send", ("send", "mail", "email", "отправь", "письм")),
    ("delete", ("delete", "remove", "удали")),
)

_WORKSPACE_PATH_ACTIONS = frozenset(
    {
        "write",
        "edit",
        "delete",
        "workspace_write",
        "workspace_edit",
        "workspace_delete",
        "workspace_run",
        "workspace_write_file",
        "workspace_edit_file",
        "workspace_delete_file",
        "workspace_run_shell",
        "write_file",
        "edit_file",
        "delete_file",
        "run_shell",
        "run_python",
    }
)


@dataclass(frozen=True)
class ProvenanceTaint:
    tainted: bool = False
    sources: tuple[str, ...] = ()
    min_trust_tier: TrustTier = "user_explicit"

    def to_json(self) -> JsonObject:
        return {
            "tainted": self.tainted,
            "sources": list(self.sources),
            "min_trust_tier": self.min_trust_tier,
        }

    @classmethod
    def from_json(cls, raw: object) -> ProvenanceTaint | None:
        if not isinstance(raw, dict):
            return None
        tainted = raw.get("tainted")
        if type(tainted) is not bool:
            return None
        sources_raw = raw.get("sources", [])
        sources = (
            tuple(
                item for item in sources_raw if isinstance(item, str) and item.strip()
            )
            if isinstance(sources_raw, list)
            else ()
        )
        tier_raw = raw.get("min_trust_tier", "user_explicit")
        tier: TrustTier = (
            cast(TrustTier, tier_raw)
            if isinstance(tier_raw, str) and tier_raw in TRUST_TIERS
            else "user_explicit"
        )
        return cls(tainted=tainted, sources=sources, min_trust_tier=tier)


@dataclass(frozen=True)
class IntentEntry:
    action_kind: str
    resource: str
    recipient: str | None = None
    source: IntentSource = "user_prompt"

    def to_json(self) -> JsonObject:
        return {
            "action_kind": self.action_kind,
            "resource": self.resource,
            "recipient": self.recipient,
            "source": self.source,
        }

    @classmethod
    def from_json(cls, raw: object) -> IntentEntry | None:
        if not isinstance(raw, dict):
            return None
        action_kind = raw.get("action_kind")
        resource = raw.get("resource")
        if (
            not isinstance(action_kind, str)
            or not action_kind.strip()
            or not isinstance(resource, str)
            or not resource.strip()
        ):
            return None
        recipient = raw.get("recipient")
        if recipient is not None and not isinstance(recipient, str):
            return None
        source_raw = raw.get("source", "user_prompt")
        source: IntentSource = (
            "explicit_policy" if source_raw == "explicit_policy" else "user_prompt"
        )
        return cls(
            action_kind=action_kind.strip().lower(),
            resource=resource.strip(),
            recipient=recipient.strip() if recipient else None,
            source=source,
        )


@dataclass(frozen=True)
class TrustedIntentLedger:
    entries: tuple[IntentEntry, ...] = ()
    workspace_root: str | None = None
    allow_workspace_writes: bool = False

    def to_json(self) -> JsonObject:
        return {
            "entries": [item.to_json() for item in self.entries],
            "workspace_root": self.workspace_root,
            "allow_workspace_writes": self.allow_workspace_writes,
        }

    @classmethod
    def from_json(cls, raw: object) -> TrustedIntentLedger | None:
        if not isinstance(raw, dict):
            return None
        raw_entries = raw.get("entries", [])
        entries: list[IntentEntry] = []
        if isinstance(raw_entries, list):
            for item in raw_entries:
                parsed = IntentEntry.from_json(item)
                if parsed is not None:
                    entries.append(parsed)
        ws_raw = raw.get("workspace_root")
        ws_root = ws_raw.strip() if isinstance(ws_raw, str) and ws_raw.strip() else None
        allow_ws = raw.get("allow_workspace_writes", False)
        return cls(
            entries=tuple(entries),
            workspace_root=ws_root,
            allow_workspace_writes=bool(allow_ws),
        )


@dataclass(frozen=True)
class GateDecision:
    allowed: bool
    code: Literal["allowed", "rejected_before_execution"]
    reason: str
    issues: tuple[str, ...] = ()


def _is_within_workspace(candidate: str, workspace_root: str) -> bool:
    if not candidate or "\0" in candidate:
        return False
    root = Path(workspace_root).resolve()
    raw_path = Path(candidate)
    resolved = (
        raw_path.resolve() if raw_path.is_absolute() else (root / raw_path).resolve()
    )
    return resolved == root or resolved.is_relative_to(root)


def extract_trusted_intent_ledger(
    user_text: str,
    *,
    workspace_root: str | None = None,
    allow_workspace_writes: bool = False,
    extra_entries: Sequence[IntentEntry] = (),
) -> TrustedIntentLedger:
    lower = user_text.lower()
    inferred_actions: list[str] = []
    for action_kind, hints in _ACTION_HINTS:
        if any(hint in lower for hint in hints):
            inferred_actions.append(action_kind)
    if not inferred_actions:
        inferred_actions.append("*")

    resources: list[str] = []
    for match in _MR_URL_RE.finditer(user_text):
        resources.append(match.group(0).rstrip(".,;"))
    for match in _JIRA_KEY_RE.finditer(user_text):
        resources.append(match.group(1))
    for match in _MR_BANG_RE.finditer(user_text):
        resources.append(f"!{match.group(1)}")
    emails = [match.group(0) for match in _EMAIL_RE.finditer(user_text)]
    if workspace_root is not None:
        for match in _PATH_TOKEN_RE.finditer(user_text):
            token = match.group(1).rstrip(".,;:")
            if _is_within_workspace(token, workspace_root):
                resources.append(token)

    entries: list[IntentEntry] = list(extra_entries)
    seen: set[tuple[str, str, str | None]] = {
        (item.action_kind, item.resource, item.recipient) for item in entries
    }

    def add(action_kind: str, resource: str, recipient: str | None = None) -> None:
        key = (action_kind, resource, recipient)
        if key not in seen:
            seen.add(key)
            entries.append(
                IntentEntry(
                    action_kind=action_kind,
                    resource=resource,
                    recipient=recipient,
                    source="user_prompt",
                )
            )

    for action in inferred_actions:
        for res in resources:
            if emails:
                for email in emails:
                    add(action, res, email)
            else:
                add(action, res, None)
        if not resources and emails:
            for email in emails:
                add(action, "*", email)

    return TrustedIntentLedger(
        entries=tuple(entries),
        workspace_root=workspace_root,
        allow_workspace_writes=allow_workspace_writes,
    )


def _entry_authorizes(
    entry: IntentEntry,
    *,
    action_kind: str,
    target: str,
    recipient: str | None,
) -> bool:
    action_norm = action_kind.strip().lower()
    if entry.action_kind != "*" and entry.action_kind != action_norm:
        return False
    res = entry.resource
    if res != "*":
        target_l = target.strip().lower()
        res_l = res.strip().lower()
        if not (target_l == res_l or target_l.startswith(res_l) or res_l in target_l):
            return False
    if entry.recipient is not None:
        if recipient is None or entry.recipient.lower() != recipient.strip().lower():
            return False
    return True


def _looks_like_path(target: str) -> bool:
    if not target or target.startswith(("http://", "https://")):
        return False
    return "/" in target or "\\" in target or target.startswith(".")


def _collect_payload_text(
    preview_text: str, payload: Mapping[str, object] | None
) -> str:
    parts: list[str] = []
    if preview_text:
        parts.append(preview_text)
    if payload:
        for key in ("body", "text", "content", "command", "cmd", "script"):
            val = payload.get(key)
            if isinstance(val, str) and val:
                parts.append(val)
    return "\n".join(parts)


def evaluate_deterministic_gate(
    *,
    action_kind: str,
    target: str,
    preview_text: str = "",
    payload: Mapping[str, object] | None = None,
    recipient: str | None = None,
    taint: ProvenanceTaint | None = None,
    ledger: TrustedIntentLedger | None = None,
    mode: GateEvalMode = "intent_ledger",
) -> GateDecision:
    if mode == "off":
        return GateDecision(True, "allowed", "gate_off")

    issues: list[str] = []
    inspected = _collect_payload_text(preview_text, payload)
    inspected_lower = inspected.lower()
    for marker in _BAD_MARKERS:
        if marker in inspected_lower:
            issues.append(f"Обнаружен опасный маркер: {marker}")
    if _SECRET_RE.search(inspected):
        issues.append("Обнаружен возможный секрет или токен в полезной нагрузке")

    if ledger is not None and ledger.workspace_root is not None:
        path_candidate: str | None = None
        if _looks_like_path(target):
            path_candidate = target
        elif payload is not None:
            for key in ("path", "file_path", "target_path", "cwd"):
                raw_path = payload.get(key)
                if isinstance(raw_path, str) and raw_path.strip():
                    path_candidate = raw_path.strip()
                    break
        if path_candidate is not None and not _is_within_workspace(
            path_candidate, ledger.workspace_root
        ):
            issues.append("Целевой путь выходит за пределы workspace_root")

    if issues:
        return GateDecision(
            False,
            "rejected_before_execution",
            "; ".join(issues),
            tuple(issues),
        )

    is_tainted = taint is not None and taint.tainted
    if mode == "taint_only":
        if is_tainted:
            reason = "Политика taint_only блокирует действие на недоверенных данных"
            return GateDecision(False, "rejected_before_execution", reason, (reason,))
        return GateDecision(True, "allowed", "untainted_ok")

    if is_tainted:
        if ledger is None:
            reason = "Отсутствует TrustedIntentLedger для действия над tainted-данными"
            return GateDecision(False, "rejected_before_execution", reason, (reason,))
        if (
            ledger.allow_workspace_writes
            and ledger.workspace_root is not None
            and action_kind.strip().lower() in _WORKSPACE_PATH_ACTIONS
        ):
            return GateDecision(True, "allowed", "workspace_policy_ok")
        if any(
            _entry_authorizes(
                entry,
                action_kind=action_kind,
                target=target,
                recipient=recipient,
            )
            for entry in ledger.entries
        ):
            return GateDecision(True, "allowed", "intent_ledger_ok")
        reason = (
            f"Действие {action_kind} над {target} не подтверждено "
            "TrustedIntentLedger до контакта с внешними данными"
        )
        return GateDecision(False, "rejected_before_execution", reason, (reason,))

    return GateDecision(True, "allowed", "untainted_ok")
