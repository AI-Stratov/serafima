from pathlib import Path

import pytest

from conftest import CONTRIBUTIONS_TOML, DOC_PATH, MANIFEST_PATH, ROOT_PACKAGE
from serafima_plugin_api import ConfigError, PackageIdentity
from serafima_plugin_sdk import (
    CabinetViewContribution,
    CommandContribution,
    SelfDocsContribution,
    SettingsSchemaContribution,
    load_contributions,
)


def _load(owner: PackageIdentity, path: str = MANIFEST_PATH):
    return load_contributions(ROOT_PACKAGE, path, owner=owner)


def test_manifest_symlink_outside_rejected(editable_owner, tmp_path: Path) -> None:
    owner = editable_owner()
    outside = tmp_path / "outside.toml"
    outside.write_text(CONTRIBUTIONS_TOML, encoding="utf-8")
    manifest = (
        tmp_path
        / "editable"
        / "src"
        / ROOT_PACKAGE
        / "resources"
        / "contributions.toml"
    )
    manifest.unlink()
    manifest.symlink_to(outside)
    with pytest.raises(ConfigError, match="манифест не найден"):
        _load(owner)


def test_loads_reference_manifest(editable_owner) -> None:
    owner = editable_owner()
    contributions = _load(owner)

    by_kind = {item.kind: item for item in contributions}
    assert set(by_kind) == {"settings.schema", "command", "cabinet.view", "self.docs"}
    assert [item.local_id for item in contributions] == [
        "case",
        "set_case",
        "settings",
        "usage",
    ]
    assert all(item.contract_version == "v0" for item in contributions)

    setting = by_kind["settings.schema"]
    assert isinstance(setting, SettingsSchemaContribution)
    assert setting.key == "case"
    assert setting.read_contract == "example.formatter.settings.read.v0"
    assert setting.history_query.id == "history"
    assert setting.docs_ref.section_id == "case"
    assert setting.service_contracts == (
        "example.formatter.settings.read.v0",
        "example.formatter.settings.set_case.v0",
        "example.formatter.settings.history.v0",
    )

    command = by_kind["command"]
    assert isinstance(command, CommandContribution)
    assert command.requires_resource_revision is True
    assert command.service_contracts == (
        "example.formatter.settings.set_case.v0",
        "example.formatter.requests.read.v0",
    )

    view = by_kind["cabinet.view"]
    assert isinstance(view, CabinetViewContribution)
    assert view.fields[0].id == "case"
    assert view.fields[0].options[1].value == "upper"
    assert view.service_contracts == ("example.formatter.settings.read.v0",)

    docs = by_kind["self.docs"]
    assert isinstance(docs, SelfDocsContribution)
    assert docs.doc_id == "usage"
    assert docs.sections[0].section_id == "case"
    assert docs.ui_targets[0].view_id == "settings"


def test_resources_resolved_with_digest(editable_owner, tmp_path: Path) -> None:
    owner = editable_owner()
    contributions = _load(owner)
    docs = next(item for item in contributions if item.kind == "self.docs")
    assert len(docs.resources) == 1
    ref = docs.resources[0]
    assert ref.package == ROOT_PACKAGE
    assert ref.path == DOC_PATH
    assert ref.media_type == "text/markdown"
    assert len(ref.sha256) == 64


def test_manifest_version_rejected(editable_owner) -> None:
    owner = editable_owner(
        CONTRIBUTIONS_TOML.replace("manifest_version = 1", "manifest_version = 2")
    )
    with pytest.raises(ConfigError, match="manifest_version"):
        _load(owner)


def test_unknown_manifest_key_rejected(editable_owner) -> None:
    owner = editable_owner(
        CONTRIBUTIONS_TOML.replace(
            "manifest_version = 1", "manifest_version = 1\nextra_key = 1"
        )
    )
    with pytest.raises(ConfigError, match="неизвестные ключи манифеста"):
        _load(owner)


def test_unknown_kind_rejected(editable_owner) -> None:
    owner = editable_owner(
        CONTRIBUTIONS_TOML.replace('kind = "cabinet.view"', 'kind = "widget"')
    )
    with pytest.raises(ConfigError, match="неизвестный kind"):
        _load(owner)


def test_unknown_contract_version_rejected(editable_owner) -> None:
    owner = editable_owner(
        CONTRIBUTIONS_TOML.replace(
            'contract_version = "v0"\n\n[contributions.payload]\ntitle = "Изменить регистр"',
            'contract_version = "v1"\n\n[contributions.payload]\ntitle = "Изменить регистр"',
        )
    )
    with pytest.raises(ConfigError, match="contract_version"):
        _load(owner)


def test_unknown_payload_field_rejected(editable_owner) -> None:
    owner = editable_owner(
        CONTRIBUTIONS_TOML.replace('scope = "server"', 'scope = "server"\nextra = true')
    )
    with pytest.raises(ConfigError, match="settings.schema"):
        _load(owner)


def test_unknown_query_field_rejected(editable_owner) -> None:
    owner = editable_owner(
        CONTRIBUTIONS_TOML.replace(
            '[contributions.payload.history_query]\nid = "history"',
            '[contributions.payload.history_query]\nid = "history"\nextra = 1',
        )
    )
    with pytest.raises(ConfigError, match="history_query"):
        _load(owner)


def test_manifest_path_traversal_rejected(editable_owner) -> None:
    owner = editable_owner()
    for path in (
        "../etc/contributions.toml",
        "/etc/contributions.toml",
        "resources//contributions.toml",
    ):
        with pytest.raises(ConfigError, match="недопустимый путь"):
            _load(owner, path)


def test_missing_manifest_rejected(editable_owner) -> None:
    owner = editable_owner()
    with pytest.raises(ConfigError, match="манифест не найден"):
        _load(owner, "resources/missing.toml")


def test_manifest_for_other_owner_rejected(editable_owner) -> None:
    owner = editable_owner()
    with pytest.raises(ConfigError, match="владелец"):
        load_contributions("other_package", MANIFEST_PATH, owner=owner)


def test_broken_toml_rejected(editable_owner) -> None:
    owner = editable_owner("manifest_version = 1\n[[contributions")
    with pytest.raises(ConfigError, match="не разбирается"):
        _load(owner)


def test_same_local_ids_in_two_instances(editable_owner) -> None:
    owner = editable_owner()
    first = _load(owner)
    second = _load(owner)
    assert [item.local_id for item in first] == [item.local_id for item in second]
