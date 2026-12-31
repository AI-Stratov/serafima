"""Context resolution and rule management service for serafima.company-context."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import cast

from serafima_plugin_api import ConfigError, JsonObject, ServiceError
from serafima_plugin_sdk import validate_sc_collect_input, validate_sc_collect_output

from serafima_company_context.contracts import (
    CompanyContextConfig,
    ContextBlockKind,
    RuleScopeKind,
    validate_request_lookup_input,
    validate_resolve_input,
    validate_rule_toggle_input,
    validate_rule_upsert_input,
    validate_rules_list_input,
)
from serafima_company_context.store import KnowledgeLoader, RuleStore

PRIORITY_SPECIFIC_RULE = 100
PRIORITY_MEMORY_RULE = 95
PRIORITY_GLOBAL_RULE = 80
PRIORITY_PROJECT_DOC = 60
PRIORITY_COMPANY_DOC = 40
PRIORITY_MEMORY_ITEM = 35
PRIORITY_PROCEDURE = 20
PRIORITY_MEMORY_CONFLICT = 45
PROCEDURE_MATCH_BOOST = 35
BASELINE_PROCEDURE_BOOST = 15
QUERY_MATCH_BOOST = 10
MIN_QUERY_TOKEN_LEN = 3

_WORD_PATTERN = re.compile(r"[a-zA-Zа-яА-ЯёЁ0-9_-]+")
_GITLAB_URL_PROJECT_RE = re.compile(
    r"https?://[^\s/]+/(?:[^\s/]+/)*([a-zA-Z0-9][a-zA-Z0-9._-]{0,127})/-/"
)
_JIRA_KEY_RE = re.compile(r"(?:^|[^A-Z0-9])([A-Z][A-Z0-9]{1,15})-\d+\b")
_PROJECT_KEY_SAFE_RE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}\Z")


def _infer_project_key(query: str, known_projects: set[str]) -> str | None:
    by_lower = {item.lower(): item for item in known_projects if item}
    url_match = _GITLAB_URL_PROJECT_RE.search(query)
    if url_match is not None:
        candidate = url_match.group(1)
        if candidate.lower() in by_lower:
            return by_lower[candidate.lower()]
        if _PROJECT_KEY_SAFE_RE.fullmatch(candidate):
            return candidate
    for jira_match in _JIRA_KEY_RE.finditer(query):
        prefix = jira_match.group(1).lower()
        if prefix in by_lower:
            return by_lower[prefix]
    for token in _query_tokens(query):
        if token in by_lower:
            return by_lower[token]
    return None


@dataclass(frozen=True)
class _Candidate:
    source_ref: str
    kind: ContextBlockKind
    priority: int
    text: str
    rule_id: str | None = None
    doc_truncated: bool = False


def _query_tokens(query: str | None) -> set[str]:
    if not query:
        return set()
    return {
        token.lower()
        for token in _WORD_PATTERN.findall(query)
        if len(token) >= MIN_QUERY_TOKEN_LEN
    }


def _matches_rule(
    rule: JsonObject, project_key: str | None, task_kind: str
) -> int | None:
    scope_kind = rule["scope_kind"]
    rule_project = rule["project_key"]
    rule_task = rule["task_kind"]
    if scope_kind == RuleScopeKind.GLOBAL.value:
        if rule_task is not None and rule_task != task_kind:
            return None
        return PRIORITY_GLOBAL_RULE
    if scope_kind == RuleScopeKind.PROJECT.value:
        if project_key is None or rule_project != project_key:
            return None
        if rule_task is not None and rule_task != task_kind:
            return None
        return PRIORITY_SPECIFIC_RULE
    if scope_kind == RuleScopeKind.TASK.value:
        if rule_task != task_kind:
            return None
        if rule_project is not None and rule_project != project_key:
            return None
        return PRIORITY_SPECIFIC_RULE
    return None


class CompanyContextService:
    def __init__(self, config: CompanyContextConfig, store: RuleStore) -> None:
        self._config = config
        self._store = store
        self._loader = KnowledgeLoader(config.knowledge_dir)

    def resolve(
        self,
        payload: JsonObject,
        *,
        extra_procedures: list[JsonObject] | None = None,
        memory_pack: JsonObject | None = None,
    ) -> JsonObject:
        request = validate_resolve_input(
            payload, default_max_chars=self._config.default_max_chars
        )
        tokens = _query_tokens(request.query)
        candidates: list[_Candidate] = []

        for rule in self._store.list_rules(
            include_disabled=False, project_key=request.scope.project_key
        ):
            base_priority = _matches_rule(
                rule, request.scope.project_key, request.scope.task_kind
            )
            if base_priority is None:
                continue
            text = cast(str, rule["text"])
            boost = (
                QUERY_MATCH_BOOST
                if tokens and any(token in text.lower() for token in tokens)
                else 0
            )
            candidates.append(
                _Candidate(
                    source_ref=f"rule:{rule['rule_id']}",
                    kind=ContextBlockKind.OWNER_RULE,
                    priority=base_priority + boost,
                    text=text,
                    rule_id=cast(str, rule["rule_id"]),
                )
            )

        for doc in self._loader.load(request.scope.project_key):
            base_priority = (
                PRIORITY_PROJECT_DOC
                if doc.kind is ContextBlockKind.PROJECT_DOC
                else PRIORITY_COMPANY_DOC
            )
            boost = (
                QUERY_MATCH_BOOST
                if tokens
                and (
                    any(token in doc.text.lower() for token in tokens)
                    or any(token in doc.source_ref.lower() for token in tokens)
                )
                else 0
            )
            candidates.append(
                _Candidate(
                    source_ref=doc.source_ref,
                    kind=doc.kind,
                    priority=base_priority + boost,
                    text=doc.text,
                    doc_truncated=doc.truncated,
                )
            )

        resolved_skills = extra_procedures if extra_procedures is not None else ()
        for proc in resolved_skills:
            proc_id = str(proc.get("id") or "").strip()
            name = str(proc.get("name") or proc_id).strip()
            description = str(proc.get("description") or "").strip()
            body = str(proc.get("body") or "").strip()
            if not proc_id or not (description or body):
                continue
            header = f"Процедура {name}: {description}".strip()
            proc_text = f"{header}\n{body}".strip() if body else header
            haystack = f"{proc_id} {proc_text}".lower()
            matched = bool(tokens and any(token in haystack for token in tokens))
            if not matched and proc_id != "short-brief":
                continue
            boost = PROCEDURE_MATCH_BOOST if matched else BASELINE_PROCEDURE_BOOST
            candidates.append(
                _Candidate(
                    source_ref=f"procedure:{proc_id}",
                    kind=ContextBlockKind.PROCEDURE,
                    priority=PRIORITY_PROCEDURE + boost,
                    text=proc_text,
                )
            )

        if memory_pack is not None:
            recall_tag = str(memory_pack.get("recall_tag") or "").strip()
            raw_items = memory_pack.get("items")
            if isinstance(raw_items, list):
                for idx, raw_item in enumerate(raw_items):
                    if not isinstance(raw_item, dict):
                        continue
                    source_uris = raw_item.get("source_uris")
                    if isinstance(source_uris, list) and any(
                        isinstance(uri, str)
                        and uri.startswith("company-context://rule/")
                        for uri in source_uris
                    ):
                        continue
                    item_text = str(raw_item.get("text") or "").strip()
                    if not item_text:
                        continue
                    prio_label = str(raw_item.get("priority") or "P2_VERBATIM")
                    raw_unit_ids = raw_item.get("unit_ids")
                    unit_id = (
                        str(raw_unit_ids[0])
                        if isinstance(raw_unit_ids, list) and raw_unit_ids
                        else f"item-{idx}"
                    )
                    if prio_label == "P0_RULE":
                        base_prio = PRIORITY_MEMORY_RULE
                    elif prio_label == "P3_CONFLICT":
                        base_prio = PRIORITY_MEMORY_CONFLICT
                    else:
                        base_prio = PRIORITY_MEMORY_ITEM
                    meta_parts: list[str] = []
                    if recall_tag:
                        meta_parts.append(recall_tag)
                    raw_occurred = raw_item.get("occurred_at")
                    if (
                        isinstance(raw_occurred, int)
                        and not isinstance(raw_occurred, bool)
                        and raw_occurred >= 0
                    ):
                        iso_ts = datetime.fromtimestamp(
                            raw_occurred / 1000.0, tz=UTC
                        ).strftime("%Y-%m-%dT%H:%M:%SZ")
                        meta_parts.append(iso_ts)
                    if isinstance(source_uris, list) and source_uris:
                        first_uri = source_uris[0]
                        if isinstance(first_uri, str) and first_uri.strip():
                            meta_parts.append(first_uri.strip())
                    tagged_text = (
                        f"[{' | '.join(meta_parts)}] {item_text}"
                        if meta_parts
                        else item_text
                    )
                    candidates.append(
                        _Candidate(
                            source_ref=f"memory:{prio_label}:{unit_id}",
                            kind=ContextBlockKind.MEMORY,
                            priority=base_prio,
                            text=tagged_text,
                        )
                    )

        candidates.sort(key=lambda item: (-item.priority, item.source_ref))

        blocks: list[JsonObject] = []
        applied_rule_ids: list[str] = []
        used_chars = 0
        truncated = any(item.doc_truncated for item in candidates)

        for item in candidates:
            entry_len = len(item.source_ref) + len(item.text)
            if used_chars + entry_len <= request.max_chars:
                blocks.append(
                    {
                        "source_ref": item.source_ref,
                        "kind": item.kind.value,
                        "priority": item.priority,
                        "text": item.text,
                    }
                )
                used_chars += entry_len
                if item.rule_id is not None:
                    applied_rule_ids.append(item.rule_id)
                continue
            truncated = True
            remaining_for_text = request.max_chars - used_chars - len(item.source_ref)
            if remaining_for_text > 32 and not blocks:
                clipped = item.text[:remaining_for_text].rstrip()
                if clipped:
                    blocks.append(
                        {
                            "source_ref": item.source_ref,
                            "kind": item.kind.value,
                            "priority": item.priority,
                            "text": clipped,
                        }
                    )
                    if item.rule_id is not None:
                        applied_rule_ids.append(item.rule_id)
                break

        return {
            "blocks": blocks,
            "truncated": truncated,
            "applied_rule_ids": applied_rule_ids,
        }

    def collect_for_assistant(
        self,
        payload: JsonObject,
        *,
        extra_procedures: list[JsonObject] | None = None,
        memory_pack: JsonObject | None = None,
    ) -> JsonObject:
        try:
            validated = validate_sc_collect_input(payload, "input")
        except (ConfigError, ValueError) as exc:
            raise ServiceError("bad_request", str(exc), {}) from exc
        max_chars = cast(int, validated["max_chars"])
        query = cast(str, validated["query"])
        known_projects = {
            cast(str, rule["project_key"])
            for rule in self._store.list_rules(include_disabled=False)
            if isinstance(rule.get("project_key"), str) and rule["project_key"]
        } | self._loader.list_project_keys()
        inferred_project = _infer_project_key(query, known_projects)
        scope: JsonObject = {"task_kind": "assistant_turn"}
        if inferred_project is not None:
            scope["project_key"] = inferred_project
        resolved = self.resolve(
            {
                "scope": scope,
                "query": query,
                "max_chars": max_chars,
            },
            extra_procedures=(
                extra_procedures
                if extra_procedures is not None
                else self._loader.load_skills()
            ),
            memory_pack=memory_pack,
        )
        blocks = [
            {"source_ref": item["source_ref"], "text": item["text"]}
            for item in cast(list[JsonObject], resolved["blocks"])
        ]
        return validate_sc_collect_output({"blocks": blocks}, "output")

    def list_rules(self, payload: JsonObject) -> JsonObject:
        request = validate_rules_list_input(payload)
        return {
            "rules": self._store.list_rules(
                include_disabled=request.include_disabled,
                project_key=request.project_key,
            )
        }

    def upsert_rule(self, payload: JsonObject) -> JsonObject:
        return self._store.upsert(validate_rule_upsert_input(payload))

    def toggle_rule(self, payload: JsonObject) -> JsonObject:
        return self._store.toggle(validate_rule_toggle_input(payload))

    def lookup_request(self, payload: JsonObject) -> JsonObject:
        return self._store.lookup_request(validate_request_lookup_input(payload))
