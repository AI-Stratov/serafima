"""Typed SDK clients for memory-ledger and memory-engine-* services."""

from __future__ import annotations

from typing import TYPE_CHECKING

from serafima_plugin_api.context import JsonObject

from ..contracts._primitives import empty_object_input
from ..contracts.memory import (
    validate_context_pack_output,
    validate_engine_cursor_get_input,
    validate_engine_cursor_output,
    validate_engine_cursor_update_input,
    validate_extraction_cache_get_input,
    validate_extraction_cache_output,
    validate_extraction_cache_put_input,
    validate_memory_append_input,
    validate_memory_append_output,
    validate_memory_get_input,
    validate_memory_get_output,
    validate_memory_inspect_entity_input,
    validate_memory_inspect_entity_output,
    validate_memory_query_input,
    validate_memory_read_batch_input,
    validate_memory_read_batch_output,
    validate_memory_replay_output,
    validate_memory_sync_output,
)
from ._service import call

if TYPE_CHECKING:
    from serafima_plugin_api.context import CallContext

    from . import Caller


def _identity_object(value: object, _where: str) -> JsonObject:
    if not isinstance(value, dict):
        from serafima_plugin_api import ConfigError

        raise ConfigError("input должен быть объектом")
    return value


class MemoryLedgerClient:
    """Client for serafima.memory.ledger Host services."""

    def __init__(
        self,
        *,
        append: Caller | None = None,
        read_batch: Caller | None = None,
        get: Caller | None = None,
        cursor_get: Caller | None = None,
        cursor_update: Caller | None = None,
        cache_get: Caller | None = None,
        cache_put: Caller | None = None,
    ) -> None:
        self._append = append
        self._read_batch = read_batch
        self._get = get
        self._cursor_get = cursor_get
        self._cursor_update = cursor_update
        self._cache_get = cache_get
        self._cache_put = cache_put

    @staticmethod
    def _require(caller: Caller | None, service_name: str) -> Caller:
        if caller is None:
            raise RuntimeError(f"MemoryLedgerClient не привязан к {service_name}")
        return caller

    async def append(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        return await call(
            self._require(self._append, "memory.ledger.append.v1"),
            payload,
            context,
            validate_memory_append_input,
            validate_memory_append_output,
            "memory_ledger_protocol_error",
        )

    async def read_batch(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        return await call(
            self._require(self._read_batch, "memory.ledger.read_batch.v1"),
            payload,
            context,
            validate_memory_read_batch_input,
            validate_memory_read_batch_output,
            "memory_ledger_protocol_error",
        )

    async def get(self, payload: JsonObject, context: CallContext | None) -> JsonObject:
        return await call(
            self._require(self._get, "memory.ledger.get.v1"),
            payload,
            context,
            validate_memory_get_input,
            validate_memory_get_output,
            "memory_ledger_protocol_error",
        )

    async def cursor_get(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        return await call(
            self._require(self._cursor_get, "memory.ledger.cursor.get.v1"),
            payload,
            context,
            validate_engine_cursor_get_input,
            validate_engine_cursor_output,
            "memory_ledger_protocol_error",
        )

    async def cursor_update(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        return await call(
            self._require(self._cursor_update, "memory.ledger.cursor.update.v1"),
            payload,
            context,
            validate_engine_cursor_update_input,
            validate_engine_cursor_output,
            "memory_ledger_protocol_error",
        )

    async def cache_get(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        return await call(
            self._require(self._cache_get, "memory.ledger.cache.get.v1"),
            payload,
            context,
            validate_extraction_cache_get_input,
            validate_extraction_cache_output,
            "memory_ledger_protocol_error",
        )

    async def cache_put(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        return await call(
            self._require(self._cache_put, "memory.ledger.cache.put.v1"),
            payload,
            context,
            validate_extraction_cache_put_input,
            validate_extraction_cache_output,
            "memory_ledger_protocol_error",
        )


class MemoryEngineClient:
    """Client for pluggable memory.engine.* Host services."""

    def __init__(
        self,
        *,
        query: Caller | None = None,
        inspect_entity: Caller | None = None,
        sync: Caller | None = None,
        replay: Caller | None = None,
    ) -> None:
        self._query = query
        self._inspect_entity = inspect_entity
        self._sync = sync
        self._replay = replay

    @staticmethod
    def _require(caller: Caller | None, service_name: str) -> Caller:
        if caller is None:
            raise RuntimeError(f"MemoryEngineClient не привязан к {service_name}")
        return caller

    async def query(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        return await call(
            self._require(self._query, "memory.engine.query.v1"),
            payload,
            context,
            validate_memory_query_input,
            validate_context_pack_output,
            "memory_engine_protocol_error",
        )

    async def inspect_entity(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        return await call(
            self._require(self._inspect_entity, "memory.engine.inspect_entity.v1"),
            payload,
            context,
            validate_memory_inspect_entity_input,
            validate_memory_inspect_entity_output,
            "memory_engine_protocol_error",
        )

    async def sync(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        return await call(
            self._require(self._sync, "memory.engine.sync.v1"),
            payload,
            context,
            empty_object_input,
            validate_memory_sync_output,
            "memory_engine_protocol_error",
        )

    async def replay(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        return await call(
            self._require(self._replay, "memory.engine.replay.v1"),
            payload,
            context,
            _identity_object,
            validate_memory_replay_output,
            "memory_engine_protocol_error",
        )
