from __future__ import annotations

from typing import cast

from serafima_plugin_api import (
    CallContext,
    CompositionSnapshot,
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

_PACKAGE = "serafima_ui_catalog"
_MANIFEST = "resources/contributions.toml"

_READ_KEYS: set[str] = set()
_DOCS_KEYS = {"doc_id", "section_id", "host_epoch", "catalog_revision"}


def create(config: JsonObject, env: PluginEnv) -> "UiCatalogPlugin":
    return UiCatalogPlugin(
        _parse_config(config),
        env,
        load_contributions(_PACKAGE, _MANIFEST, owner=env.artifact),
    )


def _parse_config(config: JsonObject) -> tuple[str, ...]:
    if not isinstance(config, dict):
        raise ConfigError("config должен быть объектом")
    unknown = set(config) - {"instance_ids"}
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
    return tuple(raw)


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


def _scoped_snapshot(
    snapshot: CompositionSnapshot, instance_ids: tuple[str, ...]
) -> CompositionSnapshot:
    scope = set(instance_ids)
    instances = [
        raw
        for raw in cast("list[JsonObject]", snapshot.to_json()["instances"])
        if cast("str", raw["instance_id"]) in scope
    ]
    return CompositionSnapshot(snapshot.host_epoch, snapshot.revision, instances)


def _scoped_envelope(payload: object, scope: tuple[str, ...]) -> JsonObject | None:

    if not isinstance(payload, dict):
        return None
    instance_id = payload.get("instance_id")
    if not isinstance(instance_id, str) or instance_id in scope:
        return None
    request_id = payload.get("request_id")
    if not isinstance(request_id, str) or not 0 < len(request_id) <= 128:
        request_id = None
    return {
        "request_id": request_id,
        "error": {
            "code": "unavailable",
            "message": f"экземпляр не найден: {instance_id}",
            "details": {},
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
    ) -> None:
        self._instance_ids = instance_ids
        self._env = env
        self.contributions = contributions
        self._core: UiCatalogCore | None = None
        self._adapter: CatalogAdapter | None = None
        self.provides: dict[str, object] = {
            "ui.catalog.read.v1": self._read,
            "ui.catalog.query.v1": self._query,
            "ui.catalog.command.v1": self._command,
            "ui.catalog.docs_read.v1": self._docs_read,
        }

    async def open(self) -> None:
        pass

    async def close(self) -> None:
        self._core = None
        self._adapter = None

    async def _read(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        _check_input(payload, _READ_KEYS)
        return self._require_core().to_json()

    async def _query(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        scoped = _scoped_envelope(payload, self._instance_ids)
        if scoped is not None:
            return scoped
        return await self._require_adapter().query(payload, context)

    async def _command(
        self, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        scoped = _scoped_envelope(payload, self._instance_ids)
        if scoped is not None:
            return scoped
        return await self._require_adapter().command(payload, context)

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
        core = self._require_core()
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
        return await self._require_adapter().docs_read(
            cast("str", payload["doc_id"]), cast("str", payload["section_id"])
        )

    def _build(self) -> None:
        snapshot = self._env.composition()
        core = compile_ui_catalog(snapshot, list(self._instance_ids))
        self._core = core

        self._adapter = CatalogAdapter(
            _scoped_snapshot(snapshot, self._instance_ids),
            self._env.call_ref,
            extra_queries=_ui_queries(core),
        )

    def _require_core(self) -> UiCatalogCore:
        if self._core is None:
            self._build()
        return self._core

    def _require_adapter(self) -> CatalogAdapter:
        if self._adapter is None:
            self._build()
        return self._adapter
