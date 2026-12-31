"""Read-only CalDAV HTTP client and pure-Python RFC 5545 VEVENT parser."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, tzinfo
from typing import Protocol, cast
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx
from serafima_plugin_api import JsonObject, ServiceError
from serafima_plugin_sdk.http_pool import RotatingHttpClient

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


def _resolve_tz(tzid: str | None, default_tz: str) -> tzinfo:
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
            if candidate in ("UTC", "Etc/UTC"):
                return UTC
            continue
    return UTC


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


class CalDavClient(RotatingHttpClient):
    def __init__(
        self,
        config: MailCalendarConfig,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        super().__init__(
            error_prefix="caldav",
            service_label="CalDAV",
            base_url=config.caldav_url,
            ca_file=config.ca_file,
            connect_timeout_seconds=config.connect_timeout_seconds,
            request_timeout_seconds=config.request_timeout_seconds,
            max_response_bytes=config.max_response_bytes,
            use_base_url=False,
            transport=transport,
        )
        self._config = config
        self._username = config.caldav_username
        self._password: str | None = None

    def _has_credentials(self) -> bool:
        return bool(self._base_url and self._username and self._password)

    def _not_configured_message(self) -> str:
        return "Сначала задай адрес CalDAV, логин и пароль"

    def configure_runtime(
        self,
        *,
        caldav_url: str | None,
        username: str | None,
        password: str | None,
        ca_file: str | None,
    ) -> None:
        self._base_url = caldav_url
        self._username = username
        self._password = password
        self._ca_file = ca_file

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
        try:
            async with self._lease_raw_client() as (client, base_url):
                url = f"{base_url.rstrip('/')}/"
                async with client.stream(
                    upper_method,
                    url,
                    headers=headers,
                    content=content,
                    auth=httpx.BasicAuth(
                        cast(str, self._username), cast(str, self._password)
                    ),
                ) as response:
                    status = response.status_code
                    self._raise_for_status(
                        status,
                        allowed_error_statuses=frozenset({405}),
                        auth_message="Сервер CalDAV не принял учётные данные",
                        access_message="Нет доступа к календарю CalDAV",
                        not_found_message="Календарь CalDAV не найден",
                        use_action_not_applied=False,
                    )
                    raw_bytes = await self._read_bounded_bytes(response)
                    return status, raw_bytes.decode("utf-8", errors="replace"), url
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
