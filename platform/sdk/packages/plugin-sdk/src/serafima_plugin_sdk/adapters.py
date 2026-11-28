from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import cast

from serafima_plugin_api import (
    CallContext,
    CompositionSnapshot,
    ConfigError,
    PackageIdentity,
    ResourceRef,
    ServiceCaller,
    ServiceError,
    read_package_resource,
)
from serafima_plugin_api.context import JsonObject, JsonValue, json_copy

from .catalog import Catalog, compile_catalog
from .contracts import QueryDefinition, parse_query_definition

__all__ = ["CatalogAdapter", "ResourceReader"]

ResourceReader = Callable[[ResourceRef, PackageIdentity], bytes]

_QUERY_KEYS = {
    "request_id",
    "host_epoch",
    "catalog_revision",
    "instance_id",
    "query_id",
    "input",
}
_COMMAND_KEYS = {
    "request_id",
    "host_epoch",
    "catalog_revision",
    "instance_id",
    "command_id",
    "input",
    "expected_resource_revision",
}


def _bad(message: str) -> ServiceError:
    return ServiceError("bad_request", message, {})


def _request_id(envelope: object) -> str | None:
    if isinstance(envelope, dict):
        value = envelope.get("request_id")
        if isinstance(value, str) and 0 < len(value) <= 128:
            return value
    return None


def _check_form(envelope: object, keys: set[str], *, command: bool) -> None:
    if not isinstance(envelope, dict):
        raise _bad("envelope должен быть объектом")
    unknown = set(envelope) - keys
    if unknown:
        raise _bad(f"неизвестные поля envelope: {', '.join(sorted(map(str, unknown)))}")
    missing = keys - set(envelope)
    if missing:
        raise _bad(f"отсутствуют поля envelope: {', '.join(sorted(missing))}")
    if _request_id(envelope) is None:
        raise _bad("request_id должен быть строкой длиной 1..128")
    names = ["host_epoch", "catalog_revision", "instance_id"]
    names.append("command_id" if command else "query_id")
    if command:
        names.append("expected_resource_revision")
    for name in names:
        value = envelope[name]
        if not isinstance(value, str) or not value:
            raise _bad(f"{name} должен быть непустой строкой")
    if not isinstance(envelope["input"], dict):
        raise _bad("input должен быть объектом")


def _check_input(schema: object, value: object, where: str) -> None:
    if not isinstance(schema, dict):
        raise _bad(f"{where}: схема не является объектом")
    if not schema:
        try:
            json_copy({"value": cast(JsonValue, value)})
        except ValueError as exc:
            raise _bad(f"{where} должен быть JSON") from exc
        return
    kind = schema.get("type")
    if kind == "object":
        if not isinstance(value, dict):
            raise _bad(f"{where} должен быть объектом")
        properties = cast("dict[str, object]", schema.get("properties") or {})
        for name in cast("list[str]", schema.get("required") or []):
            if name not in value:
                raise _bad(f"{where}.{name} отсутствует")
        if schema.get("additionalProperties") is False:
            unknown = set(value) - set(properties)
            if unknown:
                raise _bad(
                    f"{where}: неизвестные поля: {', '.join(sorted(map(str, unknown)))}"
                )
        for name, item in value.items():
            if name in properties:
                _check_input(properties[name], item, f"{where}.{name}")
    elif kind == "string":
        if not isinstance(value, str):
            raise _bad(f"{where} должен быть строкой")
        if "enum" in schema and value not in cast("list[object]", schema["enum"]):
            raise _bad(f"{where} вне enum")
        if "minLength" in schema and len(value) < cast("int", schema["minLength"]):
            raise _bad(f"{where} нарушает minLength")
        if "maxLength" in schema and len(value) > cast("int", schema["maxLength"]):
            raise _bad(f"{where} нарушает maxLength")
    elif kind == "integer":
        if isinstance(value, bool) or not isinstance(value, int):
            raise _bad(f"{where} должен быть целым числом")
        if "minimum" in schema and value < cast("int", schema["minimum"]):
            raise _bad(f"{where} нарушает minimum")
        if "maximum" in schema and value > cast("int", schema["maximum"]):
            raise _bad(f"{where} нарушает maximum")
    elif kind == "number":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise _bad(f"{where} должен быть числом")
    elif kind == "boolean":
        if not isinstance(value, bool):
            raise _bad(f"{where} должен быть булевым")
    elif kind == "array":
        if not isinstance(value, list):
            raise _bad(f"{where} должен быть массивом")
    elif kind == "null":
        if value is not None:
            raise _bad(f"{where} должен быть null")
    else:
        raise _bad(f"{where}: тип схемы не поддерживается: {kind!r}")


def _compile_extra_queries(
    catalog: Catalog, extra: Mapping[str, Sequence[Mapping[str, object]]] | None
) -> dict[str, dict[str, QueryDefinition]]:
    if not extra:
        return {}
    compiled: dict[str, dict[str, QueryDefinition]] = {}
    for instance_id, definitions in extra.items():
        instance = catalog.instances.get(instance_id)
        if instance is None:
            raise ConfigError(f"экземпляр не найден: {instance_id}")
        queries: dict[str, QueryDefinition] = {}
        for index, definition in enumerate(definitions):
            parsed = parse_query_definition(
                definition, f"extra_queries[{instance_id}][{index}]"
            )
            if parsed.id in instance.queries or parsed.id in queries:
                raise ConfigError(f"query id повторяется: {parsed.id}")
            if parsed.contract not in instance.services:
                raise ConfigError(
                    f"snapshot не публикует ServiceRef для {parsed.contract}"
                )
            queries[parsed.id] = parsed
        compiled[instance_id] = queries
    return compiled


