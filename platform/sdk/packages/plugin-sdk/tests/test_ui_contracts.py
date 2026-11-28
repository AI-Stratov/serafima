import pytest

from serafima_plugin_api import ConfigError
from serafima_plugin_sdk import (
    DocsSectionRef,
    UiActionContent,
    UiBinding,
    UiComponentContent,
    UiCommandActivate,
    UiListContent,
    UiViewRefContent,
    parse_ui_placement,
    parse_ui_query,
    parse_ui_surface,
)

CONTEXT = "example.formatter.context.v0"


def _surface_payload(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "title": "Задачи",
        "context_contract": CONTEXT,
        "presentation": "route",
        "content": {
            "type": "component",
            "module_id": "tasks_view",
            "export_id": "TasksView",
            "props_contract": CONTEXT,
            "fallback": {
                "type": "component",
                "module_id": "tasks_fallback",
                "export_id": "TasksFallback",
                "props_contract": CONTEXT,
                "fallback": None,
            },
        },
        "help_ref": {"kind": "self.docs", "local_id": "usage", "section_id": "case"},
    }
    payload.update(overrides)
    return payload


def _placement_payload(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "target": {
            "role": "settings",
            "slot_id": "actions",
            "contract": "example.formatter.settings.read.v0",
            "context_contract": CONTEXT,
        },
        "order": 2,
        "content": {
            "type": "list",
            "title": "История",
            "query_id": "history",
            "rows_field": "changes",
            "row_key_field": "request_id",
            "columns": [
                {"field": "request_id", "title": "Запрос", "format": "text"},
                {"field": "state", "title": "Статус", "format": "status"},
                {"field": "done", "title": "Готово", "format": "boolean"},
            ],
            "actions": [
                {
                    "local_id": "open",
                    "title": "Открыть",
                    "activate": {
                        "type": "command",
                        "command_ref": {"kind": "command", "local_id": "set_case"},
                        "inputs": {
                            "case": {"source": "literal", "value": "upper"},
                            "request": {"source": "row", "path": ["request_id"]},
                        },
                    },
                }
            ],
        },
        "help_ref": None,
    }
    payload.update(overrides)
    return payload


def _query_payload(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "service": {"contract": "example.formatter.settings.read.v0"},
        "input_schema": {
            "type": "object",
            "required": [],
            "additionalProperties": False,
            "properties": {},
        },
    }
    payload.update(overrides)
    return payload


def test_surface_accepts_component_with_fallback() -> None:
    item = parse_ui_surface("tasks", _surface_payload())
    assert item.local_id == "tasks"
    assert item.kind == "ui.surface"
    assert item.contract_version == "v1"
    assert item.context_contract == CONTEXT
    content = item.content
    assert isinstance(content, UiComponentContent)
    fallback = content.fallback
    assert isinstance(fallback, UiComponentContent)
    assert fallback.fallback is None
    assert item.help_ref == DocsSectionRef(
        kind="self.docs", local_id="usage", section_id="case"
    )
    assert item.resources == ()
    assert item.service_contracts == ()
    item.validate()


def test_surface_accepts_view_ref_and_null_help_ref() -> None:
    payload = _surface_payload(
        content={
            "type": "view_ref",
            "view_ref": {"kind": "cabinet.view", "local_id": "settings"},
        },
        help_ref=None,
        presentation="window",
    )
    item = parse_ui_surface("tasks", payload)
    assert item.presentation == "window"
    content = item.content
    assert isinstance(content, UiViewRefContent)
    assert content.view_ref.local_id == "settings"
    assert item.help_ref is None


def test_surface_accepts_action_with_command_and_bindings() -> None:
    payload = _surface_payload(
        content={
            "type": "action",
            "title": "Верхний регистр",
            "activate": {
                "type": "command",
                "command_ref": {"kind": "command", "local_id": "set_case"},
                "inputs": {
                    "case": {"source": "literal", "value": True},
                    "path": {
                        "source": "form",
                        "path": ["a", "b", "c", "d", "e", "f", "g", "h"],
                    },
                },
            },
        },
        help_ref=None,
    )
    item = parse_ui_surface("tasks", payload)
    content = item.content
    assert isinstance(content, UiActionContent)
    activate = content.activate
    assert isinstance(activate, UiCommandActivate)
    assert activate.command_ref.local_id == "set_case"
    assert activate.inputs["case"] == UiBinding(source="literal", value=True, path=None)
    assert activate.inputs["path"].path == ("a", "b", "c", "d", "e", "f", "g", "h")


def test_placement_accepts_list_content() -> None:
    item = parse_ui_placement("history_actions", _placement_payload())
    assert item.target.slot_id == "actions"
    assert item.target.contract == "example.formatter.settings.read.v0"
    assert item.order == 2
    content = item.content
    assert isinstance(content, UiListContent)
    assert [column.format for column in content.columns] == [
        "text",
        "status",
        "boolean",
    ]
    action = content.actions[0]
    assert action.local_id == "open"
    assert isinstance(action.activate, UiCommandActivate)
    assert action.activate.command_ref.kind == "command"
    assert action.activate.inputs["request"].path == ("request_id",)
    assert action.activate.inputs["request"].source == "row"
    item.validate()


