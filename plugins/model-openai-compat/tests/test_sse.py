from __future__ import annotations

import hashlib
import json

import pytest
from serafima_plugin_api import ServiceError

from serafima_model_openai_compat.sse import SseFramer

from conftest import (
    CR_DONE_PREFIX_BYTES,
    CR_DONE_PREFIX_HASH,
    TEXT_STOP_OUTPUT,
    assemble_events,
    data_bytes,
    done_wire,
    feed_chunks,
    feed_cuts,
)


def test_fixture_events() -> None:
    events = feed_chunks(data_bytes("text_stop.sse"))
    assert [event.event for event in events] == ["message"] * 6
    assert events[0].data.startswith('{"id":"chatcmpl-1"')
    trailer = json.loads(events[4].data)
    assert trailer["usage"]["total_tokens"] == 14
    assert events[5].data == "[DONE]"


def test_byte_by_byte_matches_whole_feed() -> None:
    payload = data_bytes("tool_calls.sse")
    assert feed_chunks(payload, 1) == feed_chunks(payload, len(payload))


def test_every_split_size_equivalent() -> None:
    payload = data_bytes("length_arguments.sse")
    base = feed_chunks(payload, len(payload))
    for size in (1, 2, 3, 7, 13, len(payload)):
        assert feed_chunks(payload, size) == base


def test_multibyte_split_across_chunks() -> None:
    line = 'data: {"content":"широф"}\n\n'.encode("utf-8")
    head = 'data: {"content":"ши'.encode("utf-8")
    assert line[: len(head)] == head
    framer = SseFramer()
    events: list = []
    for chunk in (head, line[len(head) :]):
        events.extend(framer.feed(chunk))
    events.extend(framer.finish())
    assert events == feed_chunks(line)


def test_crlf_and_cr_line_endings() -> None:
    payload = data_bytes("text_stop.sse")
    crlf = payload.replace(b"\n", b"\r\n")
    assert feed_chunks(crlf) == feed_chunks(payload)
    cr = payload.replace(b"\n", b"\r")
    assert feed_chunks(cr) == feed_chunks(payload)


def test_multiline_data_joined_with_lf() -> None:
    events = feed_chunks(b"data: line1\ndata: line2\ndata: line3\n\n")
    assert len(events) == 1
    assert events[0].data == "line1\nline2\nline3"


def test_comments_and_unknown_fields_ignored() -> None:
    stream = (
        b': ping\nid: 7\nretry: 100\nx-custom: 1\nevent: message\ndata: {"a":1}\n\n'
    )
    events = feed_chunks(stream)
    assert len(events) == 1
    assert events[0].event == "message"
    assert events[0].data == '{"a":1}'


def test_named_unknown_event_with_data_rejected() -> None:
    with pytest.raises(ServiceError) as exc_info:
        feed_chunks(b"event: ping\ndata: 1\n\n")
    assert exc_info.value.code == "model_protocol_error"


def test_event_without_data_ignored() -> None:
    assert feed_chunks(b"event: ping\n\n") == []


def test_single_initial_bom_stripped() -> None:
    payload = b"\xef\xbb\xbf" + data_bytes("text_stop.sse")
    events = feed_chunks(payload)
    assert events[0].data.startswith('{"id":"chatcmpl-1"')


def test_second_bom_stays_in_data() -> None:
    events = feed_chunks(b"\xef\xbb\xbfdata: \xef\xbb\xbf{}\n\n")
    assert events[0].data.startswith("\ufeff")


def test_invalid_utf8_rejected() -> None:
    with pytest.raises(ServiceError) as exc_info:
        feed_chunks(b'data: {"a":"\xff"}\n\n')
    assert exc_info.value.code == "model_protocol_error"


def test_truncated_multibyte_tail_rejected_on_finish() -> None:
    framer = SseFramer()
    framer.feed(b'data: {"a":"\xd0')
    with pytest.raises(ServiceError) as exc_info:
        framer.finish()
    assert exc_info.value.code == "model_protocol_error"


