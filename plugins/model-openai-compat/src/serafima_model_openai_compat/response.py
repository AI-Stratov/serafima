from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import cast

from serafima_plugin_api import ConfigError, ServiceError
from serafima_plugin_api.context import JsonObject

from serafima_plugin_sdk import validate_complete_output

MAX_TOOL_CALL_SLOTS = 64

_FINISH_MAP = {
    "stop": "stop",
    "tool_calls": "tool_calls",
    "length": "length",
    "content_filter": "filtered",
}

_USAGE_COUNTERS = ("prompt_tokens", "completion_tokens", "total_tokens")


def _protocol_error(message: str) -> ServiceError:
    return ServiceError("model_protocol_error", message, {})


def _strict_json(text: str) -> JsonObject:
    def pairs(items: list[tuple[str, object]]) -> dict[str, object]:
        result: dict[str, object] = {}
        for key, value in items:
            if key in result:
                raise ValueError(f"дублирующийся ключ JSON: {key}")
            result[key] = value
        return result

    def constant(name: str) -> object:
        raise ValueError(f"недопустимая константа JSON: {name}")

    try:
        value = json.loads(text, object_pairs_hook=pairs, parse_constant=constant)
    except ValueError as exc:
        raise _protocol_error("событие не является корректным JSON") from exc
    if not isinstance(value, dict):
        raise _protocol_error("событие должно быть JSON-объектом")
    return cast(JsonObject, value)


def _merge_counter(
    current: int | None, value: object, where: str, *, cumulative: bool = False
) -> int | None:
    if value is None:
        return current
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise _protocol_error(f"{where} должен быть неотрицательным целым числом")
    if current is None:
        return value
    if value < current or (value != current and not cumulative):
        raise _protocol_error(f"{where} противоречит ранее полученному значению")
    return value


@dataclass
class _Usage:
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    cached_prompt_tokens: int | None = None
    reasoning_tokens: int | None = None
    seen: bool = False

    def as_object(self) -> JsonObject | None:
        counters = (
            self.prompt_tokens,
            self.completion_tokens,
            self.total_tokens,
            self.cached_prompt_tokens,
            self.reasoning_tokens,
        )
        if not self.seen or all(value is None for value in counters):
            return None
        return {
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.total_tokens,
            "cached_prompt_tokens": self.cached_prompt_tokens,
            "reasoning_tokens": self.reasoning_tokens,
        }

    def read(self, usage: JsonObject) -> None:
        self.seen = True
        for name in _USAGE_COUNTERS:
            setattr(
                self,
                name,
                _merge_counter(
                    getattr(self, name),
                    usage.get(name),
                    f"usage.{name}",
                    cumulative=name in ("completion_tokens", "total_tokens"),
                ),
            )
        prompt_details = usage.get("prompt_tokens_details")
        if prompt_details is not None:
            if not isinstance(prompt_details, dict):
                raise _protocol_error(
                    "usage.prompt_tokens_details должен быть объектом"
                )
            self.cached_prompt_tokens = _merge_counter(
                self.cached_prompt_tokens,
                prompt_details.get("cached_tokens"),
                "usage.prompt_tokens_details.cached_tokens",
            )
        completion_details = usage.get("completion_tokens_details")
        if completion_details is not None:
            if not isinstance(completion_details, dict):
                raise _protocol_error(
                    "usage.completion_tokens_details должен быть объектом"
                )
            self.reasoning_tokens = _merge_counter(
                self.reasoning_tokens,
                completion_details.get("reasoning_tokens"),
                "usage.completion_tokens_details.reasoning_tokens",
                cumulative=True,
            )


@dataclass
class _Slot:
    call_id: str | None = None
    name: str | None = None
    arguments: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class AssemblyResult:
    output: JsonObject
    usage: JsonObject | None
    observed_model: str | None
    system_fingerprint: str | None
    reasoning_seen: bool
    provider_finish_reason: str | None
    discarded_partial_calls: int


