"""Read-only CalDAV HTTP client and pure-Python RFC 5545 VEVENT parser."""

from __future__ import annotations

import asyncio
import re
import ssl
import xml.etree.ElementTree as ET
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Protocol, cast
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx
from serafima_plugin_api import JsonObject, ServiceError

from serafima_mail_calendar.contracts import MailCalendarConfig

_ALLOWED_READ_METHODS = frozenset({"OPTIONS", "PROPFIND", "REPORT"})
_DURATION_RE = re.compile(
    r"(?P<sign>[+-])?P(?:(?P<weeks>\d+)W|(?:(?P<days>\d+)D)?(?:T(?:(?P<hours>\d+)H)?(?:(?P<minutes>\d+)M)?(?:(?P<seconds>\d+)S)?)?)\Z"
)
_WINDOWS_TZ_ALIASES: dict[str, str] = {
    "russian standard time": "Europe/Moscow",
    "utc": "UTC",
    "coordinated universal time": "UTC",
    "gmt standard time": "Europe/London",
    "central european standard time": "Europe/Berlin",
    "eastern standard time": "America/New_York",
    "pacific standard time": "America/Los_Angeles",
}

_PROPFIND_BODY = (
    '<?xml version="1.0" encoding="utf-8" ?>'
    '<d:propfind xmlns:d="DAV:">'
    "<d:prop><d:displayname/><d:resourcetype/></d:prop>"
    "</d:propfind>"
)


@dataclass(frozen=True, slots=True)
class CalendarPerson:
    name: str | None
    email: str | None

    def to_json(self) -> JsonObject:
        return {"name": self.name, "email": self.email}


@dataclass(frozen=True, slots=True)
class CalendarEvent:
    uid: str
    summary: str
    start: datetime
    end: datetime
    all_day: bool
    attendees: tuple[CalendarPerson, ...]
    organizer: CalendarPerson | None
    location: str | None
    description: str | None
    status: str

    def to_json(self) -> JsonObject:
        return {
            "uid": self.uid,
            "summary": self.summary,
            "start": format_utc_iso_z(self.start),
            "end": format_utc_iso_z(self.end),
            "all_day": self.all_day,
            "attendees": [person.to_json() for person in self.attendees],
            "organizer": self.organizer.to_json() if self.organizer else None,
            "location": self.location,
            "description": self.description,
            "status": self.status,
        }


class CalDavReader(Protocol):
    async def open(self) -> None: ...

    async def close(self) -> None: ...

    def configure_runtime(
        self,
        *,
        caldav_url: str | None,
        username: str | None,
        password: str | None,
        ca_file: str | None,
    ) -> None: ...

    async def check_connection(self) -> JsonObject: ...

    async def list_events(
        self, start: datetime, end: datetime
    ) -> list[CalendarEvent]: ...


