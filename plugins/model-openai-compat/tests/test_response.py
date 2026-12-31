from __future__ import annotations

import json

import pytest
from serafima_plugin_api import ServiceError
from serafima_plugin_sdk import validate_complete_output

from serafima_model_openai_compat.response import ResponseAssembler

from conftest import ALIAS, assemble_events, assemble_sse, chunk, data_path


def test_text_stop_fixture() -> None:
    result = assemble_sse(data_path("text_stop.sse").read_bytes())
    assert result.output["finish_reason"] == "stop"
    assert result.output["message"]["content"] == "Привет, шеф"
    assert result.output["message"]["tool_calls"] == []
    assert result.usage == {
        "prompt_tokens": 12,
        "completion_tokens": 2,
        "total_tokens": 14,
        "cached_prompt_tokens": None,
        "reasoning_tokens": None,
    }
    assert result.observed_model == ALIAS
    assert result.system_fingerprint == "fp_1"
    validate_complete_output(result.output, "output")


def test_tool_calls_fixture_indexed_arguments() -> None:
    result = assemble_sse(data_path("tool_calls.sse").read_bytes())
    assert result.output["finish_reason"] == "tool_calls"
    batch = result.output["message"]["tool_calls"]
    assert batch == [
        {
            "id": "call_a",
            "name": "read_work_excerpt",
            "arguments": {"start_line": 5, "end_line": 40},
        },
        {
            "id": "call_b",
            "name": "read_work_excerpt",
            "arguments": {"start_line": 5, "end_line": 9},
        },
    ]
    assert result.discarded_partial_calls == 0
    validate_complete_output(result.output, "output")


def test_length_discards_partial_arguments() -> None:
    result = assemble_sse(data_path("length_arguments.sse").read_bytes())
    assert result.output["finish_reason"] == "length"
    assert result.output["message"]["content"] == "Читаю"
    assert result.output["message"]["tool_calls"] == []
    assert result.discarded_partial_calls == 1
    assert result.provider_finish_reason == "length"


def test_usage_trailer_details_and_unknown_extension() -> None:
    trailer = json.loads(data_path("usage_trailer.json").read_text("utf-8"))
    terminal = chunk(
        [{"index": 0, "delta": {"content": "ответ"}, "finish_reason": "stop"}]
    )
    result = assemble_events(
        [terminal, json.dumps(trailer, ensure_ascii=False), "[DONE]"]
    )
    assert result.usage == {
        "prompt_tokens": 12,
        "completion_tokens": 2,
        "total_tokens": 14,
        "cached_prompt_tokens": 4,
        "reasoning_tokens": 0,
    }


def test_finish_mapping_each_variant() -> None:
    def terminal(reason: str) -> str:
        return chunk(
            [{"index": 0, "delta": {"content": "текст"}, "finish_reason": reason}]
        )

    assert (
        assemble_events([terminal("stop"), "[DONE]"]).output["finish_reason"] == "stop"
    )
    assert (
        assemble_events([terminal("length"), "[DONE]"]).output["finish_reason"]
        == "length"
    )
    assert (
        assemble_events([terminal("content_filter"), "[DONE]"]).output["finish_reason"]
        == "filtered"
    )
    assert (
        assemble_events([terminal("safety"), "[DONE]"]).output["finish_reason"]
        == "other"
    )
    assert (
        assemble_events([terminal("safety"), "[DONE]"]).provider_finish_reason
        == "safety"
    )


def test_no_finish_reason_before_done_interrupted() -> None:
    with pytest.raises(ServiceError) as exc_info:
        assemble_events([chunk([{"index": 0, "delta": {"content": "а"}}]), "[DONE]"])
    assert exc_info.value.code == "model_stream_interrupted"


def test_stream_without_done_interrupted() -> None:
    assembler = ResponseAssembler()
    assembler.feed(
        chunk([{"index": 0, "delta": {"content": "а"}, "finish_reason": "stop"}])
    )
    with pytest.raises(ServiceError) as exc_info:
        assembler.finish()
    assert exc_info.value.code == "model_stream_interrupted"


def test_second_choice_rejected() -> None:
    with pytest.raises(ServiceError) as exc_info:
        assemble_events(
            [chunk([{"index": 0, "delta": {}}, {"index": 0, "delta": {}}]), "[DONE]"]
        )
    assert exc_info.value.code == "model_protocol_error"


