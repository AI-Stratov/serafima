from __future__ import annotations

from dataclasses import dataclass
from typing import cast

from serafima_plugin_api import ConfigError, JsonValue, ResourceRef
from serafima_plugin_api.context import JsonObject

from . import (
    CONTRACT_VERSION,
    DocsSectionRef,
    QueryDefinition,
    _exact_keys,
    _string,
    parse_docs_section_ref,
    parse_query_definition,
    parse_service_ref,
    validate_string_schema,
)

KIND = "settings.schema"

_PAYLOAD_KEYS = {
    "key",
    "title",
    "scope",
    "schema",
    "default",
    "read",
    "update",
    "history",
    "history_query",
    "docs_ref",
}


@dataclass(frozen=True)
class SettingsSchemaContribution:
    local_id: str
    kind: str
    contract_version: str
    payload: JsonObject
    key: str
    title: str
    scope: str
    schema: JsonObject
    default: JsonValue
    read_contract: str
    update_contract: str
    history_contract: str
    history_query: QueryDefinition
    docs_ref: DocsSectionRef
    resources: tuple[ResourceRef, ...] = ()
    service_contracts: tuple[str, ...] = ()

    def validate(self) -> None:
        parse_settings(self.local_id, self.payload)


def parse_settings(local_id: str, payload: object) -> SettingsSchemaContribution:
    if not isinstance(payload, dict):
        raise ConfigError("payload вклада settings.schema должен быть объектом")
    _exact_keys(payload, _PAYLOAD_KEYS, "settings.schema")
    schema = validate_string_schema(payload["schema"], "schema")
    default = payload["default"]
    if default not in cast("list[JsonValue]", schema["enum"]):
        raise ConfigError(f"default {default!r} вне enum настройки")
    read = parse_service_ref(payload["read"], "read")
    update = parse_service_ref(payload["update"], "update")
    history = parse_service_ref(payload["history"], "history")
    history_query = parse_query_definition(payload["history_query"], "history_query")
    docs_ref = parse_docs_section_ref(payload["docs_ref"], "docs_ref")
    return SettingsSchemaContribution(
        local_id=local_id,
        kind=KIND,
        contract_version=CONTRACT_VERSION,
        payload=payload,
        key=_string(payload["key"], "key"),
        title=_string(payload["title"], "title"),
        scope=_string(payload["scope"], "scope"),
        schema=schema,
        default=default,
        read_contract=read,
        update_contract=update,
        history_contract=history,
        history_query=history_query,
        docs_ref=docs_ref,
        service_contracts=tuple(
            dict.fromkeys((read, update, history, history_query.contract))
        ),
    )
