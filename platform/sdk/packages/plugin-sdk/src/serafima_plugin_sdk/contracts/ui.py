from __future__ import annotations

from dataclasses import dataclass
from typing import cast

from serafima_plugin_api import ConfigError, JsonValue, ResourceRef
from serafima_plugin_api.context import JsonObject

from . import (
    CABINET_VIEW_KIND,
    COMMAND_KIND,
    CONTRACT_VERSION,
    SETTINGS_SCHEMA_KIND,
    ContributionRef,
    DocsSectionRef,
    QueryDefinition,
    _closed_keys,
    _exact_keys,
    _integer,
    _string,
    _string_list,
    parse_contribution_ref,
    parse_docs_section_ref,
    parse_query_definition,
    parse_service_ref,
    validate_object_schema,
)

UI_SURFACE_KIND = "ui.surface"
UI_PLACEMENT_KIND = "ui.placement"
UI_QUERY_KIND = "ui.query"
UI_CONTRACT_VERSION = "v1"

_SURFACE_REF_KIND = "surface"
_PRESENTATIONS = frozenset({"route", "window"})
_ROW_BINDING_SOURCES = frozenset({"context", "row", "form"})
_COLUMN_FORMATS = frozenset({"text", "status", "boolean"})

_SURFACE_KEYS = {"title", "context_contract", "presentation", "content", "help_ref"}
_PLACEMENT_KEYS = {"target", "order", "content", "help_ref"}
_COMPONENT_REQUIRED = {"type", "module_id", "export_id", "props_contract"}
_TARGET_KEYS = {"role", "slot_id", "contract", "context_contract"}
_QUERY_KEYS = {"service", "input_schema"}


@dataclass(frozen=True)
class UiBinding:
    source: str
    value: JsonValue | None
    path: tuple[str, ...] | None


@dataclass(frozen=True)
class UiCommandActivate:
    command_ref: ContributionRef
    inputs: dict[str, UiBinding]


@dataclass(frozen=True)
class UiNavigateActivate:
    surface_ref: ContributionRef


type UiActivate = UiCommandActivate | UiNavigateActivate


@dataclass(frozen=True)
class UiColumn:
    field: str
    title: str
    format: str


@dataclass(frozen=True)
class UiListAction:
    local_id: str
    title: str
    activate: UiActivate


@dataclass(frozen=True)
class UiComponentContent:
    module_id: str
    export_id: str
    props_contract: str
    fallback: UiContent | None


@dataclass(frozen=True)
class UiViewRefContent:
    view_ref: ContributionRef


@dataclass(frozen=True)
class UiActionContent:
    title: str
    activate: UiActivate


@dataclass(frozen=True)
class UiListContent:
    title: str
    query_id: str
    rows_field: str
    row_key_field: str
    columns: tuple[UiColumn, ...]
    actions: tuple[UiListAction, ...]


type UiContent = (
    UiComponentContent | UiViewRefContent | UiActionContent | UiListContent
)


@dataclass(frozen=True)
class UiPlacementTarget:
    role: str
    slot_id: str
    contract: str
    context_contract: str


@dataclass(frozen=True)
class UiSurfaceContribution:
    local_id: str
    kind: str
    contract_version: str
    payload: JsonObject
    title: str
    context_contract: str
    presentation: str
    content: UiContent
    help_ref: DocsSectionRef | None
    resources: tuple[ResourceRef, ...] = ()
    service_contracts: tuple[str, ...] = ()

    def validate(self) -> None:
        parse_ui_surface(self.local_id, self.payload)


@dataclass(frozen=True)
class UiPlacementContribution:
    local_id: str
    kind: str
    contract_version: str
    payload: JsonObject
    target: UiPlacementTarget
    order: int
    content: UiContent
    help_ref: DocsSectionRef | None
    resources: tuple[ResourceRef, ...] = ()
    service_contracts: tuple[str, ...] = ()

    def validate(self) -> None:
        parse_ui_placement(self.local_id, self.payload)


@dataclass(frozen=True)
class UiQueryContribution:
    local_id: str
    kind: str
    contract_version: str
    payload: JsonObject
    contract: str
    input_schema: JsonObject
    resources: tuple[ResourceRef, ...] = ()
    service_contracts: tuple[str, ...] = ()

    def validate(self) -> None:
        parse_ui_query(self.local_id, self.payload)