def test_choice_after_terminal_rejected() -> None:
    terminal = chunk(
        [{"index": 0, "delta": {"content": "текст"}, "finish_reason": "stop"}]
    )
    repeat = chunk([{"index": 0, "delta": {}, "finish_reason": "stop"}])
    with pytest.raises(ServiceError) as exc_info:
        assemble_events([terminal, repeat, "[DONE]"])
    assert exc_info.value.code == "model_protocol_error"


def test_metadata_only_event_without_metadata_rejected() -> None:
    with pytest.raises(ServiceError) as exc_info:
        assemble_events(["{}", "[DONE]"])
    assert exc_info.value.code == "model_protocol_error"


def test_metadata_mismatch_rejected() -> None:
    first = json.dumps({"model": "glm-5.3", "choices": []})
    second = json.dumps({"model": "glm-other", "choices": []})
    with pytest.raises(ServiceError) as exc_info:
        assemble_events([first, second, "[DONE]"])
    assert exc_info.value.code == "model_protocol_error"


def test_usage_accumulation_conflict_rejected() -> None:
    first = json.dumps({"choices": [], "usage": {"prompt_tokens": 5}})
    second = json.dumps({"choices": [], "usage": {"prompt_tokens": 7}})
    with pytest.raises(ServiceError) as exc_info:
        assemble_events([first, second, "[DONE]"])
    assert exc_info.value.code == "model_protocol_error"


