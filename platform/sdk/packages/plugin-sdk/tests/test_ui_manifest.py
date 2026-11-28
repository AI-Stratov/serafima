import pytest

from conftest import MANIFEST_PATH, ROOT_PACKAGE
from serafima_plugin_api import ConfigError
from serafima_plugin_sdk import (
    UiActionContent,
    UiComponentContent,
    UiCommandActivate,
    UiNavigateActivate,
    UiPlacementContribution,
    UiQueryContribution,
    UiSurfaceContribution,
    UiViewRefContent,
    load_contributions,
    load_ui_package,
)

UI_TOML = """\
manifest_version = 2

[[contributions]]
local_id = "tasks"
kind = "ui.surface"
contract_version = "v1"

[contributions.payload]
title = "Задачи"
context_contract = "example.formatter.context.v0"
presentation = "route"

[contributions.payload.content]
type = "view_ref"

[contributions.payload.content.view_ref]
kind = "cabinet.view"
local_id = "settings"

[contributions.payload.help_ref]
kind = "self.docs"
local_id = "usage"
section_id = "case"

[[contributions]]
local_id = "history_actions"
kind = "ui.placement"
contract_version = "v1"

[contributions.payload]
order = 2

[contributions.payload.target]
role = "settings"
slot_id = "actions"
contract = "example.formatter.settings.read.v0"
context_contract = "example.formatter.context.v0"

[contributions.payload.content]
type = "action"
title = "Верхний регистр"

[contributions.payload.content.activate]
type = "command"

[contributions.payload.content.activate.command_ref]
kind = "command"
local_id = "set_case"

[contributions.payload.content.activate.inputs]

[contributions.payload.content.activate.inputs.case]
source = "literal"
value = "upper"

[contributions.payload.help_ref]
kind = "self.docs"
local_id = "usage"
section_id = "case"

[[contributions]]
local_id = "history"
kind = "ui.query"
contract_version = "v1"

[contributions.payload.service]
contract = "example.formatter.settings.history.v0"

[contributions.payload.input_schema]
type = "object"
required = ["limit"]
additionalProperties = false

[contributions.payload.input_schema.properties]

[contributions.payload.input_schema.properties.limit]
type = "integer"
minimum = 1
maximum = 100
"""


def test_loads_ui_manifest(editable_owner) -> None:
    owner = editable_owner(UI_TOML)
    items = load_ui_package(ROOT_PACKAGE, MANIFEST_PATH, owner=owner)

    by_kind = {item.kind: item for item in items}
    assert set(by_kind) == {"ui.surface", "ui.placement", "ui.query"}
    assert all(item.contract_version == "v1" for item in items)
    assert all(item.resources == () for item in items)

    surface = by_kind["ui.surface"]
    assert isinstance(surface, UiSurfaceContribution)
    assert isinstance(surface.content, UiViewRefContent)
    assert surface.help_ref is not None
    assert surface.help_ref.section_id == "case"

    placement = by_kind["ui.placement"]
    assert isinstance(placement, UiPlacementContribution)
    assert placement.order == 2
    content = placement.content
    assert isinstance(content, UiActionContent)
    assert isinstance(content.activate, UiCommandActivate)
    assert content.activate.inputs["case"].value == "upper"

    query = by_kind["ui.query"]
    assert isinstance(query, UiQueryContribution)
    assert query.contract == "example.formatter.settings.history.v0"
    assert query.service_contracts == ("example.formatter.settings.history.v0",)


COMPONENT_SURFACE_TOML = UI_TOML.replace(
    '[contributions.payload.content]\ntype = "view_ref"\n\n'
    '[contributions.payload.content.view_ref]\nkind = "cabinet.view"\n'
    'local_id = "settings"',
    '[contributions.payload.content]\ntype = "component"\n'
    'module_id = "tasks_view"\nexport_id = "TasksView"\n'
    'props_contract = "example.formatter.context.v0"\n\n'
    '[contributions.payload.content.fallback]\ntype = "action"\n'
    'title = "Открыть"\n\n'
    "[contributions.payload.content.fallback.activate]\n"
    'type = "navigate"\n\n'
    "[contributions.payload.content.fallback.activate.surface_ref]\n"
    'kind = "surface"\nlocal_id = "tasks"',
)


def test_loads_component_surface_with_fallback(editable_owner) -> None:
    owner = editable_owner(COMPONENT_SURFACE_TOML)
    items = load_ui_package(ROOT_PACKAGE, MANIFEST_PATH, owner=owner)
    surface = next(item for item in items if item.kind == "ui.surface")
    assert isinstance(surface, UiSurfaceContribution)
    content = surface.content
    assert isinstance(content, UiComponentContent)
    assert content.module_id == "tasks_view"
    fallback = content.fallback
    assert isinstance(fallback, UiActionContent)
    assert isinstance(fallback.activate, UiNavigateActivate)
    assert fallback.activate.surface_ref.local_id == "tasks"


def test_ui_manifest_rejects_manifest_version_1(editable_owner) -> None:
    owner = editable_owner()
    with pytest.raises(ConfigError, match="manifest_version должен быть 2"):
        load_ui_package(ROOT_PACKAGE, MANIFEST_PATH, owner=owner)