def test_event_payload_cap() -> None:
    big = b"x" * 262200
    with pytest.raises(ServiceError) as exc_info:
        feed_chunks(b"data: " + big + b"\n\n", 1)
    assert exc_info.value.code == "model_response_too_large"
    assert exc_info.value.details == {"measured_bytes": 262201, "limit": 262144}


def test_pending_event_dropped_at_eof() -> None:
    framer = SseFramer()
    assert framer.feed(b'data: {"a":1}') == []
    assert framer.finish() == []


def test_boundary_offset_independent_of_split() -> None:
    payload = data_bytes("text_stop.sse")
    marker = payload.find(b"\n\n", payload.find(b"data: [DONE]")) + 2
    whole = SseFramer()
    whole.feed(payload)
    assert whole.boundary_offset == marker
    split = SseFramer()
    for start in range(0, len(payload), 3):
        split.feed(payload[start : start + 3])
    assert split.boundary_offset == marker


def test_invalid_tail_after_done_not_decoded() -> None:
    marker = b"data: [DONE]\n\n"
    framer = SseFramer()
    events = framer.feed(marker + b"\xff\xfe data: {broken}" + b"z" * 32)
    assert [event.data for event in events] == ["[DONE]"]
    assert framer.boundary_offset == len(marker)
    assert framer.finish() == []


def test_valid_event_after_done_not_dispatched() -> None:
    marker = b"data: [DONE]\n\n"
    framer = SseFramer()
    events = framer.feed(marker + b'data: {"after":1}\n\n')
    assert [event.data for event in events] == ["[DONE]"]
    assert framer.boundary_offset == len(marker)
    assert framer.feed(b"data: late\n\n") == []
    assert framer.finish() == []


DONE_TAILS = [b"\xff", b": ignored\r\r\xff", b": ignored\r\rZ"]


@pytest.mark.parametrize("tail", DONE_TAILS)
@pytest.mark.parametrize(
    "cuts", [[], [213], list(range(1, 224))], ids=["whole", "213+11", "byte"]
)
def test_bytes_after_done_frozen_for_any_split(tail: bytes, cuts: list[int]) -> None:
    wire = done_wire(eol=b"\r", tail=tail)
    events = feed_cuts(wire, cuts)
    assert len(events) == 3
    assert events[-1].data == "[DONE]"
    result = assemble_events([event.data for event in events])
    assert result.output == TEXT_STOP_OUTPUT
    framer = SseFramer()
    for chunk in (wire[i : i + 1] for i in range(len(wire))):
        framer.feed(chunk)
    assert framer.boundary_offset == CR_DONE_PREFIX_BYTES
    assert (
        hashlib.sha256(wire[: framer.boundary_offset]).hexdigest()
        == CR_DONE_PREFIX_HASH
    )


@pytest.mark.parametrize("eol", [b"\n", b"\r\n", b"\r"])
def test_eol_matrix_same_result_every_split(eol: bytes) -> None:
    wire = done_wire(eol=eol)
    base = feed_chunks(wire, len(wire))
    assert len(base) == 3
    assert base[-1].data == "[DONE]"
    assert assemble_events([event.data for event in base]).output == TEXT_STOP_OUTPUT
    assert feed_chunks(wire, 1) == base
    assert feed_cuts(wire, [3, 7, 40, 213]) == base
    if eol == b"\r\n":
        assert feed_cuts(wire, [wire.index(b"\r\n") + 1]) == base


def test_invalid_utf8_inside_terminated_line_before_done_rejected() -> None:
    with pytest.raises(ServiceError) as exc_info:
        feed_chunks(b"data: {\xff}\r\r")
    assert exc_info.value.code == "model_protocol_error"
    with pytest.raises(ServiceError) as exc_info:
        feed_chunks(b"data: {\xff}\r\rdata: [DONE]\r\r")
    assert exc_info.value.code == "model_protocol_error"