def parse_ui_surface(local_id: str, payload: object) -> UiSurfaceContribution:
    if not isinstance(payload, dict):
        raise ConfigError("payload вклада ui.surface должен быть объектом")
    _closed_keys(payload, _SURFACE_KEYS, {"help_ref"}, "ui.surface")
    presentation = payload["presentation"]
    if not isinstance(presentation, str) or presentation not in _PRESENTATIONS:
        raise ConfigError(f"presentation должен быть одним из {sorted(_PRESENTATIONS)}")
    context_contract = _string(payload["context_contract"], "context_contract")
    content = _parse_content(payload["content"], "content", in_fallback=False)
    _check_content_contract(content, context_contract, "content")
    return UiSurfaceContribution(
        local_id=local_id,
        kind=UI_SURFACE_KIND,
        contract_version=UI_CONTRACT_VERSION,
        payload=cast(JsonObject, payload),
        title=_string(payload["title"], "title"),
        context_contract=context_contract,
        presentation=presentation,
        content=content,
        help_ref=_parse_help_ref(payload.get("help_ref"), "help_ref"),
    )


def parse_ui_placement(local_id: str, payload: object) -> UiPlacementContribution:
    if not isinstance(payload, dict):
        raise ConfigError("payload вклада ui.placement должен быть объектом")
    _closed_keys(payload, _PLACEMENT_KEYS, {"help_ref"}, "ui.placement")
    target = payload["target"]
    if not isinstance(target, dict):
        raise ConfigError("target должен быть объектом")
    _exact_keys(target, _TARGET_KEYS, "target")
    context_contract = _string(target["context_contract"], "target.context_contract")
    content = _parse_content(payload["content"], "content", in_fallback=False)
    _check_content_contract(content, context_contract, "content")
    return UiPlacementContribution(
        local_id=local_id,
        kind=UI_PLACEMENT_KIND,
        contract_version=UI_CONTRACT_VERSION,
        payload=cast(JsonObject, payload),
        target=UiPlacementTarget(
            role=_string(target["role"], "target.role"),
            slot_id=_string(target["slot_id"], "target.slot_id"),
            contract=_string(target["contract"], "target.contract"),
            context_contract=context_contract,
        ),
        order=_integer(payload["order"], "order"),
        content=content,
        help_ref=_parse_help_ref(payload.get("help_ref"), "help_ref"),
    )


def parse_ui_query(local_id: str, payload: object) -> UiQueryContribution:
    if not isinstance(payload, dict):
        raise ConfigError("payload вклада ui.query должен быть объектом")
    _exact_keys(payload, _QUERY_KEYS, "ui.query")
    contract = parse_service_ref(payload["service"], "service")
    return UiQueryContribution(
        local_id=local_id,
        kind=UI_QUERY_KIND,
        contract_version=UI_CONTRACT_VERSION,
        payload=cast(JsonObject, payload),
        contract=contract,
        input_schema=validate_object_schema(payload["input_schema"], "input_schema"),
        service_contracts=(contract,),
    )


def _parse_help_ref(value: object, where: str) -> DocsSectionRef | None:
    if value is None:
        return None
    return parse_docs_section_ref(value, where)


def _parse_content(value: object, where: str, *, in_fallback: bool) -> UiContent:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    content_type = value.get("type")
    if content_type == "component":
        return _parse_component(value, where, in_fallback=in_fallback)
    if content_type == "view_ref":
        _exact_keys(value, {"type", "view_ref"}, where)
        view_ref = parse_contribution_ref(value["view_ref"], f"{where}.view_ref")
        if view_ref.kind != CABINET_VIEW_KIND:
            raise ConfigError(f"{where}.view_ref.kind должен быть {CABINET_VIEW_KIND}")
        return UiViewRefContent(view_ref=view_ref)
    if content_type == "action":
        _exact_keys(value, {"type", "title", "activate"}, where)
        return UiActionContent(
            title=_string(value["title"], f"{where}.title"),
            activate=_parse_activate(value["activate"], f"{where}.activate"),
        )
    if content_type == "list":
        return _parse_list(value, where)
    raise ConfigError(f"{where}.type неизвестен: {content_type!r}")


def _parse_component(
    value: dict[object, object], where: str, *, in_fallback: bool
) -> UiComponentContent:
    _closed_keys(
        value,
        _COMPONENT_REQUIRED | {"fallback"},
        {"fallback"},
        where,
    )
    fallback = value.get("fallback")
    parsed_fallback = None
    if fallback is not None:
        if in_fallback:
            raise ConfigError(
                f"{where}.fallback не может содержать component с fallback"
            )
        parsed_fallback = _parse_content(
            fallback, f"{where}.fallback", in_fallback=True
        )
    return UiComponentContent(
        module_id=_string(value["module_id"], f"{where}.module_id"),
        export_id=_string(value["export_id"], f"{where}.export_id"),
        props_contract=_string(value["props_contract"], f"{where}.props_contract"),
        fallback=parsed_fallback,
    )


