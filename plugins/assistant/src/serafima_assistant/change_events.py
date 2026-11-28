"""Independent proof and deterministic presentation of routed change returns."""

from __future__ import annotations

import asyncio
import hashlib
from typing import TYPE_CHECKING, cast

from serafima_plugin_api import CallContext, ConfigError, JsonObject, ServiceError
from serafima_plugin_api.context import canonical_json, json_copy
from serafima_plugin_sdk.clients.change_ingress import (
    ChangeIngressClient,
    ChangeRouteClient,
)
from serafima_plugin_sdk.contracts import change_execution as e
from serafima_plugin_sdk.contracts import change_ingress as i
from serafima_plugin_sdk.contracts import change_outcome as o
from serafima_plugin_sdk.contracts.assistant_ar import (
    EXCERPT_HEAD_CHARS,
    EXCERPT_TAIL_CHARS,
    EXCERPT_WHOLE_MAX_CHARS,
)

if TYPE_CHECKING:
    from .change_store import ChangeConversationStore

SOURCE_MAX_BYTES = 4194304
READ_SECONDS = 3.0


def checked_source(
    event: JsonObject, source: JsonObject, identity: JsonObject
) -> JsonObject:
    if (
        set(source) != {"route", "ingress", "outcome"}
        or len(canonical_json(source).encode()) > SOURCE_MAX_BYTES
    ):
        raise ConfigError("Неверный сохранённый источник инженерного исхода")
    record = cast(JsonObject, source["ingress"])
    wrapper = cast(JsonObject, source["outcome"])
    body = o.correlate_change_outcome_ingress(record, wrapper)
    read = i.validate_change_route_read_output(source["route"])
    route_ref = cast(JsonObject, read["route_ref"])
    route = i.parse_change_owned_json(
        read["route_json"], route_ref["sha256"], i.validate_change_route, "source.route"
    )
    authority = i.validate_change_authority(identity["authority"])
    ingress = cast(JsonObject, record["ingress"])
    execution = cast(JsonObject, ingress["execution_input"])
    source_ref = cast(JsonObject, ingress["source_ref"])
    policy = i.parse_change_owned_json(
        record["source_policy_json"],
        source_ref["policy_sha256"],
        i.validate_change_source_policy,
        "source.policy",
    )
    if (
        wrapper["outcome_ref"] != event["outcome_ref"]
        or route_ref != event["route_ref"]
        or ingress["route_ref"] != route_ref
        or cast(JsonObject, cast(JsonObject, event["outcome_ref"])["work_ref"])[
            "provider_instance_id"
        ]
        != identity["work"]
        or route_ref["provider_instance_id"] != identity["workspace"]
    ):
        raise ConfigError("Исход относится к другому источнику или владельцу")
    if (
        route["authority"] != authority
        or policy["authority"] != authority
        or route["key"] != execution["key"]
        or cast(JsonObject, execution["key"])["issuer_instance_id"]
        != identity["workspace"]
        or route["source_ref"] != source_ref
        or route["execution_input_sha256"] != e.change_sha256(execution)
    ):
        raise ConfigError(
            "Источник не совпадает с закреплённым поручением и подключением"
        )
    if route["assistant_return"] != {
        name: event[name] for name in ("conversation_ref", "reply_to")
    } or event["event_id"] != o.change_event_id(
        cast(JsonObject, event["outcome_ref"]),
        route_ref,
        str(authority["scope_sha256"]),
    ):
        raise ConfigError("Исход адресован другому разговору")
    project = cast(JsonObject | None, route["project_snapshot"])
    if (
        (policy["project_id"] is None) != (project is None)
        or project is not None
        and (
            cast(JsonObject, project["project"])["project_id"] != policy["project_id"]
            or cast(JsonObject, project["project"])["archived"]
        )
    ):
        raise ConfigError("Проект исхода отличается от закреплённого источника")
    return body


