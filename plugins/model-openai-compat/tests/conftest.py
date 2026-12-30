from __future__ import annotations

import json
from pathlib import Path
from typing import cast

from serafima_plugin_api.context import JsonObject

from serafima_model_openai_compat.response import AssemblyResult, ResponseAssembler
from serafima_model_openai_compat.sse import SseEvent, SseFramer

DATA_DIR = Path(__file__).resolve().parent / "data"

SYSTEM = "Ты Сима."
USER = "Прочитай строки 5-40 из рабочей заметки."
ALIAS = "glm-5.3"
TOOL_NAME = "read_work_excerpt"

TOOL_SPEC: JsonObject = {
    "name": TOOL_NAME,
    "description": "Читает фрагмент рабочей заметки",
    "input_schema": {
        "type": "object",
        "required": ["start_line", "end_line"],
        "additionalProperties": False,
        "properties": {
            "start_line": {"type": "integer", "minimum": 1},
            "end_line": {"type": "integer", "minimum": 1},
        },
    },
}


def data_path(name: str) -> Path:
    return DATA_DIR / name


def data_bytes(name: str) -> bytes:
    return DATA_DIR.joinpath(name).read_bytes()


def text_input(tools: list[JsonObject] | None = None) -> JsonObject:
    return cast(
        JsonObject,
        {
            "messages": [
                {"role": "system", "content": SYSTEM},
                {"role": "user", "content": USER},
            ],
            "tools": [TOOL_SPEC] if tools is None else tools,
            "max_output_tokens": 512,
        },
    )


def tool_history_input() -> JsonObject:
    return cast(
        JsonObject, json.loads(data_path("request_tool_step.json").read_text("utf-8"))
    )


def chunk(choices: list[JsonObject], **extra: object) -> str:
    event: dict[str, object] = {"id": "chatcmpl-t", "model": ALIAS, "choices": choices}
    event.update(extra)
    return json.dumps(event, ensure_ascii=False)


def feed_chunks(payload: bytes, size: int = 64) -> list[SseEvent]:
    framer = SseFramer()
    events: list[SseEvent] = []
    for start in range(0, len(payload), size):
        events.extend(framer.feed(payload[start : start + size]))
    events.extend(framer.finish())
    return events


def feed_cuts(payload: bytes, cuts: list[int]) -> list[SseEvent]:
    points = sorted({0, len(payload), *(cut for cut in cuts if 0 < cut < len(payload))})
    framer = SseFramer()
    events: list[SseEvent] = []
    for left, right in zip(points, points[1:]):
        events.extend(framer.feed(payload[left:right]))
    events.extend(framer.finish())
    return events


def canonical(value: JsonObject) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")


def done_wire(eol: bytes = b"\n", text: str = "Ответ", tail: bytes = b"") -> bytes:
    content = canonical(
        {
            "choices": [
                {
                    "delta": {"role": "assistant", "content": text},
                    "finish_reason": None,
                    "index": 0,
                }
            ]
        }
    )
    stop = canonical({"choices": [{"delta": {}, "finish_reason": "stop", "index": 0}]})
    return (
        b": heartbeat"
        + eol
        + b"id: fixture"
        + eol
        + eol
        + b"data: "
        + content
        + eol
        + eol
        + b"data: "
        + stop
        + eol
        + eol
        + b"data: [DONE]"
        + eol
        + eol
        + tail
    )


TEXT_STOP_OUTPUT: JsonObject = {
    "message": {"role": "assistant", "content": "Ответ", "tool_calls": []},
    "finish_reason": "stop",
}
CR_DONE_PREFIX_BYTES = 212
CR_DONE_PREFIX_HASH = "3f5e9677c6e45c043c21a0854761145a46423a64ecda8e936c26cc61724bf00c"


def assemble_sse(payload: bytes, size: int = 64) -> AssemblyResult:
    assembler = ResponseAssembler()
    for event in feed_chunks(payload, size):
        assembler.feed(event.data)
    return assembler.finish()


def assemble_events(events: list[str]) -> AssemblyResult:
    assembler = ResponseAssembler()
    for data in events:
        assembler.feed(data)
    return assembler.finish()
