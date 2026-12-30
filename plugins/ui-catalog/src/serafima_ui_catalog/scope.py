"""Publication scope for the UI catalog and its service adapter."""

from __future__ import annotations

from dataclasses import dataclass
from typing import cast

from serafima_plugin_api import CompositionSnapshot, ConfigError, JsonObject, JsonValue
from serafima_plugin_sdk.contracts import (
    CABINET_VIEW_KIND,
    COMMAND_KIND,
    CONTRACT_VERSION,
)
from serafima_plugin_sdk.contracts.cabinet import parse_view
from serafima_plugin_sdk.contracts.commands import parse_command
from serafima_ui_catalog.connection_forms import ConnectionForms

CONNECTION_GROUP = "connections"
FORM_RENDERER = "form.v0"


@dataclass(frozen=True)
class Publication:
    snapshot: CompositionSnapshot
    instance_ids: list[str]
    forms: dict[str, ConnectionForms]


def _connection_contributions(
    rows: list[JsonObject],
) -> tuple[list[JsonObject], ConnectionForms]:
    public: list[JsonObject] = []
    forms = ConnectionForms()
    commands = {
        cast(str, row["local_id"]): row
        for row in rows
        if row["kind"] == COMMAND_KIND and row["contract_version"] == CONTRACT_VERSION
    }
    for row in rows:
        payload = row["payload"]
        if (
            row["kind"] != CABINET_VIEW_KIND
            or row["contract_version"] != CONTRACT_VERSION
            or not isinstance(payload, dict)
            or payload.get("group") != CONNECTION_GROUP
            or payload.get("renderer") != FORM_RENDERER
        ):
            continue
        view = parse_view(cast(str, row["local_id"]), payload)
        if all(
            action.command_ref.local_id in commands for action in view.actions
        ) and forms.add(view):
            public.append(row)
    for name in forms.commands:
        row = commands[name]
        public.append(row)
        receipt = parse_command(name, row["payload"]).request_query
        forms.lookups.setdefault(receipt.id, set()).add(name)
    return public, forms


def project_catalog(
    snapshot: CompositionSnapshot,
    instance_ids: tuple[str, ...],
    *,
    discover_connections: bool,
) -> Publication:
    full = set(instance_ids)
    published: list[JsonObject] = []
    forms: dict[str, ConnectionForms] = {}
    names: list[str] = []
    for instance in cast("list[JsonObject]", snapshot.to_json()["instances"]):
        name = cast(str, instance["instance_id"])
        if name not in full:
            if not discover_connections:
                continue
            contributions, form = _connection_contributions(
                cast("list[JsonObject]", instance["contributions"])
            )
            if not contributions:
                continue
            instance["contributions"] = cast("list[JsonValue]", contributions)
            forms[name] = form
        published.append(instance)
        names.append(name)
    if missing := full.difference(names):
        raise ConfigError(f"экземпляр не найден: {min(missing)}")
    return Publication(
        CompositionSnapshot(snapshot.host_epoch, snapshot.revision, published),
        names,
        forms,
    )
