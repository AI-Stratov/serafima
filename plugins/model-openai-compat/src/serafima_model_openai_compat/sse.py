from __future__ import annotations

from dataclasses import dataclass

from serafima_plugin_api import ServiceError

MAX_EVENT_BYTES = 262144


@dataclass(frozen=True)
class SseEvent:
    event: str
    data: str


class SseFramer:
    def __init__(self, max_event_bytes: int = MAX_EVENT_BYTES) -> None:
        self._buffer = b""
        self._strip_bom = True
        self._event = ""
        self._data: list[str] = []
        self._data_bytes = 0
        self._bytes_fed = 0
        self._boundary_offset = 0
        self._done = False
        self._max_event_bytes = max_event_bytes

    @property
    def boundary_offset(self) -> int:
        return self._boundary_offset

    def feed(self, chunk: bytes) -> list[SseEvent]:
        if self._done:
            return []
        self._bytes_fed += len(chunk)
        self._buffer += chunk
        events: list[SseEvent] = []
        while not self._done:
            raw, found = self._next_raw_line(final=False)
            if not found:
                break
            self._handle_raw_line(raw, events)
        return events

    def finish(self) -> list[SseEvent]:
        if self._done:
            return []
        events: list[SseEvent] = []
        while not self._done:
            raw, found = self._next_raw_line(final=True)
            if not found:
                break
            self._handle_raw_line(raw, events)
        return events

    def _next_raw_line(self, final: bool) -> tuple[bytes, bool]:
        buffer = self._buffer
        cr = buffer.find(b"\r")
        lf = buffer.find(b"\n")
        if cr != -1 and (lf == -1 or cr < lf):
            if cr == len(buffer) - 1 and not final:
                return b"", False
            take = cr + 2 if buffer.startswith(b"\n", cr + 1) else cr + 1
            self._buffer = buffer[take:]
            return buffer[:cr], True
        if lf != -1:
            self._buffer = buffer[lf + 1 :]
            return buffer[:lf], True
        if final and buffer:
            self._buffer = b""
            return buffer, True
        return b"", False

    def _handle_raw_line(self, raw: bytes, events: list[SseEvent]) -> None:
        if not raw:
            self._handle_line("", events)
            return
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ServiceError(
                "model_protocol_error", "невалидный UTF-8 в потоке", {}
            ) from exc
        if self._strip_bom:
            text = text.removeprefix("\ufeff")
            self._strip_bom = False
        self._handle_line(text, events)

    def _handle_line(self, line: str, events: list[SseEvent]) -> None:
        if not line:
            self._dispatch(events)
            return
        if line.startswith(":"):
            return
        name, _, value = line.partition(":")
        if value.startswith(" "):
            value = value[1:]
        if name == "data":
            self._append_data(value)
        elif name == "event":
            self._event = value

    def _append_data(self, value: str) -> None:
        size = len(value.encode("utf-8")) + 1
        if self._data_bytes + size > self._max_event_bytes:
            raise ServiceError(
                "model_response_too_large",
                "размер события превышает лимит",
                {
                    "measured_bytes": self._data_bytes + size,
                    "limit": self._max_event_bytes,
                },
            )
        self._data.append(value)
        self._data_bytes += size

    def _dispatch(self, events: list[SseEvent]) -> None:
        parts = self._data
        event = self._event
        self._event = ""
        self._data = []
        self._data_bytes = 0
        self._boundary_offset = self._bytes_fed - len(self._buffer)
        if not parts:
            return
        if event not in ("", "message"):
            raise ServiceError(
                "model_protocol_error",
                f"неизвестный тип события: {event}",
                {},
            )
        data = "\n".join(parts)
        events.append(SseEvent(event=event or "message", data=data))
        if data.strip() == "[DONE]":
            self._done = True
