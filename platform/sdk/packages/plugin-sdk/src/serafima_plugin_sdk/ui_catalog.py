from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import cast

from serafima_plugin_api import CompositionSnapshot, ConfigError
from serafima_plugin_api.context import JsonObject, canonical_json

from .catalog import CatalogDoc, compile_catalog
from .contracts import CABINET_VIEW_KIND, COMMAND_KIND, SETTINGS_SCHEMA_KIND
from .contracts.ui import (
    UI_PLACEMENT_KIND,
    UI_QUERY_KIND,
    UI_SURFACE_KIND,
    UiSurfaceContribution,
    parse_ui_placement,
    parse_ui_query,
    parse_ui_surface,
)

__all__ = ["UiCatalogCore", "compile_ui_catalog"]


def _definition_sha256(payload: JsonObject) -> str:
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class UiCatalogCore:
    host_epoch: str
    catalog_revision: str
    ui_catalog_revision: str
    instance_ids: tuple[str, ...]
    declarations: tuple[JsonObject, ...]
    k_catalog: JsonObject
    ui_queries: tuple[JsonObject, ...]
    command_definitions: tuple[JsonObject, ...]
    help_targets: tuple[JsonObject, ...]
    diagnostics: tuple[JsonObject, ...]

    def body(self) -> JsonObject:
        return {
            "ui_api": "1",
            "host_epoch": self.host_epoch,
            "catalog_revision": self.catalog_revision,
            "instance_ids": list(self.instance_ids),
            "declarations": list(self.declarations),
            "k_catalog": self.k_catalog,
            "ui_queries": list(self.ui_queries),
            "command_definitions": list(self.command_definitions),
            "help_targets": list(self.help_targets),
            "diagnostics": list(self.diagnostics),
        }

    def to_json(self) -> JsonObject:
        data = self.body()
        data["ui_catalog_revision"] = self.ui_catalog_revision
        return data