def test_continuous_usage_keeps_latest_cumulative_snapshot() -> None:
    events = [
        chunk(
            [],
            usage={
                "prompt_tokens": 32,
                "completion_tokens": count,
                "total_tokens": 32 + count,
                "completion_tokens_details": {"reasoning_tokens": count // 2},
            },
        )
        for count in (1, 4, 4, 12)
    ]
    events.extend(
        [
            chunk(
                [{"index": 0, "delta": {"content": "готово"}, "finish_reason": "stop"}]
            ),
            "[DONE]",
        ]
    )
    result = assemble_events(events)
    assert result.output["message"]["content"] == "готово"
    assert result.usage == {
        "prompt_tokens": 32,
        "completion_tokens": 12,
        "total_tokens": 44,
        "cached_prompt_tokens": None,
        "reasoning_tokens": 6,
    }


@pytest.mark.parametrize(
    "field", ["completion_tokens", "total_tokens", "reasoning_tokens"]
)
def test_cumulative_usage_decrease_rejected(field: str) -> None:
    def usage(count: int) -> dict:
        if field == "reasoning_tokens":
            return {"completion_tokens_details": {field: count}}
        return {field: count}

    with pytest.raises(ServiceError) as exc_info:
        assemble_events(
            [chunk([], usage=usage(5)), chunk([], usage=usage(4)), "[DONE]"]
        )
    assert exc_info.value.code == "model_protocol_error"


def test_usage_absent_or_null_keeps_values() -> None:
    terminal = chunk(
        [{"index": 0, "delta": {"content": "ответ"}, "finish_reason": "stop"}]
    )
    first = json.dumps({"choices": [], "usage": {"prompt_tokens": 5}})
    second = json.dumps({"choices": [], "usage": None})
    result = assemble_events([terminal, first, second, "[DONE]"])
    assert result.usage is not None and result.usage["prompt_tokens"] == 5
    assert result.usage["completion_tokens"] is None


def test_usage_never_seen_is_null() -> None:
    terminal = chunk(
        [{"index": 0, "delta": {"content": "ответ"}, "finish_reason": "stop"}]
    )
    result = assemble_events([terminal, chunk([], model=ALIAS), "[DONE]"])
    assert result.usage is None


def test_usage_all_null_is_null() -> None:
    terminal = chunk(
        [{"index": 0, "delta": {"content": "ответ"}, "finish_reason": "stop"}]
    )
    empty = json.dumps(
        {"choices": [], "usage": {"prompt_tokens": None, "completion_tokens": None}}
    )
    result = assemble_events([terminal, empty, "[DONE]"])
    assert result.usage is None


def test_bool_counter_rejected() -> None:
    with pytest.raises(ServiceError) as exc_info:
        assemble_events(
            [json.dumps({"choices": [], "usage": {"prompt_tokens": True}}), "[DONE]"]
        )
    assert exc_info.value.code == "model_protocol_error"


def test_embedded_error_event() -> None:
    raw = data_path("error_event.sse").read_bytes()
    with pytest.raises(ServiceError) as exc_info:
        assemble_sse(raw)
    assert exc_info.value.code == "model_provider_error"
    assert "internal gateway failure" not in exc_info.value.message


def test_duplicate_keys_rejected() -> None:
    with pytest.raises(ServiceError) as exc_info:
        assemble_events(['{"model":"a","model":"b","choices":[]}', "[DONE]"])
    assert exc_info.value.code == "model_protocol_error"


def test_nan_rejected() -> None:
    with pytest.raises(ServiceError) as exc_info:
        assemble_events(['{"x":NaN,"choices":[]}', "[DONE]"])
    assert exc_info.value.code == "model_protocol_error"


def test_non_object_event_rejected() -> None:
    with pytest.raises(ServiceError) as exc_info:
        assemble_events(["[]", "[DONE]"])
    assert exc_info.value.code == "model_protocol_error"


def test_data_after_done_rejected() -> None:
    assembler = ResponseAssembler()
    assembler.feed("[DONE]")
    with pytest.raises(ServiceError) as exc_info:
        assembler.feed(chunk([{"index": 0, "delta": {}}]))
    assert exc_info.value.code == "model_protocol_error"


def test_tool_delta_without_index_rejected() -> None:
    event = chunk(
        [
            {
                "index": 0,
                "delta": {"tool_calls": [{"id": "call_a"}]},
                "finish_reason": None,
            }
        ]
    )
    with pytest.raises(ServiceError) as exc_info:
        assemble_events([event, "[DONE]"])
    assert exc_info.value.code == "model_protocol_error"


def test_tool_index_out_of_range_rejected() -> None:
    event = chunk([{"index": 0, "delta": {"tool_calls": [{"index": 64}]}}])
    with pytest.raises(ServiceError) as exc_info:
        assemble_events([event, "[DONE]"])
    assert exc_info.value.code == "model_protocol_error"


def test_tool_index_gap_rejected_at_finish() -> None:
    first = chunk([{"index": 0, "delta": {"tool_calls": [{"index": 0, "id": "a"}]}}])
    second = chunk([{"index": 0, "delta": {"tool_calls": [{"index": 2, "id": "b"}]}}])
    terminal = chunk([{"index": 0, "delta": {}, "finish_reason": "tool_calls"}])
    with pytest.raises(ServiceError) as exc_info:
        assemble_events([first, second, terminal, "[DONE]"])
    assert exc_info.value.code == "model_protocol_error"


def test_tool_id_conflict_rejected() -> None:
    first = chunk(
        [{"index": 0, "delta": {"tool_calls": [{"index": 0, "id": "call_a"}]}}]
    )
    second = chunk(
        [{"index": 0, "delta": {"tool_calls": [{"index": 0, "id": "call_b"}]}}]
    )
    terminal = chunk([{"index": 0, "delta": {}, "finish_reason": "tool_calls"}])
    with pytest.raises(ServiceError) as exc_info:
        assemble_events([first, second, terminal, "[DONE]"])
    assert exc_info.value.code == "model_protocol_error"


def test_tool_type_not_function_rejected() -> None:
    event = chunk(
        [
            {
                "index": 0,
                "delta": {"tool_calls": [{"index": 0, "id": "a", "type": "tool"}]},
            }
        ]
    )
    with pytest.raises(ServiceError) as exc_info:
        assemble_events([event, "[DONE]"])
    assert exc_info.value.code == "model_protocol_error"


def test_tool_arguments_non_string_rejected() -> None:
    event = chunk(
        [
            {
                "index": 0,
                "delta": {"tool_calls": [{"index": 0, "function": {"arguments": 42}}]},
            }
        ]
    )
    with pytest.raises(ServiceError) as exc_info:
        assemble_events([event, "[DONE]"])
    assert exc_info.value.code == "model_protocol_error"


def test_broken_arguments_json_returns_recoverable_error() -> None:
    first = chunk(
        [
            {
                "index": 0,
                "delta": {
                    "tool_calls": [
                        {
                            "index": 0,
                            "id": "a",
                            "function": {"name": "t", "arguments": "{oops"},
                        }
                    ]
                },
            }
        ]
    )
    terminal = chunk([{"index": 0, "delta": {}, "finish_reason": "tool_calls"}])
    result = assemble_events([first, terminal, "[DONE]"])
    call = result.output["message"]["tool_calls"][0]
    assert call["arguments"] == {}
    assert "не является корректным JSON" in call["arguments_error"]
    assert call["raw_arguments"] == "{oops"


def test_scalar_arguments_returns_recoverable_error() -> None:
    first = chunk(
        [
            {
                "index": 0,
                "delta": {
                    "tool_calls": [
                        {
                            "index": 0,
                            "id": "a",
                            "function": {"name": "t", "arguments": '"x"'},
                        }
                    ]
                },
            }
        ]
    )
    terminal = chunk([{"index": 0, "delta": {}, "finish_reason": "tool_calls"}])
    result = assemble_events([first, terminal, "[DONE]"])
    call = result.output["message"]["tool_calls"][0]
    assert call["arguments"] == {}
    assert "JSON-объектом" in call["arguments_error"]


def test_zero_arg_tool_calls_and_padded_done() -> None:
    from serafima_model_openai_compat.response import assemble_json_completion

    for raw_args in ("", "   ", None):
        fn: dict = {"name": "ping"}
        if raw_args is not None:
            fn["arguments"] = raw_args
        first = chunk(
            [
                {
                    "index": 0,
                    "delta": {"tool_calls": [{"index": 0, "id": "a", "function": fn}]},
                }
            ]
        )
        terminal = chunk([{"index": 0, "delta": {}, "finish_reason": "tool_calls"}])
        result = assemble_events([first, terminal, " [DONE] "])
        call = result.output["message"]["tool_calls"][0]
        assert call == {"id": "a", "name": "ping", "arguments": {}}

    raw_json = json.dumps(
        {
            "model": ALIAS,
            "choices": [
                {
                    "index": 0,
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {
                                "id": "j1",
                                "type": "function",
                                "function": {"name": "ping", "arguments": ""},
                            }
                        ],
                    },
                    "finish_reason": "tool_calls",
                }
            ],
        }
    ).encode("utf-8")
    jres = assemble_json_completion(raw_json)
    assert jres.output["message"]["tool_calls"] == [
        {"id": "j1", "name": "ping", "arguments": {}}
    ]


