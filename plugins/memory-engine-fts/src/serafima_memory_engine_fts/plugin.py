"""Plugin entrypoint for serafima.memory.engine.fts."""

from __future__ import annotations

import asyncio
import hashlib
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import cast

from serafima_plugin_api import (
    CallContext,
    ConfigError,
    JsonObject,
    PluginEnv,
    ServiceError,
)
from serafima_plugin_sdk import load_ui_package
from serafima_plugin_sdk.clients.memory import MemoryLedgerClient
from serafima_plugin_sdk.contracts.memory import (
    DEFAULT_BATCH_LIMIT,
    MAX_BATCH_LIMIT,
    MemoryUnit,
    QueryRequest,
    validate_context_pack_output,
    validate_memory_inspect_entity_input,
    validate_memory_inspect_entity_output,
    validate_memory_query_input,
    validate_memory_replay_output,
    validate_memory_sync_output,
)
from serafima_plugin_sdk.sqlite_store import immediate_transaction
from serafima_plugin_sdk.tools_provider import ToolProviderRouter

from serafima_memory_engine_fts.embeddings import EmbeddingMode
from serafima_memory_engine_fts.engine import FtsMemoryEngine

_PACKAGE = "serafima_memory_engine_fts"
_MANIFEST = "resources/ui.toml"
_REQ_ID_RE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._:-]{0,127}\Z")
_LIST_KINDS = frozenset({"observation", "correction", "rule"})

LedgerServiceCaller = Callable[[JsonObject, CallContext | None], Awaitable[JsonObject]]

_TOOL_SPECS: tuple[JsonObject, ...] = (
    {
        "name": "memory_query",
        "description": "Поиск в долгосрочной памяти Серафимы (активные правила P0, решения и факты по сущностям и ключевым словам) в пределах токенового бюджета.",
        "input_schema": {
            "type": "object",
            "properties": {
                "query_text": {"type": "string", "minLength": 1, "maxLength": 2000},
                "token_budget": {"type": "integer", "minimum": 64, "maximum": 32000},
                "as_of_ts": {"type": "integer", "minimum": 0},
                "entity_hints": {
                    "type": "array",
                    "items": {"type": "string"},
                },
                "min_trust_tier": {
                    "type": "string",
                    "enum": [
                        "user_explicit",
                        "system_of_record",
                        "team_peer",
                        "untrusted_ext",
                    ],
                },
                "include_conflicts": {"type": "boolean"},
            },
            "required": ["query_text"],
            "additionalProperties": False,
        },
    },
    {
        "name": "memory_inspect_entity",
        "description": "Прочитать текущее состояние сущности из памяти (например issue:SIG-101, repo:org/app, mr:org/app!5) и цепочку unit_id первоисточников.",
        "input_schema": {
            "type": "object",
            "properties": {
                "canonical_entity_id": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 256,
                }
            },
            "required": ["canonical_entity_id"],
            "additionalProperties": False,
        },
    },
)


@dataclass(frozen=True)
class EngineConfig:
    batch_limit: int = DEFAULT_BATCH_LIMIT
    auto_sync_on_read: bool = True
    embedding_mode: EmbeddingMode = "local"


def _parse_config(raw: object) -> EngineConfig:
    if not isinstance(raw, dict):
        raise ConfigError("config memory-engine-fts должен быть объектом")
    unknown = set(raw) - {"batch_limit", "auto_sync_on_read", "embedding_mode"}
    if unknown:
        raise ConfigError(f"неизвестные поля config: {', '.join(sorted(unknown))}")
    batch_limit = raw.get("batch_limit", DEFAULT_BATCH_LIMIT)
    if (
        isinstance(batch_limit, bool)
        or not isinstance(batch_limit, int)
        or not 1 <= batch_limit <= MAX_BATCH_LIMIT
    ):
        raise ConfigError(f"config.batch_limit должен быть 1..{MAX_BATCH_LIMIT}")
    auto_sync = raw.get("auto_sync_on_read", True)
    if not isinstance(auto_sync, bool):
        raise ConfigError("config.auto_sync_on_read должен быть bool")
    embedding_mode = raw.get("embedding_mode", "local")
    if embedding_mode not in ("off", "local", "remote"):
        raise ConfigError("config.embedding_mode должен быть off, local или remote")
    return EngineConfig(
        batch_limit=batch_limit,
        auto_sync_on_read=auto_sync,
        embedding_mode=cast(EmbeddingMode, embedding_mode),
    )


