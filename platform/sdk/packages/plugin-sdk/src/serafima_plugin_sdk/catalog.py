from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal, cast

from serafima_plugin_api import (
    CompositionSnapshot,
    ConfigError,
    Contribution,
    PackageIdentity,
    ResourceRef,
    ServiceRef,
)
from serafima_plugin_api.context import JsonObject

from .contracts import (
    CABINET_VIEW_KIND,
    COMMAND_KIND,
    SELF_DOCS_KIND,
    SETTINGS_SCHEMA_KIND,
    QueryDefinition,
)
from .contracts.cabinet import CabinetViewContribution, parse_view
from .contracts.commands import CommandContribution, parse_command
from .contracts.docs import DocsSection, SelfDocsContribution, parse_docs
from .contracts.settings import SettingsSchemaContribution, parse_settings

__all__ = [
    "Catalog",
    "CatalogDoc",
    "CatalogInstance",
    "CatalogSection",
    "compile_catalog",
]


@dataclass(frozen=True)
class CatalogInstance:
    instance_id: str
    plugin_id: str
    artifact: PackageIdentity
    provides: tuple[str, ...]
    contributions: tuple[Contribution, ...]
    services: dict[str, ServiceRef]
    queries: dict[str, QueryDefinition]
    commands: dict[str, CommandContribution]


@dataclass(frozen=True)
class CatalogSection:
    section_id: str
    title: str
    order: int


@dataclass(frozen=True)
class CatalogDoc:
    doc_id: str
    doc_revision: int
    locale: str
    title: str
    summary: str
    sections: tuple[CatalogSection, ...]
    instance_ids: tuple[str, ...]
    targets_by_instance: dict[str, tuple[JsonObject, ...]]
    resources_by_instance: dict[str, dict[str, ResourceRef]]


@dataclass(frozen=True)
class Catalog:
    host_epoch: str
    revision: str
    instances: dict[str, CatalogInstance]
    docs: dict[str, CatalogDoc]


type _CatalogContribution = (
    SettingsSchemaContribution
    | CommandContribution
    | CabinetViewContribution
    | SelfDocsContribution
)

_PARSERS: dict[str, Callable[[str, object], _CatalogContribution]] = {
    SETTINGS_SCHEMA_KIND: parse_settings,
    COMMAND_KIND: parse_command,
    CABINET_VIEW_KIND: parse_view,
    SELF_DOCS_KIND: parse_docs,
}


def compile_catalog(
    snapshot: CompositionSnapshot,
    *,
    _snapshot_data: JsonObject | None = None,
) -> Catalog:
    data = snapshot.to_json() if _snapshot_data is None else _snapshot_data
    instances: dict[str, CatalogInstance] = {}
    drafts: dict[str, _DocDraft] = {}
    identities: dict[str, PackageIdentity] = {}
    for raw in cast("list[JsonObject]", data["instances"]):
        instance_id = cast("str", raw["instance_id"])
        plugin_id = cast("str", raw["plugin_id"])
        artifact = _artifact(raw["artifact"])
        known = identities.setdefault(plugin_id, artifact)
        if known != artifact:
            raise ConfigError(
                f"plugin_id {plugin_id} уже опубликован другой distribution"
            )
        parsed: list[Contribution] = []
        queries: dict[str, QueryDefinition] = {}
        commands: dict[str, CommandContribution] = {}
        services: dict[str, ServiceRef] = {}
        for entry in cast("list[JsonObject]", raw["contributions"]):
            for contract, service in cast(
                "dict[str, JsonObject]", entry["services"]
            ).items():
                services[contract] = _service_ref(instance_id, contract, service)
            parser = _PARSERS.get(cast("str", entry["kind"]))
            if parser is None:
                continue
            item = parser(cast("str", entry["local_id"]), entry["payload"])
            parsed.append(cast(Contribution, item))
            if isinstance(item, CommandContribution):
                commands[item.local_id] = item
                _add_query(queries, item.request_query)
            elif isinstance(item, CabinetViewContribution):
                _add_query(queries, item.query)
            elif isinstance(item, SettingsSchemaContribution):
                _add_query(queries, item.history_query)
            elif isinstance(item, SelfDocsContribution):
                _merge_doc(
                    drafts,
                    plugin_id,
                    instance_id,
                    item,
                    cast("list[JsonObject]", entry["resources"]),
                )
        instances[instance_id] = CatalogInstance(
            instance_id=instance_id,
            plugin_id=plugin_id,
            artifact=artifact,
            provides=tuple(cast("list[str]", raw["provides"])),
            contributions=tuple(parsed),
            services=services,
            queries=queries,
            commands=commands,
        )
    return Catalog(
        host_epoch=cast("str", data["host_epoch"]),
        revision=cast("str", data["revision"]),
        instances=instances,
        docs={doc_id: draft.freeze() for doc_id, draft in drafts.items()},
    )


