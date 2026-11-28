"""Plugin entrypoint for serafima.memory.ledger."""

from __future__ import annotations

from serafima_plugin_api import CallContext, ConfigError, JsonObject, PluginEnv
from serafima_plugin_sdk import load_ui_package

from serafima_memory_ledger.service import MemoryLedgerService
from serafima_memory_ledger.store import MemoryLedgerStore

_PACKAGE = "serafima_memory_ledger"
_MANIFEST = "resources/ui.toml"


class MemoryLedgerPlugin:
    api_version = "0.1"
    plugin_id = "serafima.memory.ledger"
    requires: dict[str, str] = {}

    def __init__(
        self,
        service: MemoryLedgerService,
        store: MemoryLedgerStore,
        env: PluginEnv,
    ) -> None:
        self._service = service
        self._store = store
        self.contributions = load_ui_package(_PACKAGE, _MANIFEST, owner=env.artifact)
        self.provides = {
            "memory.ledger.append.v1": self._append,
            "memory.ledger.append_owner.v1": self._append_owner,
            "memory.ledger.read_batch.v1": self._read_batch,
            "memory.ledger.list.v1": self._list_units,
            "memory.ledger.get.v1": self._get,
            "memory.ledger.revoke.v1": self._revoke,
            "memory.ledger.redact.v1": self._redact,
            "memory.ledger.status.v1": self._status,
            "memory.ledger.cursor.get.v1": self._cursor_get,
            "memory.ledger.cursor.update.v1": self._cursor_update,
            "memory.ledger.cache.get.v1": self._cache_get,
            "memory.ledger.cache.put.v1": self._cache_put,
            "memory.ledger.command.request.v1": self._lookup_request,
        }

    async def open(self) -> None:
        self._store.open()

    async def close(self) -> None:
        self._store.close()

    async def _append(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        return self._service.append(payload)

    async def _append_owner(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        return self._service.append_owner(payload)

    async def _read_batch(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        return self._service.read_batch(payload)

    async def _list_units(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        return self._service.list_units(payload)

    async def _get(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        return self._service.get_unit(payload)

    async def _revoke(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        return self._service.revoke(payload)

    async def _redact(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        return self._service.redact(payload)

    async def _status(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        return self._service.status(payload)

    async def _cursor_get(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        return self._service.cursor_get(payload)

    async def _cursor_update(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        return self._service.cursor_update(payload)

    async def _cache_get(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        return self._service.cache_get(payload)

    async def _cache_put(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        return self._service.cache_put(payload)

    async def _lookup_request(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        return self._service.lookup_request(payload)


def create(config: JsonObject, env: PluginEnv) -> MemoryLedgerPlugin:
    if not isinstance(config, dict) or config:
        raise ConfigError("config memory-ledger должен быть пустым объектом")
    store = MemoryLedgerStore(env.state_dir)
    service = MemoryLedgerService(store)
    return MemoryLedgerPlugin(service, store, env)
