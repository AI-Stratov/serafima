"""Plugin entrypoint for serafima.company-context."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import cast

from serafima_plugin_api import (
    CallContext,
    ConfigError,
    JsonObject,
    PluginEnv,
    ServiceError,
)
from serafima_plugin_sdk import load_ui_package

from serafima_company_context.contracts import parse_config
from serafima_company_context.service import CompanyContextService
from serafima_company_context.store import RuleStore

_PACKAGE = "serafima_company_context"
_MANIFEST = "resources/ui.toml"

ProceduresLoader = Callable[[CallContext | None], Awaitable[list[JsonObject]]]
MemoryQueryCaller = Callable[[JsonObject, CallContext | None], Awaitable[JsonObject]]
MemoryAppendCaller = Callable[[JsonObject, CallContext | None], Awaitable[JsonObject]]


class CompanyContextPlugin:
    api_version = "0.1"
    plugin_id = "serafima.company-context"
    requires: dict[str, str] = {}

    def __init__(
        self,
        service: CompanyContextService,
        store: RuleStore,
        env: PluginEnv,
        *,
        requires: dict[str, str] | None = None,
        procedures_loader: ProceduresLoader | None = None,
        memory_query: MemoryQueryCaller | None = None,
        memory_append: MemoryAppendCaller | None = None,
    ) -> None:
        self._service = service
        self._store = store
        if requires is not None:
            self.requires = dict(requires)
        self._procedures_loader = procedures_loader
        self._memory_query = memory_query
        self._memory_append = memory_append
        self.contributions = load_ui_package(_PACKAGE, _MANIFEST, owner=env.artifact)
        self.provides = {
            "assistant.context.collect.v1": self._collect,
            "context.resolve.v1": self._resolve,
            "context.rules.list.v1": self._list_rules,
            "context.rules.upsert.v1": self._upsert_rule,
            "context.rules.toggle.v1": self._toggle_rule,
            "context.rules.request.v1": self._lookup_request,
        }

    async def open(self) -> None:
        self._store.open()

    async def close(self) -> None:
        self._store.close()

    async def _collect(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        extra_procedures: list[JsonObject] | None = None
        if self._procedures_loader is not None:
            try:
                extra_procedures = await self._procedures_loader(context)
            except (ServiceError, ConfigError, OSError):
                extra_procedures = []
        memory_pack: JsonObject | None = None
        if self._memory_query is not None and isinstance(payload, dict):
            query = payload.get("query")
            max_chars = payload.get("max_chars", 4000)
            if isinstance(query, str) and query.strip():
                budget = (
                    min(1200, max(64, max_chars // 4))
                    if isinstance(max_chars, int) and not isinstance(max_chars, bool)
                    else 600
                )
                try:
                    memory_pack = await self._memory_query(
                        {
                            "query_text": query.strip()[:2000],
                            "token_budget": budget,
                            "include_conflicts": True,
                        },
                        context,
                    )
                except (ServiceError, ConfigError, OSError):
                    memory_pack = None
        return self._service.collect_for_assistant(
            payload,
            extra_procedures=extra_procedures,
            memory_pack=memory_pack,
        )

    async def _resolve(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        return self._service.resolve(payload)

    async def _list_rules(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        return self._service.list_rules(payload)

    async def _sync_rule_to_memory(
        self, rule: JsonObject, context: CallContext | None
    ) -> None:
        if self._memory_append is None:
            return
        rule_id = str(rule["rule_id"])
        enabled = bool(rule["enabled"])
        source_uri = f"company-context://rule/{rule_id}"
        try:
            if enabled:
                project_key = rule.get("project_key")
                entity_refs: list[JsonObject] = []
                if isinstance(project_key, str) and project_key.strip():
                    entity_refs.append(
                        {
                            "type": "project",
                            "id": project_key.strip(),
                            "raw": project_key.strip(),
                        }
                    )
                res = await self._memory_append(
                    {
                        "unit_type": "rule",
                        "trust_tier": "user_explicit",
                        "content_role": "human_user",
                        "source_system": "company_context",
                        "source_uri": source_uri,
                        "external_id": f"rule:{rule_id}:{rule['updated_at']}",
                        "supersedes_key": f"company_rule:{rule_id}",
                        "entity_refs": entity_refs,
                        "body_raw": str(rule["text"]),
                    },
                    context,
                )
                unit = res.get("unit")
                if isinstance(unit, dict) and isinstance(unit.get("unit_id"), str):
                    self._store.set_ledger_unit_id(rule_id, unit["unit_id"])
            else:
                prev_unit_id = self._store.get_ledger_unit_id(rule_id)
                if prev_unit_id is not None:
                    await self._memory_append(
                        {
                            "unit_type": "tombstone",
                            "trust_tier": "user_explicit",
                            "content_role": "human_user",
                            "source_system": "company_context",
                            "source_uri": source_uri,
                            "external_id": f"rule-disable:{prev_unit_id}",
                            "target_unit_id": prev_unit_id,
                            "body_raw": f"Disabled company-context rule {rule_id}",
                        },
                        context,
                    )
                    self._store.clear_ledger_unit_id(rule_id)
        except Exception:
            pass

    async def _upsert_rule(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        res = self._service.upsert_rule(payload)
        rule = res.get("rule")
        if isinstance(rule, dict):
            await self._sync_rule_to_memory(rule, context)
        return res

    async def _toggle_rule(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        res = self._service.toggle_rule(payload)
        rule = res.get("rule")
        if isinstance(rule, dict):
            await self._sync_rule_to_memory(rule, context)
        return res

    async def _lookup_request(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        return self._service.lookup_request(payload)


def _build_plugin(
    config: JsonObject,
    env: PluginEnv,
    *,
    with_procedures: bool,
    with_memory: bool = False,
) -> CompanyContextPlugin:
    parsed = parse_config(config)
    store = RuleStore(env.state_dir)
    service = CompanyContextService(parsed, store)
    requires: dict[str, str] = {}
    procedures_loader: ProceduresLoader | None = None
    memory_query: MemoryQueryCaller | None = None
    memory_append: MemoryAppendCaller | None = None

    if with_procedures:
        requires["procedures_skills"] = "procedures.skills.v1"

        async def load_procedures(context: CallContext | None) -> list[JsonObject]:
            out = await env.call("procedures_skills", {}, context)
            raw = out.get("skills")
            if not isinstance(raw, list):
                return []
            return [cast(JsonObject, item) for item in raw if isinstance(item, dict)]

        procedures_loader = load_procedures

    if with_memory:
        requires["memory_query"] = "memory.engine.query.v1"
        requires["memory_append"] = "memory.ledger.append.v1"

        async def query_memory(
            payload: JsonObject, context: CallContext | None
        ) -> JsonObject:
            return await env.call("memory_query", payload, context)

        async def append_memory(
            payload: JsonObject, context: CallContext | None
        ) -> JsonObject:
            return await env.call("memory_append", payload, context)

        memory_query = query_memory
        memory_append = append_memory

    return CompanyContextPlugin(
        service,
        store,
        env,
        requires=requires or None,
        procedures_loader=procedures_loader,
        memory_query=memory_query,
        memory_append=memory_append,
    )


def create(config: JsonObject, env: PluginEnv) -> CompanyContextPlugin:
    return _build_plugin(config, env, with_procedures=False, with_memory=False)


def create_with_procedures(config: JsonObject, env: PluginEnv) -> CompanyContextPlugin:
    return _build_plugin(config, env, with_procedures=True, with_memory=False)


def create_with_memory(config: JsonObject, env: PluginEnv) -> CompanyContextPlugin:
    return _build_plugin(config, env, with_procedures=False, with_memory=True)


def create_with_procedures_and_memory(
    config: JsonObject, env: PluginEnv
) -> CompanyContextPlugin:
    return _build_plugin(config, env, with_procedures=True, with_memory=True)
