from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from serafima_plugin_api import ConfigError, ServiceError
from serafima_plugin_api.context import JsonObject, json_copy

if TYPE_CHECKING:
    from serafima_plugin_api.context import CallContext

    from . import Caller


async def call(
    caller: Caller,
    payload: JsonObject,
    context: CallContext | None,
    validate_input: Callable[[object, str], JsonObject],
    validate_output: Callable[[object, str], JsonObject],
    protocol_error: str,
) -> JsonObject:
    try:
        validate_input(payload, "input")
        outbound = json_copy(payload)
    except (ConfigError, ValueError) as exc:
        raise ServiceError("bad_request", str(exc), {}) from exc
    result = await caller(outbound, context)
    try:
        validate_output(result, "output")
    except ConfigError as exc:
        raise ServiceError(protocol_error, str(exc), {}) from exc
    return result


def correlate(condition: bool, protocol_error: str, message: str) -> None:
    if not condition:
        raise ServiceError(protocol_error, message, {})