def _add_query(queries: dict[str, QueryDefinition], query: QueryDefinition) -> None:
    if query.id in queries:
        raise ConfigError(f"повтор query id в экземпляре: {query.id}")
    queries[query.id] = query


@dataclass
class _DocDraft:
    doc_id: str
    doc_revision: int
    locale: str
    title: str
    summary: str
    sections: tuple[DocsSection, ...]
    instance_ids: list[str] = field(default_factory=list)
    targets: dict[str, list[JsonObject]] = field(default_factory=dict)
    resources: dict[str, dict[str, ResourceRef]] = field(default_factory=dict)

    def freeze(self) -> CatalogDoc:
        ordered = sorted(self.sections, key=lambda section: section.order)
        return CatalogDoc(
            doc_id=self.doc_id,
            doc_revision=self.doc_revision,
            locale=self.locale,
            title=self.title,
            summary=self.summary,
            sections=tuple(
                CatalogSection(section.section_id, section.title, section.order)
                for section in ordered
            ),
            instance_ids=tuple(self.instance_ids),
            targets_by_instance={key: tuple(v) for key, v in self.targets.items()},
            resources_by_instance=self.resources,
        )


def _merge_doc(
    drafts: dict[str, _DocDraft],
    plugin_id: str,
    instance_id: str,
    item: SelfDocsContribution,
    raw_resources: list[JsonObject],
) -> None:
    doc_id = f"{plugin_id}:{item.doc_id}"
    draft = drafts.get(doc_id)
    if draft is None:
        draft = drafts[doc_id] = _DocDraft(
            doc_id=doc_id,
            doc_revision=item.doc_revision,
            locale=item.locale,
            title=item.title,
            summary=item.summary,
            sections=item.sections,
        )
    elif (
        draft.doc_revision,
        draft.locale,
        draft.title,
        draft.summary,
        draft.sections,
    ) != (item.doc_revision, item.locale, item.title, item.summary, item.sections):
        raise ConfigError(f"справка {doc_id} различается между экземплярами")
    if len(raw_resources) != len(item.sections):
        raise ConfigError(f"справка {doc_id}: число ресурсов не совпадает с секциями")
    draft.instance_ids.append(instance_id)
    draft.targets[instance_id] = [
        {"view_id": f"{plugin_id}:{target.view_id}", "field_id": target.field_id}
        for target in item.ui_targets
    ]
    draft.resources[instance_id] = {
        section.section_id: _resource(raw)
        for section, raw in zip(item.sections, raw_resources)
    }


def _artifact(raw: object) -> PackageIdentity:
    data = cast("dict[str, object]", raw)
    return PackageIdentity(
        distribution=cast("str", data["distribution"]),
        version=cast("str", data["version"]),
        root_package=cast("str", data["root_package"]),
        source_kind=cast("Literal['installed', 'editable']", data["source_kind"]),
        code_sha256=cast("str", data["code_sha256"]),
        wheel_sha256=cast("str | None", data["wheel_sha256"]),
    )


def _service_ref(instance_id: str, contract: str, raw: object) -> ServiceRef:
    data = cast("dict[str, object]", raw)
    return ServiceRef(
        instance_id=instance_id,
        contract=contract,
        host_epoch=cast("str", data["host_epoch"]),
        catalog_revision=cast("str", data["catalog_revision"]),
    )


def _resource(raw: object) -> ResourceRef:
    data = cast("dict[str, object]", raw)
    return ResourceRef(
        package=cast("str", data["package"]),
        path=cast("str", data["path"]),
        media_type=cast("str", data["media_type"]),
        sha256=cast("str", data["sha256"]),
    )