def test_contributions_reject_manifest_version_2(editable_owner) -> None:
    owner = editable_owner(UI_TOML)
    with pytest.raises(ConfigError, match="manifest_version должен быть 1"):
        load_contributions(ROOT_PACKAGE, MANIFEST_PATH, owner=owner)


K_CONTRIBUTION_TOML = """\
[[contributions]]
local_id = "set_case"
kind = "command"
contract_version = "v0"

[contributions.payload]
title = "Верхний регистр"
requires_resource_revision = true
replay = "same_request_id"

[contributions.payload.input_schema]
type = "object"
required = ["case"]
additionalProperties = false

[contributions.payload.input_schema.properties]

[contributions.payload.input_schema.properties.case]
type = "string"
enum = ["preserve", "upper", "lower"]

[contributions.payload.handler]
contract = "example.formatter.settings.set_case.v0"

[contributions.payload.request_query]
id = "request"

[contributions.payload.request_query.service]
contract = "example.formatter.requests.read.v0"

[contributions.payload.request_query.input_schema]
type = "object"
required = ["request_id"]
additionalProperties = false

[contributions.payload.request_query.input_schema.properties]

[contributions.payload.request_query.input_schema.properties.request_id]
type = "string"
minLength = 1
maxLength = 128
"""

MIXED_TOML = (
    "manifest_version = 2\n\n"
    + K_CONTRIBUTION_TOML
    + "\n"
    + UI_TOML.replace("manifest_version = 2\n\n", "")
)


def test_loads_mixed_manifest2_with_k_resources(editable_owner) -> None:
    owner = editable_owner(MIXED_TOML)
    items = load_ui_package(ROOT_PACKAGE, MANIFEST_PATH, owner=owner)

    by_kind = {item.kind: item for item in items}
    assert set(by_kind) == {
        "command",
        "ui.surface",
        "ui.placement",
        "ui.query",
    }
    command = by_kind["command"]
    assert command.contract_version == "v0"
    assert command.service_contracts == (
        "example.formatter.settings.set_case.v0",
        "example.formatter.requests.read.v0",
    )
    surface = by_kind["ui.surface"]
    assert surface.contract_version == "v1"
    assert surface.resources == ()


def test_ui_manifest_rejects_unknown_kind(editable_owner) -> None:
    owner = editable_owner(UI_TOML.replace('kind = "ui.query"', 'kind = "widget"'))
    with pytest.raises(ConfigError, match="неизвестный kind вклада"):
        load_ui_package(ROOT_PACKAGE, MANIFEST_PATH, owner=owner)


def test_ui_manifest_rejects_k_contract_version_v1(editable_owner) -> None:
    owner = editable_owner(UI_TOML.replace('kind = "ui.query"', 'kind = "command"'))
    with pytest.raises(ConfigError, match="contract_version должен быть v0"):
        load_ui_package(ROOT_PACKAGE, MANIFEST_PATH, owner=owner)


def test_ui_manifest_rejects_contract_version_v0(editable_owner) -> None:
    owner = editable_owner(
        UI_TOML.replace('contract_version = "v1"', 'contract_version = "v0"')
    )
    with pytest.raises(ConfigError, match="contract_version"):
        load_ui_package(ROOT_PACKAGE, MANIFEST_PATH, owner=owner)


def test_ui_manifest_rejects_other_owner(editable_owner) -> None:
    owner = editable_owner(UI_TOML)
    with pytest.raises(ConfigError, match="владелец"):
        load_ui_package("other_package", MANIFEST_PATH, owner=owner)


def test_ui_manifest_rejects_missing_file(editable_owner) -> None:
    owner = editable_owner(UI_TOML)
    with pytest.raises(ConfigError, match="манифест не найден"):
        load_ui_package(ROOT_PACKAGE, "resources/missing.toml", owner=owner)


def test_ui_manifest_rejects_unknown_payload_field(editable_owner) -> None:
    owner = editable_owner(
        UI_TOML.replace('presentation = "route"', 'presentation = "route"\nextra = 1')
    )
    with pytest.raises(ConfigError, match="ui.surface"):
        load_ui_package(ROOT_PACKAGE, MANIFEST_PATH, owner=owner)


def test_load_manifest_reads_toml_once_and_scaffold_handles_prereleases(
    editable_owner, monkeypatch: pytest.MonkeyPatch
) -> None:
    import serafima_plugin_sdk.manifest as manifest_mod
    from serafima_plugin_sdk import load_manifest
    from serafima_plugin_sdk.scaffold import _version_matches

    calls = 0
    original = manifest_mod._read_manifest

    def counting_read(package: str, path: str, *, owner):
        nonlocal calls
        calls += 1
        return original(package, path, owner=owner)

    monkeypatch.setattr("serafima_plugin_sdk.ui_manifest._read_manifest", counting_read)
    owner = editable_owner(UI_TOML)
    items = load_manifest(ROOT_PACKAGE, MANIFEST_PATH, owner=owner)
    assert len(items) == 3
    assert calls == 1

    assert _version_matches("0.3.0b3", ">=0.1,<1.0")
    assert _version_matches("0.3.0-beta.3", ">=0.3.0,<0.4")
    assert not _version_matches("0.3.0b3", ">=0.4.0")
