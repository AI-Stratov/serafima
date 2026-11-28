from __future__ import annotations

from dataclasses import dataclass

from serafima_plugin_api import ConfigError, ResourceRef
from serafima_plugin_api.context import JsonObject

from . import (
    COMMAND_KIND,
    CONTRACT_VERSION,
    SETTINGS_SCHEMA_KIND,
    ContributionRef,
    QueryDefinition,
    _exact_keys,
    _integer,
    _string,
    _string_list,
    parse_contribution_ref,
    parse_query_definition,
)

KIND = "cabinet.view"

_PAYLOAD_KEYS = {
    "title",
    "group",
    "order",
    "renderer",
    "query",
    "fields",
    "actions",
    "revision_field",
}

_FIELD_KEYS = {"id", "label", "type", "setting_ref", "options"}
_OPTION_KEYS = {"value", "label"}
_ACTION_KEYS = {"id", "title", "command_ref", "input_fields"}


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


def _parse_field(value: object, where: str) -> ViewField:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, _FIELD_KEYS, where)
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
        _exact_keys(option, _OPTION_KEYS, option_where)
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


def _parse_action(value: object, where: str) -> ViewAction:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _exact_keys(value, _ACTION_KEYS, where)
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
    _exact_keys(payload, _PAYLOAD_KEYS, "cabinet.view")
    fields = payload["fields"]
    if not isinstance(fields, list):
        raise ConfigError("fields должен быть массивом")
    actions = payload["actions"]
    if not isinstance(actions, list):
        raise ConfigError("actions должен быть массивом")
    query = parse_query_definition(payload["query"], "query")
    return CabinetViewContribution(
        local_id=local_id,
        kind=KIND,
        contract_version=CONTRACT_VERSION,
        payload=payload,
        title=_string(payload["title"], "title"),
        group=_string(payload["group"], "group"),
        order=_integer(payload["order"], "order"),
        renderer=_string(payload["renderer"], "renderer"),
        query=query,
        fields=tuple(
            _parse_field(item, f"fields[{index}]") for index, item in enumerate(fields)
        ),
        actions=tuple(
            _parse_action(item, f"actions[{index}]")
            for index, item in enumerate(actions)
        ),
        revision_field=_string(payload["revision_field"], "revision_field"),
        service_contracts=(query.contract,),
    )
