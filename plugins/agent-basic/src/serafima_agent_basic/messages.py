from __future__ import annotations

import copy
import json
from typing import cast

from serafima_plugin_api.context import JsonObject


def copy_history(messages: list[JsonObject]) -> list[JsonObject]:
    return copy.deepcopy(messages)


def history_call_ids(messages: list[JsonObject]) -> set[str]:
    return {
        cast(str, call["id"])
        for message in messages
        if message["role"] == "assistant"
        for call in cast("list[JsonObject]", message["tool_calls"])
    }


def tool_result_json(result: JsonObject) -> str:
    return json.dumps(result, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
