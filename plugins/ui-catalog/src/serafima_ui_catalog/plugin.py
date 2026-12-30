from __future__ import annotations

from dataclasses import dataclass
from typing import cast

from serafima_plugin_api import (
    CallContext,
    ConfigError,
    JsonObject,
    PluginEnv,
    ServiceError,
)
from serafima_plugin_sdk import (
    CatalogAdapter,
    UiCatalogCore,
    compile_ui_catalog,
    load_contributions,
)
from serafima_ui_catalog.connection_forms import Operation
from serafima_ui_catalog.scope import Publication, project_catalog

_PACKAGE = "serafima_ui_catalog"
_MANIFEST = "resources/contributions.toml"

_READ_KEYS: set[str] = set()
_DOCS_KEYS = {"doc_id", "section_id", "host_epoch", "catalog_revision"}


def create(config: JsonObject, env: PluginEnv) -> "UiCatalogPlugin":
    scope = _parse_config(config)
    return UiCatalogPlugin(
        scope.instance_ids,
        env,
        load_contributions(_PACKAGE, _MANIFEST, owner=env.artifact),
        discover_connections=scope.discover_connections,
    )


@dataclass(frozen=True)
class CatalogConfig:
    instance_ids: tuple[str, ...]
    discover_connections: bool


def _parse_config(config: JsonObject) -> CatalogConfig:
    if not isinstance(config, dict):
        raise ConfigError("config должен быть объектом")
    unknown = set(config) - {"instance_ids", "discover_connections"}
    if unknown:
        raise ConfigError(f"неизвестные поля config: {', '.join(sorted(unknown))}")
    if "instance_ids" not in config:
        raise ConfigError("config: отсутствует поле instance_ids")
    raw = config["instance_ids"]
    if not isinstance(raw, list) or any(
        not isinstance(item, str) or not item for item in raw
    ):
        raise ConfigError("instance_ids должен быть массивом непустых строк")
    if len(set(raw)) != len(raw):
        raise ConfigError(f"instance_ids повторяются: {sorted(raw)}")
    discover = config.get("discover_connections", False)
    if not isinstance(discover, bool):
        raise ConfigError("discover_connections должен быть логическим значением")
    return CatalogConfig(tuple(raw), discover)


def _check_input(payload: object, keys: set[str]) -> None:
    if not isinstance(payload, dict):
        raise ServiceError("bad_request", "input должен быть объектом", {})
    unknown = set(payload) - keys
    if unknown:
        raise ServiceError(
            "bad_request", f"неизвестные поля input: {', '.join(sorted(unknown))}", {}
        )
    missing = keys - set(payload)
    if missing:
        raise ServiceError(
            "bad_request", f"отсутствуют поля input: {', '.join(sorted(missing))}", {}
        )


def _ui_queries(core: UiCatalogCore) -> dict[str, list[JsonObject]]:

    extra: dict[str, list[JsonObject]] = {}
    for row in core.ui_queries:
        instance_id = cast("str", row["instance_id"])
        extra.setdefault(instance_id, []).append(
            {**cast("JsonObject", row["payload"]), "id": cast("str", row["local_id"])}
        )
    return extra