def _parse_list(value: dict[object, object], where: str) -> UiListContent:
    _exact_keys(
        value,
        {
            "type",
            "title",
            "query_id",
            "rows_field",
            "row_key_field",
            "columns",
            "actions",
        },
        where,
    )
    columns = value["columns"]
    if not isinstance(columns, list):
        raise ConfigError(f"{where}.columns должен быть массивом")
    actions = value["actions"]
    if not isinstance(actions, list):
        raise ConfigError(f"{where}.actions должен быть массивом")
    return UiListContent(
        title=_string(value["title"], f"{where}.title"),
        query_id=_string(value["query_id"], f"{where}.query_id"),
        rows_field=_string(value["rows_field"], f"{where}.rows_field"),
        row_key_field=_string(value["row_key_field"], f"{where}.row_key_field"),
        columns=tuple(
            _parse_column(item, f"{where}.columns[{index}]")
            for index, item in enumerate(columns)
        ),
        actions=tuple(
            _parse_list_action(item, f"{where}.actions[{index}]")
            for index, item in enumerate(actions)
        ),
    )


def _parse_list_action(value: object, where: str) -> UiListAction:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"local_id", "title", "activate"}, where)
    return UiListAction(
        local_id=_string(value["local_id"], f"{where}.local_id"),
        title=_string(value["title"], f"{where}.title"),
        activate=_parse_activate(value["activate"], f"{where}.activate"),
    )


def _parse_column(value: object, where: str) -> UiColumn:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, {"field", "title", "format"}, where)
    column_format = value["format"]
    if not isinstance(column_format, str) or column_format not in _COLUMN_FORMATS:
        raise ConfigError(f"{where}.format неизвестен: {column_format!r}")
    return UiColumn(
        field=_string(value["field"], f"{where}.field"),
        title=_string(value["title"], f"{where}.title"),
        format=column_format,
    )


def _parse_activate(value: object, where: str) -> UiActivate:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    activate_type = value.get("type")
    if activate_type == "command":
        _exact_keys(value, {"type", "command_ref", "inputs"}, where)
        command_ref = parse_contribution_ref(
            value["command_ref"], f"{where}.command_ref"
        )
        if command_ref.kind != COMMAND_KIND:
            raise ConfigError(f"{where}.command_ref.kind должен быть {COMMAND_KIND}")
        return UiCommandActivate(
            command_ref=command_ref,
            inputs=_parse_bindings(value["inputs"], f"{where}.inputs"),
        )
    if activate_type == "navigate":
        _exact_keys(value, {"type", "surface_ref"}, where)
        ref = value["surface_ref"]
        if not isinstance(ref, dict):
            raise ConfigError(f"{where}.surface_ref должен быть объектом")
        _exact_keys(ref, {"kind", "local_id"}, f"{where}.surface_ref")
        if ref["kind"] != _SURFACE_REF_KIND:
            raise ConfigError(f"{where}.surface_ref.kind должен быть surface")
        return UiNavigateActivate(
            surface_ref=ContributionRef(
                kind=_SURFACE_REF_KIND,
                local_id=_string(ref["local_id"], f"{where}.surface_ref.local_id"),
            )
        )
    raise ConfigError(f"{where}.type неизвестен: {activate_type!r}")


def _parse_bindings(value: object, where: str) -> dict[str, UiBinding]:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    return {
        name: _parse_binding(item, f"{where}.{name}") for name, item in value.items()
    }


def _parse_binding(value: object, where: str) -> UiBinding:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    source = value.get("source")
    if source == "literal":
        _exact_keys(value, {"source", "value"}, where)
        return UiBinding(
            source="literal", value=cast("JsonValue", value["value"]), path=None
        )
    if isinstance(source, str) and source in _ROW_BINDING_SOURCES:
        _exact_keys(value, {"source", "path"}, where)
        path = value["path"]
        if not isinstance(path, list) or not all(
            isinstance(item, str) and item for item in path
        ):
            raise ConfigError(f"{where}.path должен быть массивом непустых строк")
        if not 1 <= len(path) <= 8:
            raise ConfigError(f"{where}.path должен иметь длину 1..8")
        return UiBinding(source=source, value=None, path=tuple(path))
    raise ConfigError(f"{where}.source неизвестен: {source!r}")


def _check_content_contract(
    content: UiContent, context_contract: str, where: str
) -> None:
    if isinstance(content, UiComponentContent):
        if content.props_contract != context_contract:
            raise ConfigError(
                f"{where}: props_contract не совпадает с context_contract: "
                f"{content.props_contract}"
            )
        if content.fallback is not None:
            _check_content_contract(
                content.fallback, context_contract, f"{where}.fallback"
            )