def test_query_computes_service_contracts() -> None:
    item = parse_ui_query("history", _query_payload())
    assert item.kind == "ui.query"
    assert item.contract == "example.formatter.settings.read.v0"
    assert item.service_contracts == ("example.formatter.settings.read.v0",)
    assert item.input_schema["type"] == "object"
    item.validate()


def test_surface_rejects_unknown_field() -> None:
    with pytest.raises(ConfigError, match="неизвестные поля: extra"):
        parse_ui_surface("tasks", _surface_payload(extra=1))


def test_surface_rejects_unknown_content_variant() -> None:
    payload = _surface_payload(content={"type": "widget"}, help_ref=None)
    with pytest.raises(ConfigError, match="content.type неизвестен"):
        parse_ui_surface("tasks", payload)


def test_surface_rejects_component_extra_field() -> None:
    content = _surface_payload()["content"]
    assert isinstance(content, dict)
    payload = _surface_payload(content={**content, "extra": 1}, help_ref=None)
    with pytest.raises(ConfigError, match="content: неизвестные поля: extra"):
        parse_ui_surface("tasks", payload)


def test_surface_rejects_component_in_fallback_with_fallback() -> None:
    content = {
        "type": "component",
        "module_id": "tasks_view",
        "export_id": "TasksView",
        "props_contract": CONTEXT,
        "fallback": {
            "type": "component",
            "module_id": "tasks_fallback",
            "export_id": "TasksFallback",
            "props_contract": CONTEXT,
            "fallback": {
                "type": "component",
                "module_id": "deeper",
                "export_id": "Deeper",
                "props_contract": CONTEXT,
                "fallback": None,
            },
        },
    }
    with pytest.raises(ConfigError, match="не может содержать component с fallback"):
        parse_ui_surface("tasks", _surface_payload(content=content, help_ref=None))


def test_surface_rejects_props_contract_mismatch() -> None:
    content = _surface_payload()["content"]
    assert isinstance(content, dict)
    payload = _surface_payload(
        content={**content, "props_contract": "example.other.v1"}, help_ref=None
    )
    with pytest.raises(ConfigError, match="props_contract не совпадает"):
        parse_ui_surface("tasks", payload)


def test_surface_rejects_props_contract_mismatch_in_fallback() -> None:
    content = _surface_payload()["content"]
    assert isinstance(content, dict)
    fallback = content["fallback"]
    assert isinstance(fallback, dict)
    content = {
        **content,
        "fallback": {**fallback, "props_contract": "example.other.v1"},
    }
    payload = _surface_payload(content=content, help_ref=None)
    with pytest.raises(
        ConfigError, match="content.fallback: props_contract не совпадает"
    ):
        parse_ui_surface("tasks", payload)


def test_surface_rejects_unknown_presentation() -> None:
    with pytest.raises(ConfigError, match="presentation"):
        parse_ui_surface("tasks", _surface_payload(presentation="modal"))


def test_surface_rejects_view_ref_foreign_kind() -> None:
    payload = _surface_payload(
        content={
            "type": "view_ref",
            "view_ref": {"kind": "settings.schema", "local_id": "case"},
        },
        help_ref=None,
    )
    with pytest.raises(ConfigError, match="view_ref.kind"):
        parse_ui_surface("tasks", payload)


def test_surface_rejects_help_ref_foreign_kind() -> None:
    payload = _surface_payload(
        help_ref={"kind": "command", "local_id": "set_case", "section_id": "case"}
    )
    with pytest.raises(ConfigError, match="kind должен быть self.docs"):
        parse_ui_surface("tasks", payload)


def test_surface_rejects_navigate_foreign_kind() -> None:
    payload = _surface_payload(
        content={
            "type": "action",
            "title": "Открыть",
            "activate": {
                "type": "navigate",
                "surface_ref": {"kind": "route", "local_id": "tasks"},
            },
        },
        help_ref=None,
    )
    with pytest.raises(ConfigError, match="surface_ref.kind должен быть surface"):
        parse_ui_surface("tasks", payload)


def test_surface_rejects_command_ref_foreign_kind() -> None:
    payload = _surface_payload(
        content={
            "type": "action",
            "title": "Верхний регистр",
            "activate": {
                "type": "command",
                "command_ref": {"kind": "cabinet.view", "local_id": "settings"},
                "inputs": {},
            },
        },
        help_ref=None,
    )
    with pytest.raises(ConfigError, match="command_ref.kind"):
        parse_ui_surface("tasks", payload)


def test_surface_rejects_unknown_activate_type() -> None:
    payload = _surface_payload(
        content={
            "type": "action",
            "title": "Верхний регистр",
            "activate": {
                "type": "open",
                "surface_ref": {"kind": "surface", "local_id": "tasks"},
            },
        },
        help_ref=None,
    )
    with pytest.raises(ConfigError, match="activate.type неизвестен"):
        parse_ui_surface("tasks", payload)