class MemoryEngineFtsPlugin:
    api_version = "0.1"
    plugin_id = "serafima.memory.engine.fts"
    requires = {
        "ledger_read_batch": "memory.ledger.read_batch.v1",
        "ledger_cursor_get": "memory.ledger.cursor.get.v1",
        "ledger_cursor_update": "memory.ledger.cursor.update.v1",
        "ledger_revoke": "memory.ledger.revoke.v1",
        "ledger_redact": "memory.ledger.redact.v1",
    }
    optional_requires = {
        "embedding_model": "model.embed.v1",
    }

    def __init__(
        self,
        config: EngineConfig,
        engine: FtsMemoryEngine,
        ledger: MemoryLedgerClient,
        env: PluginEnv,
        *,
        ledger_revoke: LedgerServiceCaller | None = None,
        ledger_redact: LedgerServiceCaller | None = None,
    ) -> None:
        self._config = config
        self._engine = engine
        self._ledger = ledger
        self._ledger_revoke = ledger_revoke
        self._ledger_redact = ledger_redact
        self._sync_lock = asyncio.Lock()
        self._tools = ToolProviderRouter(
            _TOOL_SPECS,
            {
                "memory_query": self._tool_query,
                "memory_inspect_entity": self._tool_inspect_entity,
            },
            unknown_tool_message="Неизвестный инструмент памяти",
        )
        self.contributions = load_ui_package(_PACKAGE, _MANIFEST, owner=env.artifact)
        self.provides = {
            "memory.engine.query.v1": self._query,
            "memory.engine.list.v1": self._list_records,
            "memory.engine.inspect_entity.v1": self._inspect_entity,
            "memory.engine.sync.v1": self._sync,
            "memory.engine.replay.v1": self._replay,
            "memory.engine.revoke.v1": self._revoke_unit,
            "memory.engine.redact.v1": self._redact_unit,
            "memory.engine.consolidate.v1": self._consolidate,
            "memory.engine.status.v1": self._status,
            "memory.engine.command.request.v1": self._lookup_request,
            **self._tools.provides_entries(),
        }

    async def open(self) -> None:
        self._engine.open()

    async def close(self) -> None:
        self._engine.close()

    async def _update_ledger_cursor(
        self,
        *,
        last_applied_seq: int,
        status: str,
        context: CallContext | None,
        error_detail: str | None = None,
    ) -> None:
        now_ms = time.time_ns() // 1_000_000
        payload: JsonObject = {
            "engine_id": self._engine.engine_id,
            "schema_version": self._engine.schema_version,
            "last_applied_seq": last_applied_seq,
            "watermark_ts": now_ms,
            "status": status,
            "config_hash": self._engine.config_hash,
        }
        if error_detail is not None:
            payload["error_detail"] = error_detail[:2000]
        await self._ledger.cursor_update(payload, context)

    async def _catch_up(self, *, mode: str, context: CallContext | None) -> int:
        applied_total = 0
        after_seq = self._engine.last_applied_seq()
        while True:
            batch = await self._ledger.read_batch(
                {"after_seq": after_seq, "limit": self._config.batch_limit},
                context,
            )
            raw_units = cast(list[JsonObject], batch["units"])
            if not raw_units:
                break
            units = [MemoryUnit.from_json(item, "batch_unit") for item in raw_units]
            after_seq = self._engine.apply_batch(
                units, "replay" if mode == "replay" else "live"
            )
            applied_total += len(units)
            if not batch["has_more"]:
                break
        await self._update_ledger_cursor(
            last_applied_seq=self._engine.last_applied_seq(),
            status="ready",
            context=context,
        )
        return applied_total

    async def _sync(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        if not isinstance(payload, dict) or payload:
            raise ServiceError("bad_request", "Ожидается пустой объект input", {})
        async with self._sync_lock:
            applied = await self._catch_up(mode="live", context=context)
            out: JsonObject = {
                "engine_id": self._engine.engine_id,
                "applied_units": applied,
                "last_applied_seq": self._engine.last_applied_seq(),
            }
            return validate_memory_sync_output(out, "output")

    async def _replay_locked(self, context: CallContext | None) -> tuple[int, int]:
        started = time.monotonic()
        self._engine.reset_projection()
        await self._update_ledger_cursor(
            last_applied_seq=0,
            status="replaying",
            context=context,
        )
        try:
            replayed = await self._catch_up(mode="replay", context=context)
        except Exception as exc:
            await self._update_ledger_cursor(
                last_applied_seq=self._engine.last_applied_seq(),
                status="failed",
                context=context,
                error_detail=f"{type(exc).__name__}: {exc}",
            )
            raise
        elapsed_ms = max(0, int((time.monotonic() - started) * 1000))
        return replayed, elapsed_ms

    async def _replay(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        if not isinstance(payload, dict):
            raise ServiceError("bad_request", "input должен быть объектом", {})
        unknown = set(payload) - {"request_id"}
        if unknown:
            raise ServiceError(
                "bad_request",
                f"неизвестные поля input: {', '.join(sorted(unknown))}",
                {},
            )
        req_id = payload.get("request_id")
        if req_id is not None and (
            not isinstance(req_id, str) or _REQ_ID_RE.fullmatch(req_id) is None
        ):
            raise ServiceError(
                "bad_request", "request_id содержит недопустимые символы", {}
            )

        conn = self._engine.require_conn()
        fp = hashlib.sha256(
            f"replay|{self._engine.engine_id}".encode("utf-8")
        ).hexdigest()
        if isinstance(req_id, str):
            cached = self._engine.receipts.check(conn, req_id, fp)
            if cached is not None:
                return cached

        async with self._sync_lock:
            if isinstance(req_id, str):
                cached = self._engine.receipts.check(conn, req_id, fp)
                if cached is not None:
                    return cached
            replayed, elapsed_ms = await self._replay_locked(context)
            out: JsonObject = {
                "engine_id": self._engine.engine_id,
                "replayed_units": replayed,
                "last_applied_seq": self._engine.last_applied_seq(),
                "elapsed_ms": elapsed_ms,
            }
            validated = validate_memory_replay_output(out, "output")
            if isinstance(req_id, str):
                with immediate_transaction(conn):
                    self._engine.receipts.save(conn, req_id, validated, fingerprint=fp)
            return validated

    async def _list_records(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        if not isinstance(payload, dict):
            raise ServiceError("bad_request", "input должен быть объектом", {})
        allowed = {"query", "scope", "kind", "entity", "before_seq", "limit"}
        unknown = set(payload) - allowed
        if unknown:
            raise ServiceError(
                "bad_request",
                f"неизвестные поля input: {', '.join(sorted(unknown))}",
                {},
            )
        query = payload.get("query")
        if query is not None and (
            not isinstance(query, str) or not query.strip() or len(query) > 500
        ):
            raise ServiceError("bad_request", "query должен быть строкой 1..500", {})
        scope = payload.get("scope")
        if scope is not None and (
            not isinstance(scope, str) or not scope.strip() or len(scope) > 128
        ):
            raise ServiceError("bad_request", "scope должен быть строкой 1..128", {})
        kind = payload.get("kind")
        if kind is not None and (not isinstance(kind, str) or kind not in _LIST_KINDS):
            raise ServiceError(
                "bad_request", "kind должен быть observation, correction или rule", {}
            )
        entity = payload.get("entity")
        if entity is not None and (
            not isinstance(entity, str) or not entity.strip() or len(entity) > 256
        ):
            raise ServiceError("bad_request", "entity должен быть строкой 1..256", {})
        before_seq = payload.get("before_seq")
        if before_seq is not None and (
            isinstance(before_seq, bool)
            or not isinstance(before_seq, int)
            or before_seq < 1
        ):
            raise ServiceError("bad_request", "before_seq должен быть целым >= 1", {})
        limit = payload.get("limit", 20)
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= 100
        ):
            raise ServiceError("bad_request", "limit должен быть целым 1..100", {})
        if self._config.auto_sync_on_read:
            async with self._sync_lock:
                await self._catch_up(mode="live", context=context)
        return self._engine.list_records(
            query=cast(str | None, query),
            scope=cast(str | None, scope),
            kind=cast(str | None, kind),
            entity=cast(str | None, entity),
            before_seq=cast(int | None, before_seq),
            limit=limit,
        )

    async def _revoke_unit(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        if self._ledger_revoke is None:
            raise ServiceError("unavailable", "ledger_revoke не подключён", {})
        if not isinstance(payload, dict):
            raise ServiceError("bad_request", "input должен быть объектом", {})
        allowed = {"request_id", "unit_id", "reason", "author_id"}
        unknown = set(payload) - allowed
        if unknown:
            raise ServiceError(
                "bad_request",
                f"неизвестные поля input: {', '.join(sorted(unknown))}",
                {},
            )
        req_id = payload.get("request_id")
        if req_id is not None and (
            not isinstance(req_id, str) or _REQ_ID_RE.fullmatch(req_id) is None
        ):
            raise ServiceError(
                "bad_request", "request_id содержит недопустимые символы", {}
            )
        unit_id = payload.get("unit_id")
        if not isinstance(unit_id, str) or not unit_id.strip() or len(unit_id) > 128:
            raise ServiceError("bad_request", "unit_id должен быть строкой 1..128", {})
        reason = payload.get("reason", "Отозвано владельцем")
        if not isinstance(reason, str) or not reason.strip() or len(reason) > 500:
            raise ServiceError("bad_request", "reason должен быть строкой 1..500", {})
        author_id = payload.get("author_id")
        if author_id is not None and (
            not isinstance(author_id, str)
            or not author_id.strip()
            or len(author_id) > 256
        ):
            raise ServiceError(
                "bad_request", "author_id должен быть строкой 1..256", {}
            )

        conn = self._engine.require_conn()
        fp = hashlib.sha256(
            f"engine_revoke|{unit_id.strip()}|{reason.strip()}".encode("utf-8")
        ).hexdigest()
        if isinstance(req_id, str):
            cached = self._engine.receipts.check(conn, req_id, fp)
            if cached is not None:
                return cached

        async with self._sync_lock:
            if isinstance(req_id, str):
                cached = self._engine.receipts.check(conn, req_id, fp)
                if cached is not None:
                    return cached
            ledger_payload: JsonObject = {
                "unit_id": unit_id.strip(),
                "reason": reason.strip(),
            }
            if isinstance(author_id, str):
                ledger_payload["author_id"] = author_id
            if isinstance(req_id, str):
                ledger_payload["request_id"] = f"eng-rev:{req_id}"[:128]
            ledger_res = await self._ledger_revoke(ledger_payload, context)
            await self._catch_up(mode="live", context=context)
            out: JsonObject = {
                "unit_id": ledger_res["unit_id"],
                "revoked": ledger_res["revoked"],
                "already_revoked": ledger_res["already_revoked"],
                "tombstone_unit": ledger_res["tombstone_unit"],
                "last_applied_seq": self._engine.last_applied_seq(),
            }
            if isinstance(req_id, str):
                with immediate_transaction(conn):
                    self._engine.receipts.save(conn, req_id, out, fingerprint=fp)
            return out

    async def _redact_unit(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        if self._ledger_redact is None:
            raise ServiceError("unavailable", "ledger_redact не подключён", {})
        if not isinstance(payload, dict):
            raise ServiceError("bad_request", "input должен быть объектом", {})
        allowed = {"request_id", "unit_id", "reason", "author_id"}
        unknown = set(payload) - allowed
        if unknown:
            raise ServiceError(
                "bad_request",
                f"неизвестные поля input: {', '.join(sorted(unknown))}",
                {},
            )
        req_id = payload.get("request_id")
        if req_id is not None and (
            not isinstance(req_id, str) or _REQ_ID_RE.fullmatch(req_id) is None
        ):
            raise ServiceError(
                "bad_request", "request_id содержит недопустимые символы", {}
            )
        unit_id = payload.get("unit_id")
        if not isinstance(unit_id, str) or not unit_id.strip() or len(unit_id) > 128:
            raise ServiceError("bad_request", "unit_id должен быть строкой 1..128", {})
        reason = payload.get("reason")
        if not isinstance(reason, str) or not reason.strip() or len(reason) > 500:
            raise ServiceError("bad_request", "reason должен быть строкой 1..500", {})
        author_id = payload.get("author_id")
        if author_id is not None and (
            not isinstance(author_id, str)
            or not author_id.strip()
            or len(author_id) > 256
        ):
            raise ServiceError(
                "bad_request", "author_id должен быть строкой 1..256", {}
            )

        conn = self._engine.require_conn()
        fp = hashlib.sha256(
            f"engine_redact|{unit_id.strip()}|{reason.strip()}".encode("utf-8")
        ).hexdigest()
        if isinstance(req_id, str):
            cached = self._engine.receipts.check(conn, req_id, fp)
            if cached is not None:
                return cached

        async with self._sync_lock:
            if isinstance(req_id, str):
                cached = self._engine.receipts.check(conn, req_id, fp)
                if cached is not None:
                    return cached
            ledger_payload: JsonObject = {
                "target_unit_id": unit_id.strip(),
                "reason": reason.strip(),
            }
            if isinstance(author_id, str):
                ledger_payload["author_id"] = author_id
            if isinstance(req_id, str):
                ledger_payload["request_id"] = f"eng-red:{req_id}"[:128]
            ledger_res = await self._ledger_redact(ledger_payload, context)
            replayed, _ = await self._replay_locked(context)
            out: JsonObject = {
                "unit_id": unit_id.strip(),
                "redacted_unit_id": ledger_res["redacted_unit_id"],
                "tombstone_unit": ledger_res["tombstone_unit"],
                "replayed_units": replayed,
                "last_applied_seq": self._engine.last_applied_seq(),
            }
            if isinstance(req_id, str):
                with immediate_transaction(conn):
                    self._engine.receipts.save(conn, req_id, out, fingerprint=fp)
            return out

    async def _query(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        try:
            checked = validate_memory_query_input(payload, "input")
        except ConfigError as exc:
            raise ServiceError("bad_request", str(exc), {}) from exc
        if self._config.auto_sync_on_read:
            async with self._sync_lock:
                await self._catch_up(mode="live", context=context)
        req = QueryRequest.from_json(checked)
        pack = self._engine.query(req).to_json()
        return validate_context_pack_output(pack, "output")

    async def _inspect_entity(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        try:
            checked = validate_memory_inspect_entity_input(payload, "input")
        except ConfigError as exc:
            raise ServiceError("bad_request", str(exc), {}) from exc
        if self._config.auto_sync_on_read:
            async with self._sync_lock:
                await self._catch_up(mode="live", context=context)
        dump = cast(
            JsonObject,
            self._engine.inspect_entity(cast(str, checked["canonical_entity_id"])),
        )
        return validate_memory_inspect_entity_output(dump, "output")

    async def _consolidate(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        _ = context
        max_tokens = payload.get("max_llm_tokens", 0)
        max_wall = payload.get("max_wall_sec", 0.0)
        if (
            isinstance(max_tokens, bool)
            or not isinstance(max_tokens, int)
            or max_tokens < 0
        ):
            raise ServiceError("bad_request", "max_llm_tokens должен быть >= 0", {})
        if (
            isinstance(max_wall, bool)
            or not isinstance(max_wall, (int, float))
            or max_wall < 0
        ):
            raise ServiceError("bad_request", "max_wall_sec должен быть >= 0", {})
        return cast(JsonObject, self._engine.consolidate(max_tokens, float(max_wall)))

    async def _status(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        _ = context
        if not isinstance(payload, dict) or payload:
            raise ServiceError("bad_request", "Ожидается пустой объект input", {})
        return self._engine.status()

    async def _lookup_request(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        _ = context
        if not isinstance(payload, dict) or set(payload) != {"request_id"}:
            raise ServiceError(
                "bad_request", "Ожидается единственное поле request_id", {}
            )
        req_id = payload.get("request_id")
        if not isinstance(req_id, str) or _REQ_ID_RE.fullmatch(req_id) is None:
            raise ServiceError("bad_request", "request_id обязателен", {})
        conn = self._engine.require_conn()
        exists, _, receipt = self._engine.receipts.lookup(conn, req_id)
        if not exists or receipt is None:
            return {"status": "unknown", "request_id": req_id}
        return receipt

    async def _tool_query(
        self, arguments: JsonObject, context: CallContext | None
    ) -> JsonObject:
        return await self._query(arguments, context)

    async def _tool_inspect_entity(
        self, arguments: JsonObject, context: CallContext | None
    ) -> JsonObject:
        return await self._inspect_entity(arguments, context)


def create(config: JsonObject, env: PluginEnv) -> MemoryEngineFtsPlugin:
    parsed = _parse_config(config)
    engine = FtsMemoryEngine(env.state_dir, embedding_mode=parsed.embedding_mode)

    async def call_read_batch(
        payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        return await env.call("ledger_read_batch", payload, context)

    async def call_cursor_get(
        payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        return await env.call("ledger_cursor_get", payload, context)

    async def call_cursor_update(
        payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        return await env.call("ledger_cursor_update", payload, context)

    async def call_revoke(
        payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        return await env.call("ledger_revoke", payload, context)

    async def call_redact(
        payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        return await env.call("ledger_redact", payload, context)

    ledger = MemoryLedgerClient(
        read_batch=call_read_batch,
        cursor_get=call_cursor_get,
        cursor_update=call_cursor_update,
    )
    return MemoryEngineFtsPlugin(
        parsed,
        engine,
        ledger,
        env,
        ledger_revoke=call_revoke,
        ledger_redact=call_redact,
    )