def format_utc_iso_z(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _format_caldav_utc(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")


def _unfold_ical_lines(ics_text: str) -> list[str]:
    normalized = ics_text.replace("\r\n", "\n").replace("\r", "\n")
    lines: list[str] = []
    for raw_line in normalized.split("\n"):
        if raw_line.startswith((" ", "\t")) and lines:
            lines[-1] += raw_line[1:]
        else:
            lines.append(raw_line)
    return lines


def _unescape_ical_text(raw: str) -> str:
    out: list[str] = []
    idx = 0
    length = len(raw)
    while idx < length:
        ch = raw[idx]
        if ch == "\\" and idx + 1 < length:
            nxt = raw[idx + 1]
            if nxt in ("n", "N"):
                out.append("\n")
            elif nxt in (",", ";", "\\"):
                out.append(nxt)
            else:
                out.append(nxt)
            idx += 2
            continue
        out.append(ch)
        idx += 1
    return "".join(out)


def _split_property_line(line: str) -> tuple[str, dict[str, str], str] | None:
    in_quotes = False
    colon_idx = -1
    for idx, ch in enumerate(line):
        if ch == '"':
            in_quotes = not in_quotes
        elif ch == ":" and not in_quotes:
            colon_idx = idx
            break
    if colon_idx <= 0:
        return None
    header = line[:colon_idx]
    value = line[colon_idx + 1 :]

    parts: list[str] = []
    current: list[str] = []
    in_quotes = False
    for ch in header:
        if ch == '"':
            in_quotes = not in_quotes
            current.append(ch)
        elif ch == ";" and not in_quotes:
            parts.append("".join(current))
            current = []
        else:
            current.append(ch)
    parts.append("".join(current))

    name = parts[0].strip().upper()
    if not name:
        return None
    params: dict[str, str] = {}
    for token in parts[1:]:
        if "=" not in token:
            continue
        k, v = token.split("=", 1)
        cleaned_v = v.strip()
        if len(cleaned_v) >= 2 and cleaned_v[0] == '"' and cleaned_v[-1] == '"':
            cleaned_v = cleaned_v[1:-1]
        params[k.strip().upper()] = cleaned_v
    return name, params, value


def _resolve_tz(tzid: str | None, default_tz: str) -> ZoneInfo:
    candidates: list[str] = []
    if tzid:
        cleaned = tzid.strip().strip('"')
        candidates.append(cleaned)
        mapped = _WINDOWS_TZ_ALIASES.get(cleaned.lower())
        if mapped:
            candidates.append(mapped)
        if "/" in cleaned and cleaned.startswith("/"):
            candidates.append(cleaned.lstrip("/"))
    candidates.append(default_tz)
    candidates.append("UTC")
    for candidate in candidates:
        try:
            return ZoneInfo(candidate)
        except ZoneInfoNotFoundError:
            continue
    return ZoneInfo("UTC")


def _parse_ical_datetime(
    value: str, params: dict[str, str], default_tz: str
) -> tuple[datetime, bool] | None:
    raw = value.strip()
    if not raw:
        return None
    is_date_only = params.get("VALUE", "").upper() == "DATE" or (
        len(raw) == 8 and raw.isdigit()
    )
    if is_date_only:
        try:
            parsed_date = date(int(raw[0:4]), int(raw[4:6]), int(raw[6:8]))
        except ValueError:
            return None
        tz = _resolve_tz(params.get("TZID"), default_tz)
        dt = datetime(
            parsed_date.year, parsed_date.month, parsed_date.day, tzinfo=tz
        ).astimezone(UTC)
        return dt, True

    if raw.endswith("Z"):
        try:
            dt = datetime.strptime(raw, "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
        except ValueError:
            return None
        return dt, False

    try:
        naive = datetime.strptime(raw, "%Y%m%dT%H%M%S")
    except ValueError:
        try:
            parsed_iso = datetime.fromisoformat(raw)
        except ValueError:
            return None
        if parsed_iso.tzinfo is None:
            tz = _resolve_tz(params.get("TZID"), default_tz)
            return parsed_iso.replace(tzinfo=tz).astimezone(UTC), False
        return parsed_iso.astimezone(UTC), False

    tz = _resolve_tz(params.get("TZID"), default_tz)
    return naive.replace(tzinfo=tz).astimezone(UTC), False


def _parse_ical_duration(raw: str) -> timedelta | None:
    match = _DURATION_RE.fullmatch(raw.strip())
    if match is None:
        return None
    sign = -1 if match.group("sign") == "-" else 1
    weeks = int(match.group("weeks") or 0)
    days = int(match.group("days") or 0)
    hours = int(match.group("hours") or 0)
    minutes = int(match.group("minutes") or 0)
    seconds = int(match.group("seconds") or 0)
    delta = timedelta(
        weeks=weeks, days=days, hours=hours, minutes=minutes, seconds=seconds
    )
    return delta if sign > 0 else -delta


def _parse_person(params: dict[str, str], value: str) -> CalendarPerson | None:
    cn = params.get("CN")
    name = _unescape_ical_text(cn).strip() if cn and cn.strip() else None
    raw_val = value.strip()
    email: str | None = None
    if raw_val.lower().startswith("mailto:"):
        candidate = raw_val[7:].strip().lower()
        email = candidate or None
    elif "@" in raw_val:
        email = raw_val.lower()
    if name is None and email is None:
        return None
    return CalendarPerson(name=name, email=email)


def parse_icalendar_events(
    ics_text: str, *, default_tz: str = "UTC", require_expanded: bool = False
) -> list[CalendarEvent]:
    events: list[CalendarEvent] = []
    in_event = False
    nested_depth = 0
    props: dict[str, tuple[dict[str, str], str]] = {}
    attendees: list[CalendarPerson] = []

    def _flush_event() -> None:
        status_entry = props.get("STATUS")
        status = (
            status_entry[1].strip().upper()
            if status_entry is not None and status_entry[1].strip()
            else "CONFIRMED"
        )
        if status == "CANCELLED":
            return
        if require_expanded and ("RRULE" in props or "RDATE" in props):
            raise ServiceError(
                "caldav_unexpanded_series",
                "Сервер не развернул повторяющиеся встречи в запрошенном периоде",
                {},
            )
        start_entry = props.get("DTSTART")
        if start_entry is None:
            return
        parsed_start = _parse_ical_datetime(start_entry[1], start_entry[0], default_tz)
        if parsed_start is None:
            return
        start_dt, all_day = parsed_start

        end_dt: datetime | None = None
        end_entry = props.get("DTEND")
        if end_entry is not None:
            parsed_end = _parse_ical_datetime(end_entry[1], end_entry[0], default_tz)
            if parsed_end is not None:
                end_dt = parsed_end[0]
        if end_dt is None:
            dur_entry = props.get("DURATION")
            if dur_entry is not None:
                delta = _parse_ical_duration(dur_entry[1])
                if delta is not None:
                    end_dt = start_dt + delta
        if end_dt is None:
            end_dt = start_dt + timedelta(days=1) if all_day else start_dt

        uid_entry = props.get("UID")
        uid = (
            uid_entry[1].strip()
            if uid_entry is not None and uid_entry[1].strip()
            else f"event-{format_utc_iso_z(start_dt)}"
        )
        summary_entry = props.get("SUMMARY")
        summary = (
            _unescape_ical_text(summary_entry[1]).strip()
            if summary_entry is not None and summary_entry[1].strip()
            else "(Без названия)"
        )
        loc_entry = props.get("LOCATION")
        location = (
            _unescape_ical_text(loc_entry[1]).strip()
            if loc_entry is not None and loc_entry[1].strip()
            else None
        )
        desc_entry = props.get("DESCRIPTION")
        description = (
            _unescape_ical_text(desc_entry[1]).strip()[:2000]
            if desc_entry is not None and desc_entry[1].strip()
            else None
        )
        org_entry = props.get("ORGANIZER")
        organizer = (
            _parse_person(org_entry[0], org_entry[1]) if org_entry is not None else None
        )
        events.append(
            CalendarEvent(
                uid=uid,
                summary=summary,
                start=start_dt,
                end=end_dt,
                all_day=all_day,
                attendees=tuple(attendees),
                organizer=organizer,
                location=location,
                description=description,
                status=status,
            )
        )

    for line in _unfold_ical_lines(ics_text):
        stripped = line.strip()
        if not stripped:
            continue
        upper = stripped.upper()
        if upper == "BEGIN:VEVENT":
            in_event = True
            nested_depth = 0
            props = {}
            attendees = []
            continue
        if upper == "END:VEVENT":
            if in_event:
                _flush_event()
            in_event = False
            nested_depth = 0
            props = {}
            attendees = []
            continue
        if not in_event:
            continue
        if upper.startswith("BEGIN:"):
            nested_depth += 1
            continue
        if upper.startswith("END:"):
            nested_depth = max(0, nested_depth - 1)
            continue
        if nested_depth > 0:
            continue
        parsed = _split_property_line(line)
        if parsed is None:
            continue
        name, params, value = parsed
        if name == "ATTENDEE":
            person = _parse_person(params, value)
            if person is not None:
                attendees.append(person)
        elif name not in props:
            props[name] = (params, value)

    events.sort(key=lambda item: (item.start, item.uid))
    return events


def _xml_local_name(tag: str) -> str:
    if "}" in tag:
        return tag.rsplit("}", 1)[1].lower()
    return tag.lower()


def _extract_calendar_data_blocks(xml_text: str) -> list[str]:
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise ServiceError(
            "caldav_bad_response",
            "Сервер CalDAV вернул некорректный XML",
            {},
        ) from exc
    blocks: list[str] = []
    for elem in root.iter():
        if _xml_local_name(elem.tag) == "calendar-data" and elem.text:
            blocks.append(elem.text)
    return blocks


def _extract_displayname(xml_text: str) -> str | None:
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return None
    for elem in root.iter():
        if _xml_local_name(elem.tag) == "displayname" and elem.text:
            cleaned = elem.text.strip()
            if cleaned:
                return cleaned
    return None


def _build_calendar_query_xml(start: datetime, end: datetime) -> str:
    start_str = _format_caldav_utc(start)
    end_str = _format_caldav_utc(end)
    return (
        '<?xml version="1.0" encoding="utf-8" ?>'
        '<c:calendar-query xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">'
        f'<d:prop><d:getetag/><c:calendar-data><c:expand start="{start_str}" end="{end_str}"/></c:calendar-data></d:prop>'
        "<c:filter>"
        '<c:comp-filter name="VCALENDAR">'
        '<c:comp-filter name="VEVENT">'
        f'<c:time-range start="{start_str}" end="{end_str}"/>'
        "</c:comp-filter>"
        "</c:comp-filter>"
        "</c:filter>"
        "</c:calendar-query>"
    )


class CalDavClient:
    def __init__(
        self,
        config: MailCalendarConfig,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._config = config
        self._caldav_url = config.caldav_url
        self._username = config.caldav_username
        self._password: str | None = None
        self._ca_file = config.ca_file
        self._transport = transport
        self._client: httpx.AsyncClient | None = None
        self._client_key: tuple[str, str | None] | None = None
        self._inflight: dict[httpx.AsyncClient, int] = {}
        self._retired: set[httpx.AsyncClient] = set()
        self._lock = asyncio.Lock()
        self._opened = False

    def configure_runtime(
        self,
        *,
        caldav_url: str | None,
        username: str | None,
        password: str | None,
        ca_file: str | None,
    ) -> None:
        self._caldav_url = caldav_url
        self._username = username
        self._password = password
        self._ca_file = ca_file

    def _build_client(self, ca_file: str | None) -> httpx.AsyncClient:
        verify: bool | ssl.SSLContext = True
        if ca_file is not None:
            try:
                verify = ssl.create_default_context(cafile=ca_file)
            except (OSError, ssl.SSLError, ValueError) as exc:
                raise ServiceError(
                    "caldav_tls_config",
                    "Не удалось загрузить сертификат CA для CalDAV",
                    {},
                ) from exc
        timeout = httpx.Timeout(
            connect=self._config.connect_timeout_seconds,
            read=self._config.request_timeout_seconds,
            write=self._config.connect_timeout_seconds,
            pool=self._config.connect_timeout_seconds,
        )
        return httpx.AsyncClient(
            timeout=timeout,
            verify=verify,
            transport=self._transport,
            follow_redirects=False,
            trust_env=False,
        )

    async def open(self) -> None:
        self._opened = True
        if self._caldav_url is not None and self._client is None:
            try:
                self._client = self._build_client(self._ca_file)
                self._client_key = (self._caldav_url, self._ca_file)
            except ServiceError:
                pass

    @staticmethod
    async def _aclose_all(clients: list[httpx.AsyncClient]) -> None:
        first_exc: BaseException | None = None
        for item in clients:
            try:
                await item.aclose()
            except BaseException as exc:
                if first_exc is None:
                    first_exc = exc
        if first_exc is not None:
            raise first_exc

    async def close(self) -> None:
        to_close: list[httpx.AsyncClient] = []
        async with self._lock:
            self._opened = False
            self._client_key = None
            client = self._client
            if client is not None:
                self._client = None
                if self._inflight.get(client, 0) > 0:
                    self._retired.add(client)
                else:
                    to_close.append(client)
            for retired in list(self._retired):
                if self._inflight.get(retired, 0) <= 0:
                    self._retired.discard(retired)
                    to_close.append(retired)
        await self._aclose_all(to_close)

    @asynccontextmanager
    async def _lease_client(
        self,
    ) -> AsyncIterator[tuple[httpx.AsyncClient, str, str, str]]:
        to_close: list[httpx.AsyncClient] = []
        async with self._lock:
            if not self._opened:
                raise ServiceError(
                    "caldav_unavailable",
                    "Клиент CalDAV не запущен",
                    {},
                )
            if not self._caldav_url or not self._username or not self._password:
                raise ServiceError(
                    "caldav_not_configured",
                    "Сначала задай адрес CalDAV, логин и пароль",
                    {},
                )
            desired = (self._caldav_url, self._ca_file)
            if self._client is None or self._client_key != desired:
                built = self._build_client(self._ca_file)
                old = self._client
                if old is not None:
                    if self._inflight.get(old, 0) > 0:
                        self._retired.add(old)
                    else:
                        to_close.append(old)
                self._client = built
                self._client_key = desired
            client = self._client
            url = f"{self._caldav_url.rstrip('/')}/"
            username = self._username
            password = self._password
            self._inflight[client] = self._inflight.get(client, 0) + 1
        try:
            yield client, url, username, password
        finally:
            async with self._lock:
                remaining = self._inflight.get(client, 1) - 1
                if remaining <= 0:
                    self._inflight.pop(client, None)
                    if client in self._retired:
                        self._retired.discard(client)
                        to_close.append(client)
                else:
                    self._inflight[client] = remaining
            if to_close:
                await self._aclose_all(to_close)

    async def _request_readonly(
        self,
        method: str,
        *,
        headers: dict[str, str] | None = None,
        content: bytes | None = None,
    ) -> tuple[int, str, str]:
        upper_method = method.upper()
        if upper_method not in _ALLOWED_READ_METHODS:
            raise ServiceError(
                "caldav_read_only",
                f"Метод {upper_method} запрещён в read-only клиенте CalDAV",
                {},
            )
        raw_buf = bytearray()
        try:
            async with self._lease_client() as (client, url, username, password):
                async with client.stream(
                    upper_method,
                    url,
                    headers=headers,
                    content=content,
                    auth=httpx.BasicAuth(username, password),
                ) as response:
                    status = response.status_code
                    if 300 <= status < 400:
                        raise ServiceError(
                            "caldav_auth_redirect",
                            "Сервер CalDAV вернул перенаправление",
                            {},
                        )
                    if status == 401:
                        raise ServiceError(
                            "caldav_auth_failed",
                            "Сервер CalDAV не принял учётные данные",
                            {},
                        )
                    if status == 403:
                        raise ServiceError(
                            "caldav_access_denied",
                            "Нет доступа к календарю CalDAV",
                            {},
                        )
                    if status == 404:
                        raise ServiceError(
                            "caldav_not_found",
                            "Календарь CalDAV не найден",
                            {},
                        )
                    if status == 429:
                        raise ServiceError(
                            "caldav_rate_limited",
                            "Сервер CalDAV ограничил частоту запросов",
                            {},
                        )
                    if status >= 400 and status != 405:
                        raise ServiceError(
                            "caldav_unavailable",
                            f"Сервер CalDAV вернул HTTP {status}",
                            {},
                        )
                    content_length = response.headers.get("content-length")
                    if content_length is not None and content_length.isdigit():
                        if int(content_length) > self._config.max_response_bytes:
                            raise ServiceError(
                                "caldav_response_too_large",
                                "Ответ CalDAV превышает лимит размера",
                                {},
                            )
                    async for chunk in response.aiter_bytes():
                        if len(raw_buf) + len(chunk) > self._config.max_response_bytes:
                            raise ServiceError(
                                "caldav_response_too_large",
                                "Ответ CalDAV превышает лимит размера",
                                {},
                            )
                        raw_buf.extend(chunk)
                    return status, bytes(raw_buf).decode("utf-8", errors="replace"), url
        except ServiceError:
            raise
        except httpx.TimeoutException as exc:
            raise ServiceError(
                "caldav_timeout",
                "Превышено время ожидания ответа от CalDAV",
                {},
            ) from exc
        except (httpx.HTTPError, RuntimeError) as exc:
            raise ServiceError(
                "caldav_unavailable",
                "Не удалось выполнить запрос к CalDAV",
                {},
            ) from exc

    async def check_connection(self) -> JsonObject:
        status, body, url = await self._request_readonly(
            "PROPFIND",
            headers={
                "Depth": "0",
                "Content-Type": "application/xml; charset=utf-8",
            },
            content=_PROPFIND_BODY.encode("utf-8"),
        )
        if status == 405:
            status, body, url = await self._request_readonly("OPTIONS")
            if status not in (200, 204):
                raise ServiceError(
                    "caldav_unavailable",
                    f"Сервер CalDAV вернул HTTP {status}",
                    {},
                )
            displayname = None
        else:
            displayname = _extract_displayname(body)
        return {
            "enabled": True,
            "ok": True,
            "status": "ok",
            "caldav_url": url.rstrip("/"),
            "calendar_name": displayname or "Календарь CalDAV",
        }

    async def list_events(self, start: datetime, end: datetime) -> list[CalendarEvent]:
        query_xml = _build_calendar_query_xml(start, end)
        status, body, _ = await self._request_readonly(
            "REPORT",
            headers={
                "Depth": "1",
                "Content-Type": "application/xml; charset=utf-8",
            },
            content=query_xml.encode("utf-8"),
        )
        if status not in (200, 207):
            raise ServiceError(
                "caldav_unavailable",
                f"Сервер CalDAV вернул HTTP {status} на calendar-query",
                {},
            )
        blocks = _extract_calendar_data_blocks(body)
        start_utc = start.astimezone(UTC)
        end_utc = end.astimezone(UTC)
        seen: set[tuple[str, str]] = set()
        events: list[CalendarEvent] = []
        for ics in blocks:
            for ev in parse_icalendar_events(
                ics, default_tz=self._config.default_timezone, require_expanded=True
            ):
                if ev.end < start_utc or ev.start > end_utc:
                    continue
                dedupe = (ev.uid, format_utc_iso_z(ev.start))
                if dedupe in seen:
                    continue
                seen.add(dedupe)
                events.append(ev)
        events.sort(key=lambda item: (item.start, item.uid))
        return cast(list[CalendarEvent], events)