@dataclass(frozen=True)
class PublishedCatalog:
    scope: Publication
    core: UiCatalogCore
    adapter: CatalogAdapter

    async def dispatch(
        self, operation: Operation, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        call = self.adapter.command if operation == "command" else self.adapter.query
        if not isinstance(payload, dict):
            return await call(payload, context)
        instance = payload.get("instance_id")
        name = payload.get(f"{operation}_id")
        values = payload.get("input")
        try:
            if isinstance(instance, str) and instance not in self.scope.instance_ids:
                raise ServiceError(
                    "unavailable", f"экземпляр не найден: {instance}", {}
                )
            forms = (
                self.scope.forms.get(instance) if isinstance(instance, str) else None
            )
            if (
                forms is None
                or not isinstance(name, str)
                or not isinstance(values, dict)
            ):
                return await call(payload, context)
            forms.check_input(operation, name, values)
            reply = await call(payload, context)
            if "result" in reply:
                reply["result"] = forms.public_result(
                    operation, name, payload, reply["result"]
                )
            return reply
        except ServiceError as error:
            request_id = payload.get("request_id")
            return {
                "request_id": (
                    request_id
                    if isinstance(request_id, str) and 0 < len(request_id) <= 128
                    else None
                ),
                "error": {
                    "code": error.code,
                    "message": error.message,
                    "details": error.details,
                },
            }


class UiCatalogPlugin:
    api_version = "0.1"
    plugin_id = "serafima.ui-catalog"
    requires: dict[str, str] = {}

    def __init__(
        self,
        instance_ids: tuple[str, ...],
        env: PluginEnv,
        contributions: tuple = (),
        *,
        discover_connections: bool = False,
    ) -> None:
        self._instance_ids = instance_ids
        self._discover_connections = discover_connections
        self._env = env
        self.contributions = contributions
        self._published: PublishedCatalog | None = None
        self.provides: dict[str, object] = {
            "ui.catalog.read.v1": self._read,
            "ui.catalog.query.v1": self._query,
            "ui.catalog.command.v1": self._command,
            "ui.catalog.docs_read.v1": self._docs_read,
            "ui.settings.schema.v1": self._settings_schema,
        }

    async def open(self) -> None:
        pass

    async def close(self) -> None:
        self._published = None

    async def _read(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        _check_input(payload, _READ_KEYS)
        return self._catalog().core.to_json()

    async def _settings_schema(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        _check_input(payload, _READ_KEYS)
        core = self._catalog().core
        sources: dict[str, dict[str, object]] = {}

        def _bucket(instance_id: str) -> dict[str, object]:
            return sources.setdefault(
                instance_id,
                {
                    "instance_id": instance_id,
                    "queries": [],
                    "commands": [],
                    "cabinet_views": [],
                    "settings": [],
                },
            )

        for instance_id in core.instance_ids:
            _bucket(instance_id)

        for qrow in core.ui_queries:
            iid = cast("str", qrow["instance_id"])
            qpayload = cast("JsonObject", qrow["payload"])
            cast("list[JsonObject]", _bucket(iid)["queries"]).append(
                {
                    "id": cast("str", qrow["local_id"]),
                    "input_schema": qpayload.get("input_schema", {"type": "object"}),
                }
            )

        for crow in cast("list[JsonObject]", core.k_catalog.get("commands", [])):
            iid = cast("str", crow["instance_id"])
            cpayload = cast("JsonObject", crow["payload"])
            cast("list[JsonObject]", _bucket(iid)["commands"]).append(
                {
                    "id": cast("str", crow["local_id"]),
                    "title": cpayload.get("title", crow["local_id"]),
                    "input_schema": cpayload.get("input_schema", {"type": "object"}),
                }
            )

        for vrow in cast("list[JsonObject]", core.k_catalog.get("views", [])):
            iid = cast("str", vrow["instance_id"])
            cast("list[JsonObject]", _bucket(iid)["cabinet_views"]).append(
                {"id": cast("str", vrow["local_id"]), "schema": vrow["payload"]}
            )

        for srow in cast("list[JsonObject]", core.k_catalog.get("settings", [])):
            iid = cast("str", srow["instance_id"])
            cast("list[JsonObject]", _bucket(iid)["settings"]).append(
                {"id": cast("str", srow["local_id"]), "schema": srow["payload"]}
            )

        return {
            "schema_version": 1,
            "host_epoch": core.host_epoch,
            "catalog_revision": core.catalog_revision,
            "sources": [sources[iid] for iid in sorted(sources)],
        }

    async def _query(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        return await self._catalog().dispatch("query", payload, context)

    async def _command(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        return await self._catalog().dispatch("command", payload, context)

    async def _docs_read(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        _check_input(payload, _DOCS_KEYS)
        for name in sorted(_DOCS_KEYS):
            value = payload[name]
            if not isinstance(value, str) or not value:
                raise ServiceError(
                    "bad_request", f"{name} должен быть непустой строкой", {}
                )
        catalog = self._catalog()
        core = catalog.core
        if payload["host_epoch"] != core.host_epoch:
            raise ServiceError(
                "stale_host_epoch", "envelope относится к прежнему host_epoch", {}
            )
        if payload["catalog_revision"] != core.catalog_revision:
            raise ServiceError(
                "stale_catalog_revision",
                "envelope относится к прежней ревизии каталога",
                {},
            )
        documents = cast("tuple[JsonObject, ...]", core.k_catalog["documents"])
        if not any(doc["doc_id"] == payload["doc_id"] for doc in documents):
            raise ServiceError(
                "unavailable", f"справка вне UI scope: {payload['doc_id']}", {}
            )
        return await catalog.adapter.docs_read(
            cast("str", payload["doc_id"]), cast("str", payload["section_id"])
        )

    def _catalog(self) -> PublishedCatalog:
        if self._published is not None:
            return self._published
        snapshot = self._env.composition()
        scope = project_catalog(
            snapshot,
            self._instance_ids,
            discover_connections=self._discover_connections,
        )
        core = compile_ui_catalog(scope.snapshot, scope.instance_ids)
        adapter = CatalogAdapter(
            scope.snapshot, self._env.call_ref, extra_queries=_ui_queries(core)
        )
        self._published = PublishedCatalog(scope, core, adapter)
        return self._published
