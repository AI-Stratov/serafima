from __future__ import annotations

from dataclasses import dataclass
from typing import cast

from serafima_plugin_api import ConfigError
from serafima_plugin_api.context import JsonObject

SETTINGS_SCHEMA_KIND = "settings.schema"
COMMAND_KIND = "command"
CABINET_VIEW_KIND = "cabinet.view"
SELF_DOCS_KIND = "self.docs"
CONTRACT_VERSION = "v0"

KINDS = frozenset(
    {SETTINGS_SCHEMA_KIND, COMMAND_KIND, CABINET_VIEW_KIND, SELF_DOCS_KIND}
)

SCHEMA_KEYS = frozenset(
    {
        "type",
        "properties",
        "required",
        "enum",
        "additionalProperties",
        "minLength",
        "maxLength",
        "minimum",
        "maximum",
    }
)


@dataclass(frozen=True)
class ContributionRef:
    kind: str
    local_id: str


@dataclass(frozen=True)
class DocsSectionRef:
    kind: str
    local_id: str
    section_id: str


@dataclass(frozen=True)
class QueryDefinition:
    id: str
    contract: str
    input_schema: JsonObject


def _allowed_keys(value: dict[object, object], keys: set[str], where: str) -> None:
    unknown = set(map(str, value)) - keys
    if unknown:
        raise ConfigError(f"{where}: неизвестные поля: {', '.join(sorted(unknown))}")


def _exact_keys(value: dict[object, object], keys: set[str], where: str) -> None:
    _allowed_keys(value, keys, where)
    missing = keys - set(map(str, value))
    if missing:
        raise ConfigError(f"{where}: отсутствуют поля: {', '.join(sorted(missing))}")


def _closed_keys(
    value: dict[object, object], keys: set[str], optional: set[str], where: str
) -> None:
    _allowed_keys(value, keys, where)
    missing = keys - optional - set(map(str, value))
    if missing:
        raise ConfigError(f"{where}: отсутствуют поля: {', '.join(sorted(missing))}")


def _string(value: object, where: str) -> str:
    if not isinstance(value, str) or not value:
        raise ConfigError(f"{where} должен быть непустой строкой")
    return value


def _integer(value: object, where: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"{where} должен быть целым числом")
    return value


def _string_list(value: object, where: str) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ConfigError(f"{where} должен быть массивом строк")
    return value


def validate_schema_node(node: object, where: str) -> JsonObject:
    if not isinstance(node, dict):
        raise ConfigError(f"{where} должен быть объектом")
    _allowed_keys(cast(dict[object, object], node), set(SCHEMA_KEYS), where)
    if "type" in node and not isinstance(node["type"], str):
        raise ConfigError(f"{where}.type должен быть строкой")
    properties = node.get("properties")
    if properties is not None:
        if not isinstance(properties, dict):
            raise ConfigError(f"{where}.properties должен быть объектом")
        for name, sub in properties.items():
            validate_schema_node(sub, f"{where}.properties.{name}")
    if "required" in node:
        _string_list(node["required"], f"{where}.required")
    if "enum" in node:
        enum = _string_list(node["enum"], f"{where}.enum")
        if not enum:
            raise ConfigError(f"{where}.enum должен быть непустым")
    if "additionalProperties" in node and not isinstance(
        node["additionalProperties"], bool
    ):
        raise ConfigError(f"{where}.additionalProperties должен быть булевым")
    for key in ("minLength", "maxLength"):
        if key in node:
            _integer(node[key], f"{where}.{key}")
    for key in ("minimum", "maximum"):
        if key in node:
            value = node[key]
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ConfigError(f"{where}.{key} должен быть числом")
    return cast(JsonObject, node)


def validate_object_schema(node: object, where: str) -> JsonObject:
    schema = validate_schema_node(node, where)
    if schema.get("type") != "object":
        raise ConfigError(f"{where}.type должен быть object")
    for key in ("properties", "required", "additionalProperties"):
        if key not in schema:
            raise ConfigError(f"{where}: отсутствует поле {key}")
    if schema["additionalProperties"] is not False:
        raise ConfigError(f"{where}.additionalProperties должен быть false")
    unknown_required = set(cast("list[str]", schema["required"])) - set(
        cast("dict[str, object]", schema["properties"])
    )
    if unknown_required:
        raise ConfigError(
            f"{where}: required вне properties: {', '.join(sorted(unknown_required))}"
        )
    return schema


def validate_string_schema(node: object, where: str) -> JsonObject:
    schema = validate_schema_node(node, where)
    if schema.get("type") != "string":
        raise ConfigError(f"{where}.type должен быть string")
    enum = schema.get("enum")
    if (
        not isinstance(enum, list)
        or not enum
        or not all(isinstance(i, str) for i in enum)
    ):
        raise ConfigError(f"{where}.enum должен быть непустым массивом строк")
    return schema


def parse_service_ref(value: object, where: str) -> str:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом с полем contract")
    _exact_keys(value, {"contract"}, where)
    return _string(value["contract"], f"{where}.contract")


def parse_contribution_ref(value: object, where: str) -> ContributionRef:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом ссылки на вклад")
    _exact_keys(value, {"kind", "local_id"}, where)
    kind = _string(value["kind"], f"{where}.kind")
    if kind not in KINDS:
        raise ConfigError(f"{where}.kind неизвестен: {kind}")
    return ContributionRef(
        kind=kind, local_id=_string(value["local_id"], f"{where}.local_id")
    )


def parse_docs_section_ref(value: object, where: str) -> DocsSectionRef:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом ссылки на секцию справки")
    _exact_keys(value, {"kind", "local_id", "section_id"}, where)
    kind = _string(value["kind"], f"{where}.kind")
    if kind != SELF_DOCS_KIND:
        raise ConfigError(f"{where}.kind должен быть {SELF_DOCS_KIND}")
    return DocsSectionRef(
        kind=kind,
        local_id=_string(value["local_id"], f"{where}.local_id"),
        section_id=_string(value["section_id"], f"{where}.section_id"),
    )


def parse_query_definition(value: object, where: str) -> QueryDefinition:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть объектом query-определения")
    _exact_keys(value, {"id", "service", "input_schema"}, where)
    return QueryDefinition(
        id=_string(value["id"], f"{where}.id"),
        contract=parse_service_ref(value["service"], f"{where}.service"),
        input_schema=validate_object_schema(
            value["input_schema"], f"{where}.input_schema"
        ),
    )