def test_surface_rejects_binding_unknown_source() -> None:
    payload = _surface_payload(
        content={
            "type": "action",
            "title": "Верхний регистр",
            "activate": {
                "type": "command",
                "command_ref": {"kind": "command", "local_id": "set_case"},
                "inputs": {"case": {"source": "state", "path": ["case"]}},
            },
        },
        help_ref=None,
    )
    with pytest.raises(ConfigError, match="inputs.case.source неизвестен"):
        parse_ui_surface("tasks", payload)


def test_surface_rejects_binding_extra_field() -> None:
    payload = _surface_payload(
        content={
            "type": "action",
            "title": "Верхний регистр",
            "activate": {
                "type": "command",
                "command_ref": {"kind": "command", "local_id": "set_case"},
                "inputs": {
                    "case": {"source": "literal", "value": "upper", "path": ["case"]}
                },
            },
        },
        help_ref=None,
    )
    with pytest.raises(ConfigError, match="inputs.case: неизвестные поля"):
        parse_ui_surface("tasks", payload)


def test_placement_rejects_empty_binding_path() -> None:
    payload = _placement_payload(
        content=_list_with_binding({"source": "row", "path": []})
    )
    with pytest.raises(ConfigError, match="длину 1..8"):
        parse_ui_placement("history_actions", payload)


def test_placement_rejects_nine_item_binding_path() -> None:
    payload = _placement_payload(
        content=_list_with_binding({"source": "row", "path": ["a"] * 9})
    )
    with pytest.raises(ConfigError, match="длину 1..8"):
        parse_ui_placement("history_actions", payload)


def test_placement_rejects_empty_string_in_binding_path() -> None:
    payload = _placement_payload(
        content=_list_with_binding({"source": "context", "path": ["a", ""]})
    )
    with pytest.raises(ConfigError, match="массивом непустых строк"):
        parse_ui_placement("history_actions", payload)


def test_placement_rejects_unknown_column_format() -> None:
    payload = _placement_payload(
        content=_list_content(
            columns=[{"field": "state", "title": "Статус", "format": "markdown"}]
        )
    )
    with pytest.raises(ConfigError, match="format неизвестен"):
        parse_ui_placement("history_actions", payload)


def test_placement_rejects_column_unknown_field() -> None:
    payload = _placement_payload(
        content=_list_content(
            columns=[{"field": "s", "title": "С", "format": "text", "width": 2}]
        )
    )
    with pytest.raises(ConfigError, match=r"columns\[0\]: неизвестные поля: width"):
        parse_ui_placement("history_actions", payload)


def test_placement_rejects_target_extra_field() -> None:
    target = _placement_payload()["target"]
    assert isinstance(target, dict)
    payload = _placement_payload(target={**target, "extra": 1})
    with pytest.raises(ConfigError, match="target: неизвестные поля: extra"):
        parse_ui_placement("history_actions", payload)


def test_placement_rejects_boolean_order() -> None:
    with pytest.raises(ConfigError, match="order должен быть целым числом"):
        parse_ui_placement("history_actions", _placement_payload(order=True))


def test_query_rejects_unknown_field() -> None:
    with pytest.raises(ConfigError, match="ui.query: неизвестные поля: extra"):
        parse_ui_query("history", _query_payload(extra=1))


def test_query_rejects_non_object_schema() -> None:
    payload = _query_payload(
        input_schema={"type": "string", "minLength": 1, "maxLength": 8}
    )
    with pytest.raises(ConfigError, match="input_schema.type должен быть object"):
        parse_ui_query("history", payload)


def _list_content(**overrides: object) -> dict[str, object]:
    content = _placement_payload()["content"]
    assert isinstance(content, dict)
    return {**content, **overrides}


def _list_with_binding(binding: dict[str, object]) -> dict[str, object]:
    actions = _list_content()["actions"]
    assert isinstance(actions, list) and actions
    action = actions[0]
    assert isinstance(action, dict)
    return _list_content(
        actions=[
            {
                **action,
                "activate": {
                    "type": "command",
                    "command_ref": {"kind": "command", "local_id": "set_case"},
                    "inputs": {"row": binding},
                },
            }
        ]
    )


def test_surface_accepts_absent_help_ref() -> None:
    payload = _surface_payload()
    payload.pop("help_ref")
    surface = parse_ui_surface("tasks", payload)
    assert surface.help_ref is None


def test_placement_accepts_absent_help_ref() -> None:
    payload = _placement_payload()
    payload.pop("help_ref")
    placement = parse_ui_placement("history_actions", payload)
    assert placement.help_ref is None


def test_component_accepts_absent_fallback() -> None:
    payload = _surface_payload()
    content = payload["content"]
    assert isinstance(content, dict)
    content.pop("fallback")
    surface = parse_ui_surface("tasks", payload)
    content = surface.content
    assert isinstance(content, UiComponentContent)
    assert content.fallback is None


def test_component_rejects_missing_required_field() -> None:
    payload = _surface_payload()
    content = payload["content"]
    assert isinstance(content, dict)
    content.pop("props_contract")
    with pytest.raises(ConfigError, match="content: отсутствуют поля: props_contract"):
        parse_ui_surface("tasks", payload)
