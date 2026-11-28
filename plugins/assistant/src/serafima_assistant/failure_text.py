from __future__ import annotations

from typing import cast

from serafima_plugin_api.context import JsonObject


def failure_text(source: JsonObject) -> str:
    code = cast(JsonObject, source["reason"])["code"]
    detail = {
        "repair_exhausted": "Проверка не подтвердила результат после исправлений.",
        "execution_failed": "Не удалось выполнить поручение.",
    }.get(cast(str, code), "Работа завершилась с ошибкой.")
    return (
        "Не удалось завершить фоновую работу. " + detail + " Готового результата нет."
    )


def failure_output(text: str) -> JsonObject:
    return {
        "text": text,
        "appended_messages": [{"role": "assistant", "content": text, "tool_calls": []}],
        "model_calls": 0,
        "tool_calls": 0,
    }
