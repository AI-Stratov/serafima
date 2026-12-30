from __future__ import annotations

import uuid
from collections.abc import Coroutine
from dataclasses import asdict
from pathlib import Path
from typing import Any, Mapping, cast

from serafima_plugin_api import (
    AvailabilitySnapshot,
    CallContext,
    CompositionSnapshot,
    ConfigError,
    Contribution,
    Factory,
    JsonObject,
    PackageIdentity,
    Plugin,
    ServiceCaller,
    ServiceError,
    ServiceRef,
    read_package_resource,
)
from serafima_plugin_api.context import JsonValue, json_copy

from ..adapters import CatalogAdapter
from ..validation import validate_local_graph

__all__ = ["PluginHarness"]


class PluginHarness:

    def __init__(
        self,
        factory: Factory,
        config: JsonObject,
        instance_id: str,
        state_dir: Path,
        artifact: PackageIdentity,
        stubs: Mapping[str, ServiceCaller] | None = None,
    ) -> None:
        self._factory = factory
        self._config = config
        self._instance_id = instance_id
        self._state_dir = Path(state_dir)
        self._artifact = artifact
        self._stubs = dict(stubs or {})
        self._plugin: Plugin | None = None
        self._snapshot: CompositionSnapshot | None = None
        self._adapter: CatalogAdapter | None = None
        self._closed = False

    async def __aenter__(self) -> PluginHarness:
        env = _HarnessEnv(self)
        try:
            plugin = self._factory(self._config, env)
        except ConfigError:
            raise
        except Exception as exc:
            raise ConfigError(f"factory не создала плагин: {exc}") from exc
        if callable(getattr(plugin, "run", None)):
            raise ConfigError("harness не запускает run: используйте настоящий host")
        if plugin.api_version != "0.1":
            raise ConfigError(f"api_version должен быть 0.1: {plugin.api_version!r}")
        if not isinstance(plugin.plugin_id, str) or not plugin.plugin_id:
            raise ConfigError("plugin_id должен быть непустой строкой")
        requires = dict(plugin.requires)
        raw_optional = getattr(plugin, "optional_requires", None)
        optional_requires = dict(raw_optional) if raw_optional is not None else {}
        overlap = sorted(set(requires) & set(optional_requires))
        if overlap:
            raise ConfigError(
                f"optional_requires пересекается с requires: {', '.join(overlap)}"
            )
        allowed = {**requires, **optional_requires}
        missing = sorted(set(requires) - set(self._stubs))
        if missing:
            raise ConfigError(f"для requires нет stub: {', '.join(missing)}")
        extra = sorted(set(self._stubs) - set(allowed))
        if extra:
            raise ConfigError(f"stub без объявления requires: {', '.join(extra)}")
        for contribution in plugin.contributions:
            contribution.validate()
        validate_local_graph(plugin.contributions, provides=plugin.provides)
        self._state_dir.mkdir(parents=True, exist_ok=True)
        await plugin.open()
        epoch = str(uuid.uuid4())
        revision = uuid.uuid4().hex
        instance_json: JsonObject = {
            "instance_id": self._instance_id,
            "plugin_id": plugin.plugin_id,
            "factory": _factory_name(self._factory),
            "artifact": asdict(self._artifact),
            "provides": cast("list[JsonValue]", sorted(plugin.provides)),
            "requires": cast("JsonObject", requires),
            "bindings": {},
            "contributions": [
                _contribution_json(item, self._instance_id, epoch, revision)
                for item in plugin.contributions
            ],
        }
        self._plugin = plugin
        self._snapshot = CompositionSnapshot(epoch, revision, [instance_json])
        self._adapter = CatalogAdapter(
            self._snapshot, self._call_ref, read_package_resource
        )
        self._closed = False
        return self

    async def __aexit__(self, exc_type: object, exc: object, tb: object) -> None:
        if self._closed:
            return
        plugin = self._plugin
        if plugin is None:
            raise ConfigError("harness не открыт: используйте async with")
        self._plugin = None
        self._snapshot = None
        self._adapter = None
        self._closed = True
        await plugin.close()

    def snapshot(self) -> CompositionSnapshot:
        return self._require_snapshot()

    async def invoke(
        self, contract: str, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        snapshot = self._require_snapshot()
        ref = ServiceRef(
            instance_id=self._instance_id,
            contract=contract,
            host_epoch=snapshot.host_epoch,
            catalog_revision=snapshot.revision,
        )
        return await self._call_ref(ref, payload, context)

    async def query(
        self, envelope: object, context: CallContext | None = None
    ) -> JsonObject:
        return await self._require_adapter().query(envelope, context)

    async def command(
        self, envelope: object, context: CallContext | None = None
    ) -> JsonObject:
        return await self._require_adapter().command(envelope, context)

    async def docs_catalog(self) -> JsonObject:
        return await self._require_adapter().docs_catalog()

    async def docs_read(self, doc_id: str, section_id: str) -> JsonObject:
        plugin = self._plugin
        if plugin is None:
            raise ConfigError("harness не открыт: используйте async with")
        if ":" not in doc_id:
            doc_id = f"{plugin.plugin_id}:{doc_id}"
        return await self._require_adapter().docs_read(doc_id, section_id)

    def _require_snapshot(self) -> CompositionSnapshot:
        if self._snapshot is None:
            raise ConfigError("harness не открыт: используйте async with")
        return self._snapshot

    def _require_adapter(self) -> CatalogAdapter:
        if self._adapter is None:
            raise ConfigError("harness не открыт: используйте async with")
        return self._adapter

    async def _call_ref(
        self, ref: ServiceRef, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        plugin = self._plugin
        if plugin is None:
            raise ConfigError("harness не открыт: используйте async with")
        if ref.instance_id != self._instance_id:
            raise ServiceError(
                "unavailable", f"экземпляр не найден: {ref.instance_id}", {}
            )
        handler = plugin.provides.get(ref.contract)
        if handler is None:
            raise ServiceError(
                "unsupported",
                f"contract не опубликован экземпляром: {ref.contract}",
                {},
            )
        if context is None:
            context = CallContext(
                run_id=uuid.uuid4().hex, call_id=uuid.uuid4().hex, parent_call_id=None
            )
        result = await handler(json_copy(payload), context)
        return json_copy(result)

    async def _call_stub(
        self, alias: str, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        plugin = self._plugin
        if plugin is None:
            raise ConfigError("harness не открыт: используйте async with")
        optional_requires = dict(getattr(plugin, "optional_requires", None) or {})
        contract = plugin.requires.get(alias) or optional_requires.get(alias)
        if contract is None:
            raise ConfigError(f"alias не объявлен в requires: {alias}")
        if alias not in self._stubs:
            raise ServiceError(
                "unavailable", f"необязательный alias не привязан: {alias}", {}
            )
        snapshot = self._require_snapshot()
        ref = ServiceRef(
            instance_id="stub",
            contract=contract,
            host_epoch=snapshot.host_epoch,
            catalog_revision=snapshot.revision,
        )
        return json_copy(await self._stubs[alias](ref, json_copy(payload), context))


class _HarnessEnv:

    def __init__(self, harness: PluginHarness) -> None:
        self._harness = harness
        self.instance_id = harness._instance_id
        self.state_dir = harness._state_dir
        self.artifact = harness._artifact

    def has_binding(self, alias: str) -> bool:
        return alias in self._harness._stubs

    @property
    def bound_aliases(self) -> frozenset[str]:
        return frozenset(self._harness._stubs)

    async def call(
        self, alias: str, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        return await self._harness._call_stub(alias, payload, context)

    async def call_ref(
        self, ref: ServiceRef, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        return await self._harness._call_ref(ref, payload, context)

    async def emit(
        self, kind: str, payload: JsonObject, context: CallContext | None = None
    ) -> None:
        raise ConfigError("harness не пишет технический trace: emit не поддерживается")

    def spawn(self, coroutine: Coroutine[Any, Any, object]) -> Any:
        coroutine.close()
        raise ConfigError(
            "harness не запускает фоновые задачи: spawn не поддерживается"
        )

    def composition(self) -> CompositionSnapshot:
        return self._harness._require_snapshot()

    def availability(self) -> AvailabilitySnapshot:
        snapshot = self._harness._require_snapshot()
        return AvailabilitySnapshot(
            {
                "host_epoch": snapshot.host_epoch,
                "resource_revision": "ra1",
                "primary_area_id": "runtime",
                "ready": True,
                "areas": [
                    {
                        "area_id": "runtime",
                        "status": "available",
                        "cleanup": "not_required",
                        "cause": None,
                    }
                ],
                "instances": [
                    {
                        "instance_id": self.instance_id,
                        "area_id": "runtime",
                        "status": "available",
                        "cleanup": "not_required",
                        "cause": None,
                    }
                ],
            }
        )


def _contribution_json(
    item: Contribution, instance_id: str, epoch: str, revision: str
) -> JsonObject:
    return {
        "local_id": item.local_id,
        "kind": item.kind,
        "contract_version": item.contract_version,
        "payload": item.payload,
        "resources": [asdict(ref) for ref in item.resources],
        "service_contracts": list(item.service_contracts),
        "services": {
            contract: {
                "instance_id": instance_id,
                "contract": contract,
                "host_epoch": epoch,
                "catalog_revision": revision,
            }
            for contract in item.service_contracts
        },
    }


def _factory_name(factory: object) -> str:
    module = getattr(factory, "__module__", "")
    name = getattr(factory, "__qualname__", type(factory).__qualname__)
    return f"{module}:{name}"
