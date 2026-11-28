"""Plugin entrypoint for serafima.suggestions."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import cast

from serafima_plugin_api import CallContext, JsonObject, PluginEnv
from serafima_plugin_sdk import load_ui_package
from serafima_plugin_sdk.tools_provider import ToolProviderRouter

from serafima_suggestions.contracts import parse_config
from serafima_suggestions.service import (
    MemoryAppendCaller,
    RuleUpsertCaller,
    SuggestionsService,
)
from serafima_suggestions.store import SuggestionsStore

FeedPushCaller = Callable[[JsonObject, CallContext | None], Awaitable[JsonObject]]

_PACKAGE = "serafima_suggestions"
_MANIFEST = "resources/ui.toml"
_TOOL_SPECS: tuple[JsonObject, ...] = (
    {
        "name": "suggestions_feed_read",
        "description": "Прочитать текущую ленту активных карточек саджешенов (GitLab MR и Jira), фоновые задачи и статус тихого режима.",
        "input_schema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "minimum": 1, "maximum": 10},
            },
            "required": [],
            "additionalProperties": False,
        },
    },
)


class SuggestionsPlugin:
    api_version = "0.1"
    plugin_id = "serafima.suggestions"
    requires: dict[str, str] = {}

    def __init__(
        self,
        service: SuggestionsService,
        store: SuggestionsStore,
        env: PluginEnv,
        *,
        requires: dict[str, str] | None = None,
        feed_push: FeedPushCaller | None = None,
    ) -> None:
        self._service = service
        self._store = store
        self._feed_push = feed_push
        if requires is not None:
            self.requires = dict(requires)
        self._tools = ToolProviderRouter(
            _TOOL_SPECS,
            {"suggestions_feed_read": lambda args, _ctx: self._service.feed(args)},
            unknown_tool_message="Неизвестный инструмент ленты саджешенов",
        )
        self.contributions = load_ui_package(_PACKAGE, _MANIFEST, owner=env.artifact)
        self.provides = {
            "suggestions.publish.v1": self._publish,
            "suggestions.task.v1": self._task,
            "suggestions.feed.v1": self._feed,
            "suggestions.mutate.v1": self._mutate,
            "suggestions.feedback.v1": self._feedback,
            "suggestions.feedback.list.v1": self._feedback_list,
            "suggestions.quiet.v1": self._set_quiet,
            "suggestions.resolve_dedupe.v1": self._resolve_dedupe,
            "suggestions.reconcile_source.v1": self._reconcile_source,
            "suggestions.command.request.v1": self._lookup_request,
            **self._tools.provides_entries(),
        }

    async def _notify_feed_push(self, feed: JsonObject | None = None) -> None:
        if self._feed_push is None:
            return
        try:
            snapshot = self._service.feed({"limit": 10}) if feed is None else feed
            await self._feed_push(
                {"topic": "suggestions.feed", "payload": snapshot},
                None,
            )
        except Exception:
            pass

    async def open(self) -> None:
        self._store.open()

    async def close(self) -> None:
        self._store.close()

    async def _publish(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        res = self._service.publish(payload)
        if not res.get("deduplicated"):
            await self._service.record_publish_memory(
                cast(JsonObject, res["card"]), context
            )
            await self._notify_feed_push()
        return res

    async def _task(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        before = self._service.feed({"limit": 10})
        res = self._service.update_task(payload)
        after = self._service.feed({"limit": 10})
        if after != before:
            await self._notify_feed_push(after)
        return res

    async def _feed(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        return self._service.feed(payload)

    async def _mutate(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        before = self._service.feed({"limit": 10})
        res = self._service.mutate(payload)
        after = self._service.feed({"limit": 10})
        if after != before:
            await self._notify_feed_push(after)
        return res

    async def _feedback(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        return await self._service.record_feedback(payload, context)

    async def _feedback_list(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        return self._service.list_feedback(payload)

    async def _set_quiet(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        before = self._service.feed({"limit": 10})
        res = self._service.set_quiet(payload)
        after = self._service.feed({"limit": 10})
        if after != before:
            await self._notify_feed_push(after)
        return res

    async def _resolve_dedupe(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        res = self._service.resolve_by_dedupe(payload)
        if int(cast(int, res.get("closed") or 0)) > 0:
            await self._notify_feed_push()
        return res

    async def _reconcile_source(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        res = self._service.reconcile_source(payload)
        if int(cast(int, res.get("closed") or 0)) > 0:
            await self._notify_feed_push()
        return res

    async def _lookup_request(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        return self._service.lookup_request(payload)


def _build_plugin(
    config: JsonObject,
    env: PluginEnv,
    *,
    with_rules: bool,
    with_push: bool,
    with_memory: bool = False,
) -> SuggestionsPlugin:
    parsed = parse_config(config)
    store = SuggestionsStore(env.state_dir)
    requires: dict[str, str] = {}
    rule_upsert: RuleUpsertCaller | None = None
    feed_push: FeedPushCaller | None = None
    memory_append: MemoryAppendCaller | None = None

    if with_rules:
        requires["company_context_upsert"] = "context.rules.upsert.v1"

        async def upsert(
            payload: JsonObject, context: CallContext | None
        ) -> JsonObject:
            return await env.call("company_context_upsert", payload, context)

        rule_upsert = upsert

    if with_push:
        requires["feed_push"] = "gateway.ui.push.v1"

        async def push(payload: JsonObject, context: CallContext | None) -> JsonObject:
            return await env.call("feed_push", payload, context)

        feed_push = push

    if with_memory:
        requires["memory_append"] = "memory.ledger.append.v1"

        async def append_memory(
            payload: JsonObject, context: CallContext | None
        ) -> JsonObject:
            return await env.call("memory_append", payload, context)

        memory_append = append_memory

    service = SuggestionsService(
        parsed,
        store,
        rule_upsert=rule_upsert,
        memory_append=memory_append,
    )
    return SuggestionsPlugin(
        service,
        store,
        env,
        requires=requires or None,
        feed_push=feed_push,
    )


def create(config: JsonObject, env: PluginEnv) -> SuggestionsPlugin:
    return _build_plugin(config, env, with_rules=False, with_push=False)


def create_with_context_rules(config: JsonObject, env: PluginEnv) -> SuggestionsPlugin:
    return _build_plugin(config, env, with_rules=True, with_push=False)


def create_with_context_rules_and_push(
    config: JsonObject, env: PluginEnv
) -> SuggestionsPlugin:
    return _build_plugin(config, env, with_rules=True, with_push=True)


def create_with_context_rules_and_memory(
    config: JsonObject, env: PluginEnv
) -> SuggestionsPlugin:
    return _build_plugin(
        config, env, with_rules=True, with_push=False, with_memory=True
    )


def create_with_context_rules_push_and_memory(
    config: JsonObject, env: PluginEnv
) -> SuggestionsPlugin:
    return _build_plugin(config, env, with_rules=True, with_push=True, with_memory=True)
