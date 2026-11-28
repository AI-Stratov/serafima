"""Bounded optional context with persisted observations."""

from __future__ import annotations

import asyncio
from typing import cast

from serafima_plugin_api import CallContext, ConfigError, JsonObject, ServiceError
from serafima_plugin_sdk import AssistantEnrichmentClient

SECONDS = 1.0
NOTICE = "\n\nКонтекст задач сейчас недоступен. Не считай исполнение или результат подтверждёнными."
MESSAGE = "Контекст задач временно недоступен"


async def enrich(
    blocks: list[JsonObject],
    client: AssistantEnrichmentClient | None,
    provider: str | None,
    request: JsonObject,
    context: CallContext | None,
    *,
    skip: bool,
) -> tuple[list[JsonObject], JsonObject, str]:
    observation: JsonObject = {
        "provider_instance_id": provider,
        "status": "not_applicable",
        "error": None,
    }
    if client is None or skip:
        return blocks, observation, ""
    if provider is None:
        raise ConfigError("Не указан владелец контекста задач")
    remaining = min(
        6000,
        cast(int, request["max_chars"])
        - sum(
            len(cast(str, row["source_ref"])) + len(cast(str, row["text"]))
            for row in blocks
        ),
    )
    if remaining <= 0:
        observation["status"] = "omitted_limit"
        return blocks, observation, ""
    deadline = asyncio.get_running_loop().time() + SECONDS
    timeout = asyncio.timeout_at(deadline)
    owner_timeout = False
    output: JsonObject | None = None
    try:
        async with timeout:
            try:
                output = await client.collect(
                    dict(request, max_chars=remaining), context
                )
            except TimeoutError:
                owner_timeout = True
                raise
            if asyncio.get_running_loop().time() >= deadline:
                output = None
    except TimeoutError:
        if owner_timeout or not timeout.expired():
            raise
    except ServiceError as exc:
        if exc.code not in {"area_unavailable", "instance_unavailable", "unavailable"}:
            raise
    if output is None:
        observation.update(
            {
                "status": "unavailable",
                "error": {"code": "unavailable", "message": MESSAGE},
            }
        )
        return blocks, observation, NOTICE
    observation.update({"status": output["status"], "error": output["error"]})
    return (
        [*blocks, *cast(list[JsonObject], output["blocks"])],
        observation,
        NOTICE if output["status"] == "unavailable" else "",
    )