_VIEW_PAYLOAD_KEYS = {
    "title",
    "group",
    "order",
    "renderer",
    "query",
    "fields",
    "actions",
    "revision_field",
}
_VIEW_FIELD_KEYS = {"id", "label", "type", "setting_ref", "options"}
_VIEW_OPTION_KEYS = {"value", "label"}
_VIEW_ACTION_KEYS = {"id", "title", "command_ref", "input_fields"}


@dataclass(frozen=True)
class SelectOption:
    value: str
    label: str


@dataclass(frozen=True)
class ViewField:
    id: str
    label: str
    type: str
    setting_ref: ContributionRef
    options: tuple[SelectOption, ...]


@dataclass(frozen=True)
class ViewAction:
    id: str
    title: str
    command_ref: ContributionRef
    input_fields: tuple[str, ...]


@dataclass(frozen=True)
class CabinetViewContribution:
    local_id: str
    kind: str
    contract_version: str
    payload: JsonObject
    title: str
    group: str
    order: int
    renderer: str
    query: QueryDefinition
    fields: tuple[ViewField, ...]
    actions: tuple[ViewAction, ...]
    revision_field: str
    resources: tuple[ResourceRef, ...] = ()
    service_contracts: tuple[str, ...] = ()

    def validate(self) -> None:
        parse_view(self.local_id, self.payload)


def _parse_view_field(value: object, where: str) -> ViewField:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, _VIEW_FIELD_KEYS, where)
    setting_ref = parse_contribution_ref(value["setting_ref"], f"{where}.setting_ref")
    if setting_ref.kind != SETTINGS_SCHEMA_KIND:
        raise ConfigError(
            f"{where}.setting_ref.kind должен быть {SETTINGS_SCHEMA_KIND}"
        )
    options = value["options"]
    if not isinstance(options, list):
        raise ConfigError(f"{where}.options должен быть массивом")
    parsed_options = []
    for index, option in enumerate(options):
        option_where = f"{where}.options[{index}]"
        if not isinstance(option, dict):
            raise ConfigError(f"{option_where} должен быть объектом")
        _exact_keys(option, _VIEW_OPTION_KEYS, option_where)
        parsed_options.append(
            SelectOption(
                value=_string(option["value"], f"{option_where}.value"),
                label=_string(option["label"], f"{option_where}.label"),
            )
        )
    return ViewField(
        id=_string(value["id"], f"{where}.id"),
        label=_string(value["label"], f"{where}.label"),
        type=_string(value["type"], f"{where}.type"),
        setting_ref=setting_ref,
        options=tuple(parsed_options),
    )


def _parse_view_action(value: object, where: str) -> ViewAction:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, _VIEW_ACTION_KEYS, where)
    command_ref = parse_contribution_ref(value["command_ref"], f"{where}.command_ref")
    if command_ref.kind != COMMAND_KIND:
        raise ConfigError(f"{where}.command_ref.kind должен быть {COMMAND_KIND}")
    return ViewAction(
        id=_string(value["id"], f"{where}.id"),
        title=_string(value["title"], f"{where}.title"),
        command_ref=command_ref,
        input_fields=tuple(
            _string(item, f"{where}.input_fields")
            for item in _string_list(value["input_fields"], f"{where}.input_fields")
        ),
    )


def parse_view(local_id: str, payload: object) -> CabinetViewContribution:
    if not isinstance(payload, dict):
        raise ConfigError("payload вклада cabinet.view должен быть объектом")
    _exact_keys(payload, _VIEW_PAYLOAD_KEYS, "cabinet.view")
    fields = payload["fields"]
    if not isinstance(fields, list):
        raise ConfigError("fields должен быть массивом")
    actions = payload["actions"]
    if not isinstance(actions, list):
        raise ConfigError("actions должен быть массивом")
    query = parse_query_definition(payload["query"], "query")
    return CabinetViewContribution(
        local_id=local_id,
        kind=CABINET_VIEW_KIND,
        contract_version=CONTRACT_VERSION,
        payload=payload,
        title=_string(payload["title"], "title"),
        group=_string(payload["group"], "group"),
        order=_integer(payload["order"], "order"),
        renderer=_string(payload["renderer"], "renderer"),
        query=query,
        fields=tuple(
            _parse_view_field(item, f"fields[{index}]")
            for index, item in enumerate(fields)
        ),
        actions=tuple(
            _parse_view_action(item, f"actions[{index}]")
            for index, item in enumerate(actions)
        ),
        revision_field=_string(payload["revision_field"], "revision_field"),
        service_contracts=(query.contract,),
    )
