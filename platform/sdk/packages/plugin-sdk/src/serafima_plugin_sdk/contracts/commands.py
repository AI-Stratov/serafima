from __future__ import annotations

from dataclasses import dataclass

from serafima_plugin_api import ConfigError, ResourceRef
from serafima_plugin_api.context import JsonObject

from . import (
    CONTRACT_VERSION,
    QueryDefinition,
    _exact_keys,
    _string,
    parse_query_definition,
    parse_service_ref,
    validate_object_schema,
)

KIND = "command"
REPLAY = "same_request_id"

_PAYLOAD_KEYS = {
    "title",
    "input_schema",
    "handler",
    "request_query",
    "requires_resource_revision",
    "replay",
}


@dataclass(frozen=True)
class CommandContribution:
    local_id: str
    kind: str
    contract_version: str
    payload: JsonObject
    title: str
    input_schema: JsonObject
    handler_contract: str
    request_query: QueryDefinition
    requires_resource_revision: bool
    replay: str
    resources: tuple[ResourceRef, ...] = ()
    service_contracts: tuple[str, ...] = ()

    def validate(self) -> None:
        parse_command(self.local_id, self.payload)


def parse_command(local_id: str, payload: object) -> CommandContribution:
    if not isinstance(payload, dict):
        raise ConfigError("payload вклада command должен быть объектом")
    _exact_keys(payload, _PAYLOAD_KEYS, "command")
    requires = payload["requires_resource_revision"]
    if not isinstance(requires, bool):
        raise ConfigError("requires_resource_revision должен быть булевым")
    replay = payload["replay"]
    if replay != REPLAY:
        raise ConfigError(f"replay должен быть {REPLAY}")
    handler = parse_service_ref(payload["handler"], "handler")
    request_query = parse_query_definition(payload["request_query"], "request_query")
    return CommandContribution(
        local_id=local_id,
        kind=KIND,
        contract_version=CONTRACT_VERSION,
        payload=payload,
        title=_string(payload["title"], "title"),
        input_schema=validate_object_schema(payload["input_schema"], "input_schema"),
        handler_contract=handler,
        request_query=request_query,
        requires_resource_revision=requires,
        replay=replay,
        service_contracts=tuple(dict.fromkeys((handler, request_query.contract))),
    )
