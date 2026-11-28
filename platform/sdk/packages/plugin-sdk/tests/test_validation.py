import pytest

from conftest import CONTRIBUTIONS_TOML, PROVIDES, ROOT_PACKAGE
from serafima_plugin_api import ConfigError, Contribution
from serafima_plugin_sdk import load_contributions, validate_local_graph


def _load(
    editable_owner, manifest: str = CONTRIBUTIONS_TOML
) -> tuple[Contribution, ...]:
    return load_contributions(
        ROOT_PACKAGE, "resources/contributions.toml", owner=editable_owner(manifest)
    )


def test_valid_reference_graph(editable_owner) -> None:
    validate_local_graph(_load(editable_owner), provides=PROVIDES)


def test_service_ref_missing_from_provides(editable_owner) -> None:
    contributions = _load(editable_owner)
    with pytest.raises(ConfigError, match="provides"):
        validate_local_graph(
            contributions, provides=PROVIDES - {"example.formatter.requests.read.v0"}
        )


def test_duplicate_kind_local_id(editable_owner) -> None:
    contributions = _load(editable_owner)
    with pytest.raises(ConfigError, match="повтор вклада"):
        validate_local_graph(contributions + contributions, provides=PROVIDES)


def test_duplicate_query_id(editable_owner) -> None:
    contributions = _load(
        editable_owner, CONTRIBUTIONS_TOML.replace('id = "settings"', 'id = "history"')
    )
    with pytest.raises(ConfigError, match="повтор query id"):
        validate_local_graph(contributions, provides=PROVIDES)


def test_broken_docs_ref(editable_owner) -> None:
    contributions = _load(
        editable_owner,
        CONTRIBUTIONS_TOML.replace(
            '[contributions.payload.docs_ref]\nkind = "self.docs"\nlocal_id = "usage"',
            '[contributions.payload.docs_ref]\nkind = "self.docs"\nlocal_id = "ghost"',
        ),
    )
    with pytest.raises(ConfigError, match="несуществующую справку"):
        validate_local_graph(contributions, provides=PROVIDES)


def test_broken_section_ref(editable_owner) -> None:
    contributions = _load(
        editable_owner,
        CONTRIBUTIONS_TOML.replace(
            '[contributions.payload.docs_ref]\nkind = "self.docs"\nlocal_id = "usage"\nsection_id = "case"',
            '[contributions.payload.docs_ref]\nkind = "self.docs"\nlocal_id = "usage"\nsection_id = "ghost"',
        ),
    )
    with pytest.raises(ConfigError, match="несуществующую секцию"):
        validate_local_graph(contributions, provides=PROVIDES)


def test_broken_ui_target_field(editable_owner) -> None:
    contributions = _load(
        editable_owner,
        CONTRIBUTIONS_TOML.replace('field_id = "case"', 'field_id = "ghost"'),
    )
    with pytest.raises(ConfigError, match="несуществующее поле"):
        validate_local_graph(contributions, provides=PROVIDES)


def test_broken_ui_target_view(editable_owner) -> None:
    contributions = _load(
        editable_owner,
        CONTRIBUTIONS_TOML.replace('view_id = "settings"', 'view_id = "ghost"'),
    )
    with pytest.raises(ConfigError, match="несуществующий view"):
        validate_local_graph(contributions, provides=PROVIDES)


def test_broken_setting_ref(editable_owner) -> None:
    contributions = _load(
        editable_owner,
        CONTRIBUTIONS_TOML.replace(
            'setting_refs = [{ kind = "settings.schema", local_id = "case" }]',
            'setting_refs = [{ kind = "settings.schema", local_id = "ghost" }]',
        ),
    )
    with pytest.raises(ConfigError, match="несуществующую настройку"):
        validate_local_graph(contributions, provides=PROVIDES)


def test_broken_command_ref(editable_owner) -> None:
    contributions = _load(
        editable_owner,
        CONTRIBUTIONS_TOML.replace(
            'command_refs = [{ kind = "command", local_id = "set_case" }]',
            'command_refs = [{ kind = "command", local_id = "ghost" }]',
        ),
    )
    with pytest.raises(ConfigError, match="несуществующую команду"):
        validate_local_graph(contributions, provides=PROVIDES)


def test_broken_field_setting_ref(editable_owner) -> None:
    contributions = _load(
        editable_owner,
        CONTRIBUTIONS_TOML.replace(
            '[contributions.payload.fields.setting_ref]\nkind = "settings.schema"\nlocal_id = "case"',
            '[contributions.payload.fields.setting_ref]\nkind = "settings.schema"\nlocal_id = "ghost"',
        ),
    )
    with pytest.raises(ConfigError, match="несуществующую настройку"):
        validate_local_graph(contributions, provides=PROVIDES)


def test_broken_action_command_ref(editable_owner) -> None:
    contributions = _load(
        editable_owner,
        CONTRIBUTIONS_TOML.replace(
            '[contributions.payload.actions.command_ref]\nkind = "command"\nlocal_id = "set_case"',
            '[contributions.payload.actions.command_ref]\nkind = "command"\nlocal_id = "ghost"',
        ),
    )
    with pytest.raises(ConfigError, match="несуществующую команду"):
        validate_local_graph(contributions, provides=PROVIDES)


def test_field_options_enum_mismatch(editable_owner) -> None:
    contributions = _load(
        editable_owner,
        CONTRIBUTIONS_TOML.replace(
            '[[contributions.payload.fields.options]]\nvalue = "lower"\nlabel = "Нижний"\n',
            "",
        ),
    )
    with pytest.raises(ConfigError, match="options"):
        validate_local_graph(contributions, provides=PROVIDES)


def test_command_enum_mismatch(editable_owner) -> None:
    contributions = _load(
        editable_owner,
        CONTRIBUTIONS_TOML.replace(
            '[contributions.payload.input_schema.properties.case]\ntype = "string"\nenum = ["preserve", "upper", "lower"]',
            '[contributions.payload.input_schema.properties.case]\ntype = "string"\nenum = ["preserve", "upper"]',
        ),
    )
    with pytest.raises(ConfigError, match="enum"):
        validate_local_graph(contributions, provides=PROVIDES)


def test_action_input_field_missing_in_command_schema(editable_owner) -> None:
    contributions = _load(
        editable_owner,
        CONTRIBUTIONS_TOML.replace(
            'input_fields = ["case"]', 'input_fields = ["ghost"]'
        ),
    )
    with pytest.raises(ConfigError, match="action"):
        validate_local_graph(contributions, provides=PROVIDES)
