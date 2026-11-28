from __future__ import annotations

from typing import cast

from serafima_plugin_api import JsonObject

__all__ = ["assert_error", "assert_result"]


def assert_result(response: object, request_id: str | None) -> JsonObject:
    body = _envelope(response)
    if "result" not in body:
        raise AssertionError(f"в ответе ошибка вместо результата: {body['error']}")
    _echo(body, request_id)
    return cast("JsonObject", body["result"])


def assert_error(response: object, request_id: str | None, code: str) -> JsonObject:
    body = _envelope(response)
    if "error" not in body:
        raise AssertionError(f"в ответе результат вместо ошибки: {body['result']}")
    _echo(body, request_id)
    error = cast("dict[str, object]", body["error"])
    if error["code"] != code:
        raise AssertionError(
            f"ожидался код {code}, получен {error['code']}: {error['message']}"
        )
    return cast("JsonObject", error)


def _envelope(response: object) -> dict[str, object]:
    if not isinstance(response, dict) or "request_id" not in response:
        raise AssertionError(f"ответ не является envelope: {response!r}")
    keys = set(response)
    if keys == {"request_id", "result"}:
        return response
    if keys == {"request_id", "error"}:
        error = response["error"]
        if not isinstance(error, dict) or set(error) != {"code", "message", "details"}:
            raise AssertionError(f"error не является объектом ошибки: {error!r}")
        return response
    raise AssertionError(f"result и error взаимоисключающие: {response!r}")


def _echo(body: dict[str, object], request_id: str | None) -> None:
    if body["request_id"] != request_id:
        raise AssertionError(
            f"request_id в ответе {body['request_id']!r}, ожидался {request_id!r}"
        )
