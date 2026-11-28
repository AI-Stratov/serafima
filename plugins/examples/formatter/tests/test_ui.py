import pytest
from serafima_plugin_sdk import PluginHarness, compile_ui_catalog, load_ui_package
from serafima_plugin_sdk.contracts.ui import (
    DocsSectionRef,
    UiBinding,
    UiComponentContent,
    UiListContent,
    UiSurfaceContribution,
)

from serafima_example_formatter.plugin import create

pytestmark = pytest.mark.asyncio

FROZEN_SET_CASE_SHA256 = (
    "f44fc2346f170bb10859d5e28f56515ef3ffdd245407e7f189f0b1907d9beac2"
)


def test_manifest2_loads_all_contributions(artifact):
    contributions = load_ui_package(
        "serafima_example_formatter", "resources/contributions.toml", owner=artifact
    )
    kinds = sorted(f"{item.kind}/{item.local_id}" for item in contributions)
    assert kinds == [
        "cabinet.view/settings",
        "command/set_case",
        "self.docs/usage",
        "settings.schema/case",
        "ui.query/history_list",
        "ui.surface/case_form",
        "ui.surface/case_history",
    ]
    k_versions = {
        item.kind: item.contract_version
        for item in contributions
        if item.kind not in ("ui.surface", "ui.query")
    }
    assert set(k_versions.values()) == {"v0"}
    surface = next(item for item in contributions if item.kind == "ui.surface")
    assert surface.contract_version == "v1"
    query = next(item for item in contributions if item.kind == "ui.query")
    assert query.contract_version == "v1"


def test_case_form_surface_references_managed_command(artifact):
    contributions = load_ui_package(
        "serafima_example_formatter", "resources/contributions.toml", owner=artifact
    )
    surface = next(
        item
        for item in contributions
        if isinstance(item, UiSurfaceContribution) and item.local_id == "case_form"
    )
    assert isinstance(surface.content, UiComponentContent)
    assert surface.content.module_id == "formatter-ui"
    assert surface.content.export_id == "FormatterCaseForm"
    assert surface.content.props_contract == surface.context_contract == "ui.empty.v1"
    activate = surface.content.fallback.activate
    assert activate.command_ref.kind == "command"
    assert activate.command_ref.local_id == "set_case"
    assert activate.inputs == {
        "case": UiBinding(source="form", value=None, path=("case",))
    }
    assert surface.help_ref.section_id == "case"


def test_surface_service_contracts_empty(artifact):
    contributions = load_ui_package(
        "serafima_example_formatter", "resources/contributions.toml", owner=artifact
    )
    surface = next(
        item
        for item in contributions
        if isinstance(item, UiSurfaceContribution) and item.local_id == "case_form"
    )
    assert surface.service_contracts == ()


def test_case_history_surface_is_list_over_ui_query(artifact):
    contributions = load_ui_package(
        "serafima_example_formatter", "resources/contributions.toml", owner=artifact
    )
    query = next(item for item in contributions if item.kind == "ui.query")
    assert query.local_id == "history_list"
    assert query.contract == "example.formatter.ui.history.v0"
    assert query.input_schema == {
        "type": "object",
        "required": [],
        "additionalProperties": False,
        "properties": {},
    }
    surface = next(
        item
        for item in contributions
        if isinstance(item, UiSurfaceContribution) and item.local_id == "case_history"
    )
    content = surface.content
    assert isinstance(content, UiListContent)
    assert content.title == surface.title == "История регистра"
    assert surface.context_contract == "ui.empty.v1"
    assert surface.presentation == "route"
    assert content.query_id == "history_list"
    assert content.rows_field == "changes"
    assert content.row_key_field == "request_id"
    assert [
        (column.field, column.title, column.format) for column in content.columns
    ] == [("case", "Регистр", "text")]
    assert content.actions == ()
    assert surface.help_ref == DocsSectionRef(
        kind="self.docs", local_id="usage", section_id="history"
    )


async def test_frozen_command_definition_sha(tmp_path, artifact):
    async with PluginHarness(
        create, {}, "formatter", tmp_path / "state", artifact
    ) as harness:
        core = compile_ui_catalog(harness.snapshot(), ["formatter"])
        row = next(
            item
            for item in core.command_definitions
            if item["command_id"] == "set_case"
        )
        assert row["definition_sha256"] == FROZEN_SET_CASE_SHA256
