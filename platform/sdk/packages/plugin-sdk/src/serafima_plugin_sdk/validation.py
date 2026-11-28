from __future__ import annotations

from collections.abc import Iterable
from typing import TypeVar, cast

from serafima_plugin_api import ConfigError, Contribution
from serafima_plugin_api.context import JsonObject

from .contracts import QueryDefinition
from .contracts.cabinet import CabinetViewContribution, ViewField
from .contracts.commands import CommandContribution
from .contracts.docs import SelfDocsContribution
from .contracts.settings import SettingsSchemaContribution

T = TypeVar(
    "T",
    CabinetViewContribution,
    CommandContribution,
    SelfDocsContribution,
    SettingsSchemaContribution,
)


def _enum_values(schema: JsonObject) -> set[str]:
    return set(cast("list[str]", schema["enum"]))


def _schema_properties(schema: JsonObject) -> dict[str, JsonObject]:
    return cast("dict[str, JsonObject]", schema["properties"])


def validate_local_graph(
    contributions: Iterable[Contribution], *, provides: Iterable[str]
) -> None:
    items = tuple(contributions)
    known_contracts = set(provides)
    seen: set[tuple[str, str]] = set()
    for item in items:
        key = (item.kind, item.local_id)
        if key in seen:
            raise ConfigError(f"повтор вклада {item.kind}/{item.local_id}")
        seen.add(key)
    views = _by_local_id(items, CabinetViewContribution)
    commands = _by_local_id(items, CommandContribution)
    settings = _by_local_id(items, SettingsSchemaContribution)
    docs = _by_local_id(items, SelfDocsContribution)
    query_ids: set[str] = set()
    for item in items:
        for contract in item.service_contracts:
            if contract not in known_contracts:
                raise ConfigError(
                    f"service ref {contract} отсутствует в provides экземпляра"
                )
        query = _query_of(item)
        if query is not None:
            if query.id in query_ids:
                raise ConfigError(f"повтор query id: {query.id}")
            query_ids.add(query.id)
    for setting in settings.values():
        doc = docs.get(setting.docs_ref.local_id)
        if doc is None:
            raise ConfigError(
                f"docs_ref настройки {setting.local_id} указывает на несуществующую справку {setting.docs_ref.local_id}"
            )
        section_ids = {section.section_id for section in doc.sections}
        if setting.docs_ref.section_id not in section_ids:
            raise ConfigError(
                f"docs_ref настройки {setting.local_id} указывает на несуществующую секцию {setting.docs_ref.section_id}"
            )
    for doc in docs.values():
        for ref in doc.setting_refs:
            if ref.local_id not in settings:
                raise ConfigError(
                    f"справка {doc.local_id} ссылается на несуществующую настройку {ref.local_id}"
                )
        for ref in doc.command_refs:
            if ref.local_id not in commands:
                raise ConfigError(
                    f"справка {doc.local_id} ссылается на несуществующую команду {ref.local_id}"
                )
        for target in doc.ui_targets:
            view = views.get(target.view_id)
            if view is None:
                raise ConfigError(
                    f"справка {doc.local_id} ссылается на несуществующий view {target.view_id}"
                )
            field_ids = {field.id for field in view.fields}
            if target.field_id not in field_ids:
                raise ConfigError(
                    f"справка {doc.local_id} ссылается на несуществующее поле {target.field_id}"
                )
    settings_by_key = {setting.key: setting for setting in settings.values()}
    for view in views.values():
        fields = {field.id: field for field in view.fields}
        for field in view.fields:
            field_setting = settings.get(field.setting_ref.local_id)
            if field_setting is None:
                raise ConfigError(
                    f"поле {field.id} ссылается на несуществующую настройку {field.setting_ref.local_id}"
                )
            if field.type == "select" and _option_values(field) != _enum_values(
                field_setting.schema
            ):
                raise ConfigError(
                    f"options поля {field.id} не совпадают с enum настройки {field_setting.key}"
                )
        for action in view.actions:
            command = commands.get(action.command_ref.local_id)
            if command is None:
                raise ConfigError(
                    f"action {action.id} ссылается на несуществующую команду {action.command_ref.local_id}"
                )
            properties = _schema_properties(command.input_schema)
            for name in action.input_fields:
                if name not in fields:
                    raise ConfigError(
                        f"action {action.id} ссылается на несуществующее поле {name}"
                    )
                if name not in properties:
                    raise ConfigError(
                        f"action {action.id} передаёт поле {name}, отсутствующее в схеме команды"
                    )
                field = fields[name]
                prop = properties[name]
                if (
                    field.type == "select"
                    and "enum" in prop
                    and _option_values(field) != _enum_values(prop)
                ):
                    raise ConfigError(
                        f"options поля {name} не совпадают с enum команды {command.local_id}"
                    )
    for command in commands.values():
        for name, prop in _schema_properties(command.input_schema).items():
            keyed = settings_by_key.get(name)
            if (
                keyed is not None
                and "enum" in prop
                and _enum_values(prop) != _enum_values(keyed.schema)
            ):
                raise ConfigError(
                    f"enum команды {command.local_id} для {name} не совпадает с настройкой {keyed.key}"
                )


def _by_local_id(items: tuple[Contribution, ...], cls: type[T]) -> dict[str, T]:
    return {item.local_id: item for item in items if isinstance(item, cls)}


def _query_of(item: Contribution) -> QueryDefinition | None:
    if isinstance(item, CabinetViewContribution):
        return item.query
    if isinstance(item, CommandContribution):
        return item.request_query
    if isinstance(item, SettingsSchemaContribution):
        return item.history_query
    return None


def _option_values(field: ViewField) -> set[str]:
    return {option.value for option in field.options}