class ResponseAssembler:
    def __init__(self) -> None:
        self._done = False
        self._terminal = False
        self._finish: str | None = None
        self._provider_finish: str | None = None
        self._content_parts: list[str] = []
        self.content_seen = False
        self.last_content_delta: str | None = None
        self._reasoning_seen = False
        self._slots: dict[int, _Slot] = {}
        self._model: str | None = None
        self._fingerprint: str | None = None
        self._usage = _Usage()

    def feed(self, data: str) -> None:
        self.last_content_delta = None
        if self._done:
            raise _protocol_error("данные после [DONE]")
        if data == "[DONE]":
            self._done = True
            return
        event = _strict_json(data)
        if "error" in event:
            raise ServiceError(
                "model_provider_error", "провайдер вернул ошибку в потоке", {}
            )
        self._read_metadata(event)
        choices = event.get("choices")
        if choices is None and "choices" not in event:
            self._require_metadata(event)
            return
        if not isinstance(choices, list):
            raise _protocol_error("choices должен быть массивом")
        if not choices:
            self._require_metadata(event)
            return
        if len(choices) > 1:
            raise _protocol_error("choices должен содержать ровно один выбор")
        self._read_choice(cast(JsonObject, choices[0]))

    def finish(self) -> AssemblyResult:
        if not self._done:
            raise ServiceError(
                "model_stream_interrupted", "поток оборван до [DONE]", {}
            )
        if self._finish is None:
            raise ServiceError(
                "model_stream_interrupted", "нет finish_reason до [DONE]", {}
            )
        reason = self._finish
        content = "".join(self._content_parts) if self._content_parts else None
        discarded = len(self._slots)
        if reason == "stop":
            if self._slots:
                raise _protocol_error("stop не допускает накопленных tool_calls")
            if not isinstance(content, str) or not content.strip():
                raise _protocol_error("stop требует непустой content")
            message: JsonObject = {
                "role": "assistant",
                "content": content,
                "tool_calls": [],
            }
        elif reason == "tool_calls":
            message = {
                "role": "assistant",
                "content": content,
                "tool_calls": self._batch(),
            }
        else:
            message = {
                "role": "assistant",
                "content": content,
                "tool_calls": [],
            }
        output: JsonObject = {"message": message, "finish_reason": reason}
        try:
            validate_complete_output(output, "output")
        except ConfigError as exc:
            raise _protocol_error(str(exc)) from exc
        return AssemblyResult(
            output=output,
            usage=self._usage.as_object(),
            observed_model=self._model,
            system_fingerprint=self._fingerprint,
            reasoning_seen=self._reasoning_seen,
            provider_finish_reason=self._provider_finish,
            discarded_partial_calls=(
                discarded if reason not in ("stop", "tool_calls") else 0
            ),
        )

    def _read_metadata(self, event: JsonObject) -> None:
        model = event.get("model")
        if model is not None:
            if not isinstance(model, str) or not model:
                raise _protocol_error("model должен быть непустой строкой")
            if self._model is None:
                self._model = model
            elif self._model != model:
                raise _protocol_error("model противоречит ранее полученному значению")
        fingerprint = event.get("system_fingerprint")
        if fingerprint is not None:
            if not isinstance(fingerprint, str) or not fingerprint:
                raise _protocol_error("system_fingerprint должен быть непустой строкой")
            if self._fingerprint is None:
                self._fingerprint = fingerprint
            elif self._fingerprint != fingerprint:
                raise _protocol_error(
                    "system_fingerprint противоречит ранее полученному значению"
                )
        usage = event.get("usage")
        if usage is not None:
            if not isinstance(usage, dict):
                raise _protocol_error("usage должен быть объектом")
            self._usage.read(cast(JsonObject, usage))

    def _require_metadata(self, event: JsonObject) -> None:
        if self._usage.seen or self._model or self._fingerprint:
            return
        raise _protocol_error(
            "событие без choices должно содержать usage, model или system_fingerprint"
        )

    def _read_choice(self, choice: JsonObject) -> None:
        if not isinstance(choice, dict):
            raise _protocol_error("choice должен быть объектом")
        index = choice.get("index")
        if isinstance(index, bool) or not isinstance(index, int) or index != 0:
            raise _protocol_error("choice.index должен быть целым числом 0")
        if self._terminal:
            raise _protocol_error("choice после завершающего choice")
        if "delta" in choice and choice["delta"] is None:
            raise _protocol_error("delta должен быть объектом")
        delta = choice.get("delta")
        if delta is None:
            delta = cast(JsonObject, {})
        if not isinstance(delta, dict):
            raise _protocol_error("delta должен быть объектом")
        delta = cast(JsonObject, delta)
        role = delta.get("role")
        if role is not None and role != "assistant":
            raise _protocol_error("delta.role должен быть assistant")
        content = delta.get("content")
        if content is not None and not isinstance(content, str):
            raise _protocol_error("delta.content должен быть строкой или null")
        if content is not None:
            self._content_parts.append(content)
            if content:
                self.content_seen = True
                self.last_content_delta = content
        reasoning = delta.get("reasoning_content")
        if reasoning is not None and not isinstance(reasoning, str):
            raise _protocol_error(
                "delta.reasoning_content должен быть строкой или null"
            )
        if reasoning:
            self._reasoning_seen = True
        tool_calls = delta.get("tool_calls")
        if tool_calls is not None:
            if not isinstance(tool_calls, list):
                raise _protocol_error("delta.tool_calls должен быть массивом")
            for item in tool_calls:
                self._read_tool_delta(cast(JsonObject, item))
        finish = choice.get("finish_reason")
        if finish is not None:
            if not isinstance(finish, str) or not finish:
                raise _protocol_error("finish_reason должен быть непустой строкой")
            self._terminal = True
            self._provider_finish = finish
            self._finish = _FINISH_MAP.get(finish, "other")

    def _read_tool_delta(self, item: JsonObject) -> None:
        if not isinstance(item, dict):
            raise _protocol_error("delta.tool_calls[i] должен быть объектом")
        index = item.get("index")
        if isinstance(index, bool) or not isinstance(index, int):
            raise _protocol_error(
                "delta.tool_calls[i].index обязателен и должен быть целым числом"
            )
        if not 0 <= index < MAX_TOOL_CALL_SLOTS:
            raise _protocol_error(
                f"delta.tool_calls[i].index вне диапазона 0..{MAX_TOOL_CALL_SLOTS - 1}"
            )
        slot = self._slots.get(index)
        if slot is None:
            slot = _Slot()
            self._slots[index] = slot
        call_id = item.get("id")
        if call_id is not None:
            if not isinstance(call_id, str):
                raise _protocol_error("delta.tool_calls[i].id должен быть строкой")
            if call_id:
                if slot.call_id is None:
                    slot.call_id = call_id
                elif slot.call_id != call_id:
                    raise _protocol_error(
                        "delta.tool_calls[i].id противоречит ранее полученному значению"
                    )
        if "type" in item and item["type"] != "function":
            raise _protocol_error("delta.tool_calls[i].type должен быть function")
        function = item.get("function")
        if function is None:
            return
        if not isinstance(function, dict):
            raise _protocol_error("delta.tool_calls[i].function должен быть объектом")
        function = cast(JsonObject, function)
        name = function.get("name")
        if name is not None:
            if not isinstance(name, str):
                raise _protocol_error(
                    "delta.tool_calls[i].function.name должен быть строкой"
                )
            if name:
                if slot.name is None:
                    slot.name = name
                elif slot.name != name:
                    raise _protocol_error(
                        "delta.tool_calls[i].function.name противоречит ранее полученному значению"
                    )
        arguments = function.get("arguments")
        if arguments is not None:
            if not isinstance(arguments, str):
                raise _protocol_error(
                    "delta.tool_calls[i].function.arguments должен быть строкой"
                )
            slot.arguments.append(arguments)

    def _batch(self) -> list[JsonObject]:
        if not self._slots:
            raise _protocol_error("tool_calls требует хотя бы один вызов")
        batch: list[JsonObject] = []
        seen_ids: set[str] = set()
        for index in range(len(self._slots)):
            slot = self._slots.get(index)
            if slot is None:
                raise _protocol_error("индексы tool_calls непрерывны от 0")
            if not slot.call_id or not slot.name:
                raise _protocol_error("tool call без id или имени")
            if slot.call_id in seen_ids:
                raise _protocol_error(f"дублирующийся tool_call_id: {slot.call_id}")
            seen_ids.add(slot.call_id)
            batch.append(
                {
                    "id": slot.call_id,
                    "name": slot.name,
                    "arguments": _strict_json("".join(slot.arguments)),
                }
            )
        return batch
