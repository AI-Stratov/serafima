from __future__ import annotations

from typing import cast

from serafima_plugin_api import CallContext, ServiceError
from serafima_plugin_api.context import JsonObject

from .storage import Storage

CASES = ("preserve", "upper", "lower")
_REQUEST_ID_LIMIT = 128


def bad_request(message: str) -> ServiceError:
    return ServiceError("bad_request", message, {})


def exact_object(payload: object, keys: set[str], where: str) -> JsonObject:
    if not isinstance(payload, dict):
        raise bad_request(f"{where} должен быть объектом")
    unknown = set(payload) - keys
    if unknown:
        raise bad_request(
            f"{where}: неизвестные поля: {', '.join(sorted(map(str, unknown)))}"
        )
    missing = keys - set(payload)
    if missing:
        raise bad_request(f"{where}: отсутствуют поля: {', '.join(sorted(missing))}")
    return cast("JsonObject", payload)


def valid_request_id(value: object) -> str:
    if not isinstance(value, str) or not 0 < len(value) <= _REQUEST_ID_LIMIT:
        raise bad_request("request_id должен быть строкой длиной 1..128")
    return value


def valid_case(value: object) -> str:
    if not isinstance(value, str) or value not in CASES:
        raise bad_request("case должен быть одним из preserve, upper, lower")
    return value


def valid_revision(value: object) -> str:
    if (
        not isinstance(value, str)
        or len(value) < 2
        or value[0] != "s"
        or not value[1:].isascii()
        or not value[1:].isdigit()
        or value[1] == "0"
    ):
        raise bad_request("revision должен быть строкой вида s<целое>")
    return value


def apply_case(text: str, case: str) -> str:
    if case == "upper":
        return text.upper()
    if case == "lower":
        return text.lower()
    return text


class FormatterServices:

    def __init__(self, storage: Storage) -> None:
        self._storage = storage

    async def format(self, payload: JsonObject, context: CallContext) -> JsonObject:
        body = exact_object(payload, {"text"}, "input")
        text = body.get("text")
        if not isinstance(text, str):
            raise bad_request("input.text должен быть строкой")
        case, revision = self._storage.read_settings()
        return {
            "text": apply_case(text.strip(), case),
            "case": case,
            "settings_revision": revision,
        }

    async def settings_read(
        self, payload: JsonObject, context: CallContext
    ) -> JsonObject:
        exact_object(payload, set(), "input")
        case, revision = self._storage.read_settings()
        return {"case": case, "resource_revision": revision}

    async def requests_read(
        self, payload: JsonObject, context: CallContext
    ) -> JsonObject:
        body = exact_object(payload, {"request_id"}, "input")
        receipt = self._storage.receipt(valid_request_id(body.get("request_id")))
        if receipt is None:
            return {"status": "not_recorded"}
        return {"status": "done", "receipt": receipt}