def presentation(
    event: JsonObject, source: JsonObject, identity: JsonObject
) -> JsonObject:
    body = checked_source(event, source, identity)
    execution = cast(JsonObject, cast(JsonObject, source["ingress"])["ingress"])[
        "execution_input"
    ]
    goal = cast(JsonObject, cast(JsonObject, execution)["snapshot"])["goal"]
    kind = body["kind"]
    model_payload = None
    notice = None
    if kind == "accepted":
        text = str(cast(JsonObject, body["payload"])["text"])
        whole = len(text) <= EXCERPT_WHOLE_MAX_CHARS
        model_payload = {
            "kind": "change_outcome",
            "outcome_ref": event["outcome_ref"],
            "route_ref": event["route_ref"],
            "goal": goal,
            "excerpt_policy": "change-head-tail.v1",
            "text_sha256": hashlib.sha256(text.encode()).hexdigest(),
            "total_chars": len(text),
            "head": text if whole else text[:EXCERPT_HEAD_CHARS],
            "tail": "" if whole else text[-EXCERPT_TAIL_CHARS:],
            "omitted_chars": 0 if whole else len(text) - EXCERPT_WHOLE_MAX_CHARS,
        }
    else:
        notice = {
            "failed": "Не удалось завершить инженерную задачу. Проверенного результата нет.",
            "cancelled": "Инженерная задача остановлена. Начатые изменения могли сохраниться; проверенного результата нет.",
            "blocked_unknown": "Не удалось подтвердить исход инженерной задачи. Автоматического повтора не было.",
        }[str(kind)]
    return {
        "outcome_ref": event["outcome_ref"],
        "route_ref": event["route_ref"],
        "goal": goal,
        "kind": kind,
        "model_payload": model_payload,
        "message_text": notice,
    }


async def accept(
    store: ChangeConversationStore,
    outcome: ChangeIngressClient,
    ingress: ChangeIngressClient,
    route: ChangeRouteClient,
    payload: JsonObject,
    context: CallContext,
) -> JsonObject:
    try:
        event = o.validate_assistant_change_event(json_copy(payload))
    except (ConfigError, ValueError) as error:
        raise ServiceError("bad_request", str(error), {}) from error
    if (
        cast(JsonObject, event["conversation_ref"])["provider_instance_id"]
        != store.provider_instance_id
    ):
        raise ServiceError(
            "change_target_mismatch", "Исход адресован другому ассистенту", {}
        )
    if (
        cast(JsonObject, cast(JsonObject, event["outcome_ref"])["work_ref"])[
            "provider_instance_id"
        ]
        != store.change_identity["work"]
        or cast(JsonObject, event["route_ref"])["provider_instance_id"]
        != store.change_identity["workspace"]
    ):
        raise ServiceError(
            "change_target_mismatch",
            "Исход относится к другому Work или рабочему месту",
            {},
        )
    previous = store.get_change_event(str(event["event_id"]))
    if previous is not None:
        if previous["request_sha256"] != e.change_sha256(event):
            raise ServiceError(
                "change_event_conflict", "Событие уже принято с другими байтами", {}
            )
        return cast(JsonObject, previous["receipt"])
    if not store.conversation_exists(
        str(cast(JsonObject, event["conversation_ref"])["conversation_id"])
    ):
        raise ServiceError(
            "conversation_not_found", "Разговор для исхода не найден", {}
        )
    timeout = asyncio.timeout(READ_SECONDS)
    try:
        async with timeout:
            captured = {
                "outcome": await outcome.outcome_read(
                    {"outcome_ref": event["outcome_ref"]}, context
                ),
                "ingress": await ingress.read(
                    {"work_ref": cast(JsonObject, event["outcome_ref"])["work_ref"]},
                    context,
                ),
                "route": await route.read({"route_ref": event["route_ref"]}, context),
            }
    except TimeoutError as error:
        if not timeout.expired():
            raise
        raise ServiceError(
            "unavailable", "Не удалось подтвердить исход за отведённое время", {}
        ) from error
    try:
        checked_source(event, captured, store.change_identity)
    except (ConfigError, ValueError) as error:
        raise ServiceError(
            "change_target_mismatch",
            "Исход не соответствует закреплённому поручению и получателю",
            {},
        ) from error
    return store.accept_change(event, captured)