def compile_ui_catalog(
    snapshot: CompositionSnapshot, instance_ids: list[str]
) -> UiCatalogCore:
    if not all(isinstance(item, str) and item for item in instance_ids):
        raise ConfigError("instance_ids должен быть массивом непустых строк")
    if len(set(instance_ids)) != len(instance_ids):
        raise ConfigError(f"instance_ids повторяются: {sorted(instance_ids)}")
    snapshot_data = snapshot.to_json()
    catalog = compile_catalog(snapshot, _snapshot_data=snapshot_data)
    scope = set(instance_ids)
    unknown = sorted(scope - set(catalog.instances))
    if unknown:
        raise ConfigError(f"экземпляр не найден: {unknown[0]}")
    declarations: list[dict[str, object]] = []
    ui_queries: list[dict[str, object]] = []
    help_targets: list[dict[str, object]] = []
    views: list[dict[str, object]] = []
    commands: list[dict[str, object]] = []
    settings: list[dict[str, object]] = []
    command_definitions: list[dict[str, object]] = []
    for raw in cast("list[JsonObject]", snapshot_data["instances"]):
        instance_id = cast("str", raw["instance_id"])
        if instance_id not in scope:
            continue
        plugin_id = cast("str", raw["plugin_id"])
        for entry in cast("list[JsonObject]", raw["contributions"]):
            kind = cast("str", entry["kind"])
            payload = cast(JsonObject, entry["payload"])
            local_id = cast("str", entry["local_id"])
            if kind in (UI_SURFACE_KIND, UI_PLACEMENT_KIND):
                parsed = (
                    parse_ui_surface(local_id, payload)
                    if kind == UI_SURFACE_KIND
                    else parse_ui_placement(local_id, payload)
                )
                declarations.append(
                    {
                        "owner_instance_id": instance_id,
                        "kind": kind,
                        "local_id": local_id,
                        "payload": payload,
                    }
                )
                if parsed.help_ref is not None:
                    help_targets.append(
                        {
                            "doc_id": f"{plugin_id}:{parsed.help_ref.local_id}",
                            "section_id": parsed.help_ref.section_id,
                            "instance_id": instance_id,
                            "ui_ref": {
                                "kind": (
                                    "surface"
                                    if isinstance(parsed, UiSurfaceContribution)
                                    else "placement"
                                ),
                                "local_id": local_id,
                            },
                        }
                    )
            elif kind == UI_QUERY_KIND:
                parse_ui_query(local_id, payload)
                ui_queries.append(
                    {
                        "instance_id": instance_id,
                        "local_id": local_id,
                        "payload": payload,
                    }
                )
            elif kind == COMMAND_KIND:
                commands.append(
                    {
                        "instance_id": instance_id,
                        "local_id": local_id,
                        "payload": payload,
                    }
                )
                command_definitions.append(
                    {
                        "instance_id": instance_id,
                        "command_id": local_id,
                        "definition_sha256": _definition_sha256(payload),
                    }
                )
            elif kind == CABINET_VIEW_KIND:
                views.append(
                    {
                        "instance_id": instance_id,
                        "local_id": local_id,
                        "payload": payload,
                    }
                )
            elif kind == SETTINGS_SCHEMA_KIND:
                settings.append(
                    {
                        "instance_id": instance_id,
                        "local_id": local_id,
                        "payload": payload,
                    }
                )
    body: dict[str, object] = {
        "ui_api": "1",
        "host_epoch": snapshot.host_epoch,
        "catalog_revision": snapshot.revision,
        "instance_ids": sorted(scope),
        "declarations": _sorted_rows(declarations, "owner_instance_id"),
        "k_catalog": {
            "views": _sorted_rows(views, "instance_id"),
            "commands": _sorted_rows(commands, "instance_id"),
            "settings": _sorted_rows(settings, "instance_id"),
            "documents": [
                _document(doc, scope)
                for doc in sorted(catalog.docs.values(), key=lambda item: item.doc_id)
                if set(doc.instance_ids) & scope
            ],
        },
        "ui_queries": _sorted_rows(ui_queries, "instance_id"),
        "command_definitions": sorted(
            command_definitions,
            key=lambda row: (row["instance_id"], row["command_id"]),
        ),
        "help_targets": sorted(
            help_targets,
            key=lambda row: (
                row["instance_id"],
                row["doc_id"],
                row["section_id"],
                cast("dict[str, object]", row["ui_ref"])["kind"],
                cast("dict[str, object]", row["ui_ref"])["local_id"],
            ),
        ),
        "diagnostics": [],
    }
    return UiCatalogCore(
        host_epoch=snapshot.host_epoch,
        catalog_revision=snapshot.revision,
        ui_catalog_revision=_definition_sha256(cast(JsonObject, body)),
        instance_ids=tuple(sorted(scope)),
        declarations=tuple(cast("list[JsonObject]", body["declarations"])),
        k_catalog=cast(JsonObject, body["k_catalog"]),
        ui_queries=tuple(cast("list[JsonObject]", body["ui_queries"])),
        command_definitions=tuple(
            cast("list[JsonObject]", body["command_definitions"])
        ),
        help_targets=tuple(cast("list[JsonObject]", body["help_targets"])),
        diagnostics=(),
    )


def _sorted_rows(
    rows: list[dict[str, object]], owner_key: str
) -> list[dict[str, object]]:
    return sorted(
        rows,
        key=lambda row: (row[owner_key], row["local_id"], row.get("kind", "")),
    )


def _document(doc: CatalogDoc, scope: set[str]) -> dict[str, object]:
    instance_ids = sorted(set(doc.instance_ids) & scope)
    return {
        "doc_id": doc.doc_id,
        "doc_revision": doc.doc_revision,
        "locale": doc.locale,
        "title": doc.title,
        "summary": doc.summary,
        "sections": [
            {"section_id": section.section_id, "title": section.title}
            for section in doc.sections
        ],
        "instance_ids": instance_ids,
        "targets_by_instance": {
            key: [dict(target) for target in doc.targets_by_instance[key]]
            for key in instance_ids
            if key in doc.targets_by_instance
        },
    }