def test_stop_with_accumulated_calls_rejected() -> None:
    first = chunk([{"index": 0, "delta": {"tool_calls": [{"index": 0, "id": "a"}]}}])
    terminal = chunk([{"index": 0, "delta": {}, "finish_reason": "stop"}])
    with pytest.raises(ServiceError) as exc_info:
        assemble_events([first, terminal, "[DONE]"])
    assert exc_info.value.code == "model_protocol_error"


def test_stop_with_empty_content_rejected() -> None:
    terminal = chunk([{"index": 0, "delta": {}, "finish_reason": "stop"}])
    with pytest.raises(ServiceError) as exc_info:
        assemble_events([terminal, "[DONE]"])
    assert exc_info.value.code == "model_protocol_error"


def test_delta_role_rejected() -> None:
    event = chunk([{"index": 0, "delta": {"role": "user", "content": "х"}}])
    with pytest.raises(ServiceError) as exc_info:
        assemble_events([event, "[DONE]"])
    assert exc_info.value.code == "model_protocol_error"


def test_choice_index_not_zero_rejected() -> None:
    event = chunk([{"index": 1, "delta": {"content": "х"}}])
    with pytest.raises(ServiceError) as exc_info:
        assemble_events([event, "[DONE]"])
    assert exc_info.value.code == "model_protocol_error"


def test_reasoning_not_in_content() -> None:
    first = chunk([{"index": 0, "delta": {"reasoning_content": "скрытые размышления"}}])
    second = chunk(
        [{"index": 0, "delta": {"content": "ответ"}, "finish_reason": "stop"}]
    )
    result = assemble_events([first, second, "[DONE]"])
    assert result.output["message"]["content"] == "ответ"
    assert result.reasoning_seen is True