class CatalogAdapter:

    def __init__(
        self,
        snapshot: CompositionSnapshot,
        caller: ServiceCaller,
        resource_reader: ResourceReader = read_package_resource,
        extra_queries: Mapping[str, Sequence[Mapping[str, object]]] | None = None,
    ) -> None:
        self._snapshot = snapshot
        self._catalog: Catalog = compile_catalog(snapshot)
        self._caller = caller
        self._reader = resource_reader
        self._extra_queries = _compile_extra_queries(self._catalog, extra_queries)

    async def query(
        self, envelope: object, context: CallContext | None = None
    ) -> JsonObject:
        return await self._dispatch(
            envelope, _QUERY_KEYS, command=False, context=context
        )

    async def command(
        self, envelope: object, context: CallContext | None = None
    ) -> JsonObject:
        return await self._dispatch(
            envelope, _COMMAND_KEYS, command=True, context=context
        )

    async def docs_catalog(self) -> JsonObject:
        documents: list[JsonObject] = []
        for doc in sorted(self._catalog.docs.values(), key=lambda item: item.doc_id):
            documents.append(
                {
                    "doc_id": doc.doc_id,
                    "doc_revision": doc.doc_revision,
                    "locale": doc.locale,
                    "title": doc.title,
                    "summary": doc.summary,
                    "sections": [
                        {"section_id": section.section_id, "title": section.title}
                        for section in doc.sections
                    ],
                    "instance_ids": list(doc.instance_ids),
                    "targets_by_instance": {
                        key: [dict(target) for target in targets]
                        for key, targets in doc.targets_by_instance.items()
                    },
                }
            )
        return {"documents": cast("list[JsonValue]", documents)}

    async def docs_read(self, doc_id: str, section_id: str) -> JsonObject:
        doc = self._catalog.docs.get(doc_id)
        if doc is None:
            raise ServiceError(
                "unsupported", f"справка не найдена в каталоге: {doc_id}", {}
            )
        ref = doc.resources_by_instance[doc.instance_ids[0]].get(section_id)
        if ref is None:
            raise ServiceError(
                "unsupported",
                f"секция не найдена в справке {doc_id}: {section_id}",
                {},
            )
        artifact = self._catalog.instances[doc.instance_ids[0]].artifact
        try:
            text = self._reader(ref, artifact).decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ConfigError(f"справка не является UTF-8: {ref.path}") from exc
        return {
            "doc_id": doc.doc_id,
            "section_id": section_id,
            "doc_revision": doc.doc_revision,
            "text": text,
            "resource_sha256": ref.sha256,
            "instance_ids": list(doc.instance_ids),
            "host_epoch": self._snapshot.host_epoch,
            "catalog_revision": self._snapshot.revision,
        }

    async def _dispatch(
        self,
        envelope: object,
        keys: set[str],
        *,
        command: bool,
        context: CallContext | None,
    ) -> JsonObject:
        request_id = _request_id(envelope)
        try:
            result = await self._invoke(
                envelope, keys, command=command, context=context
            )
        except ServiceError as exc:
            return {
                "request_id": request_id,
                "error": {
                    "code": exc.code,
                    "message": exc.message,
                    "details": exc.details,
                },
            }
        except Exception as exc:
            return {
                "request_id": request_id,
                "error": {"code": "failed", "message": str(exc), "details": {}},
            }
        return {"request_id": request_id, "result": result}

    async def _invoke(
        self,
        envelope: object,
        keys: set[str],
        *,
        command: bool,
        context: CallContext | None,
    ) -> JsonObject:
        _check_form(envelope, keys, command=command)
        data = cast("dict[str, object]", envelope)
        if data["host_epoch"] != self._snapshot.host_epoch:
            raise ServiceError(
                "stale_host_epoch", "envelope относится к прежнему host_epoch", {}
            )
        if data["catalog_revision"] != self._snapshot.revision:
            raise ServiceError(
                "stale_catalog_revision",
                "envelope относится к прежней ревизии каталога",
                {},
            )
        instance = self._catalog.instances.get(cast("str", data["instance_id"]))
        if instance is None:
            raise ServiceError(
                "unavailable", f"экземпляр не найден: {data['instance_id']}", {}
            )
        if command:
            item = instance.commands.get(cast("str", data["command_id"]))
            if item is None:
                raise ServiceError(
                    "unsupported",
                    f"command_id не входит в каталог экземпляра: {data['command_id']}",
                    {},
                )
            schema = item.input_schema
            contract = item.handler_contract
            with_revision = item.requires_resource_revision
        else:
            query_id = cast("str", data["query_id"])
            definition = instance.queries.get(query_id)
            if definition is None:
                definition = self._extra_queries.get(instance.instance_id, {}).get(
                    query_id
                )
            if definition is None:
                raise ServiceError(
                    "unsupported",
                    f"query_id не входит в каталог экземпляра: {query_id}",
                    {},
                )
            schema = definition.input_schema
            contract = definition.contract
            with_revision = False
        _check_input(schema, data["input"], "input")
        ref = instance.services.get(contract)
        if ref is None:
            raise ConfigError(f"snapshot не публикует ServiceRef для {contract}")
        payload = json_copy(cast("JsonObject", data["input"]))
        if command:
            payload["request_id"] = cast("str", data["request_id"])
            if with_revision:
                payload["expected_resource_revision"] = cast(
                    "str", data["expected_resource_revision"]
                )
        return await self._caller(ref, payload, context)
