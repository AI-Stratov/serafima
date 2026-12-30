"""Config, secret-slot parsing, and input validators for serafima.integration.mail_calendar."""

from __future__ import annotations

import json
import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import cast
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from serafima_plugin_api import ConfigError, ServiceError
from serafima_plugin_sdk.connection_store import normalize_ca_file, normalize_http_url

_ENV_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,127}\Z")
_ID_RE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._:-]{0,127}\Z")
_UID_RE = re.compile(r"[0-9]{1,20}\Z")
_HOST_RE = re.compile(r"[A-Za-z0-9._:\[\]-]{1,255}\Z")

DEFAULT_IMAP_PORT = 993
DEFAULT_IMAP_FOLDER = "INBOX"
DEFAULT_MEETING_LEAD_MINUTES = 30
MIN_MEETING_LEAD_MINUTES = 5
MAX_MEETING_LEAD_MINUTES = 120
MAX_IMPORTANT_SENDERS = 100

_CONFIG_KEYS = frozenset(
    {
        "connection_dir_env",
        "secret_env",
        "caldav_enabled",
        "caldav_url",
        "caldav_username",
        "imap_enabled",
        "imap_host",
        "imap_port",
        "imap_use_ssl",
        "imap_username",
        "imap_folder",
        "important_senders",
        "meeting_lead_minutes",
        "poll_interval_seconds",
        "ca_file",
        "connect_timeout_seconds",
        "request_timeout_seconds",
        "max_response_bytes",
        "max_events_per_poll",
        "max_mail_per_poll",
        "max_mail_body_chars",
        "default_timezone",
    }
)


@dataclass(frozen=True)
class MailCalendarConfig:
    connection_dir_env: str | None = None
    secret_env: str | None = None
    caldav_enabled: bool = True
    caldav_url: str | None = None
    caldav_username: str | None = None
    imap_enabled: bool = False
    imap_host: str | None = None
    imap_port: int = DEFAULT_IMAP_PORT
    imap_use_ssl: bool = True
    imap_username: str | None = None
    imap_folder: str = DEFAULT_IMAP_FOLDER
    important_senders: tuple[str, ...] = ()
    meeting_lead_minutes: int = DEFAULT_MEETING_LEAD_MINUTES
    poll_interval_seconds: int = 0
    ca_file: str | None = None
    connect_timeout_seconds: float = 5.0
    request_timeout_seconds: float = 15.0
    max_response_bytes: int = 1_048_576
    max_events_per_poll: int = 50
    max_mail_per_poll: int = 20
    max_mail_body_chars: int = 4000
    default_timezone: str = "UTC"


def _bad_request(message: str) -> ServiceError:
    return ServiceError("bad_request", message, {})


def normalize_caldav_url(
    raw: object, *, on_error: Callable[[str], Exception]
) -> str | None:
    return normalize_http_url(
        raw,
        label="caldav_url",
        allow_loopback_http=True,
        allow_empty=True,
        max_length=2048,
        on_error=on_error,
    )


def normalize_optional_username(
    raw: object, *, label: str, on_error: Callable[[str], Exception]
) -> str | None:
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise on_error(f"{label} должен быть строкой или null")
    cleaned = raw.strip()
    if not cleaned:
        return None
    if len(cleaned) > 256 or any(ord(ch) < 32 for ch in cleaned):
        raise on_error(f"Некорректное значение {label}")
    return cleaned


def normalize_imap_host(
    raw: object, *, on_error: Callable[[str], Exception]
) -> str | None:
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise on_error("imap_host должен быть строкой или null")
    cleaned = raw.strip().lower()
    if not cleaned:
        return None
    if (
        "://" in cleaned
        or "/" in cleaned
        or any(ch.isspace() or ord(ch) < 32 for ch in cleaned)
        or _HOST_RE.fullmatch(cleaned) is None
    ):
        raise on_error("Некорректный imap_host")
    return cleaned


def normalize_imap_port(raw: object, *, on_error: Callable[[str], Exception]) -> int:
    if isinstance(raw, bool) or not isinstance(raw, int) or not 1 <= raw <= 65535:
        raise on_error("imap_port должен быть целым числом 1..65535")
    return raw


def normalize_imap_folder(raw: object, *, on_error: Callable[[str], Exception]) -> str:
    if not isinstance(raw, str):
        raise on_error("imap_folder должен быть строкой")
    cleaned = raw.strip()
    if (
        not cleaned
        or len(cleaned) > 256
        or any(ord(ch) < 32 or ch in ("\r", "\n", "\x00") for ch in cleaned)
    ):
        raise on_error("Некорректное имя папки imap_folder")
    return cleaned


def normalize_important_senders(
    raw: object, *, on_error: Callable[[str], Exception]
) -> tuple[str, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list) or len(raw) > MAX_IMPORTANT_SENDERS:
        raise on_error(
            f"important_senders должен быть списком до {MAX_IMPORTANT_SENDERS} элементов"
        )
    seen: set[str] = set()
    ordered: list[str] = []
    for item in raw:
        if not isinstance(item, str):
            raise on_error("Элементы important_senders должны быть строками")
        cleaned = item.strip().lower()
        if not cleaned:
            continue
        if (
            len(cleaned) > 256
            or any(ch.isspace() or ord(ch) < 32 for ch in cleaned)
            or ("@" not in cleaned and "." not in cleaned)
        ):
            raise on_error("Некорректный адрес или домен в important_senders")
        if cleaned not in seen:
            seen.add(cleaned)
            ordered.append(cleaned)
    return tuple(ordered)


def normalize_meeting_lead_minutes(
    raw: object, *, on_error: Callable[[str], Exception]
) -> int:
    if (
        isinstance(raw, bool)
        or not isinstance(raw, int)
        or not MIN_MEETING_LEAD_MINUTES <= raw <= MAX_MEETING_LEAD_MINUTES
    ):
        raise on_error(
            "meeting_lead_minutes должен быть целым числом "
            f"{MIN_MEETING_LEAD_MINUTES}..{MAX_MEETING_LEAD_MINUTES}"
        )
    return raw


def normalize_poll_interval(
    raw: object, *, on_error: Callable[[str], Exception]
) -> int:
    if (
        isinstance(raw, bool)
        or not isinstance(raw, int)
        or (raw != 0 and not 60 <= raw <= 3600)
    ):
        raise on_error("poll_interval_seconds должен быть 0 или 60..3600")
    return raw


def normalize_bool(
    raw: object, *, label: str, on_error: Callable[[str], Exception]
) -> bool:
    if not isinstance(raw, bool):
        raise on_error(f"{label} должен быть булевым значением")
    return raw


def parse_secret_slot(secret: str | None) -> tuple[str | None, str | None]:
    if secret is None or not secret:
        return None, None
    stripped = secret.strip()
    if stripped.startswith("{") and stripped.endswith("}"):
        try:
            parsed = json.loads(stripped)
        except ValueError:
            parsed = None
        if isinstance(parsed, dict) and set(parsed).issubset(
            {"caldav_password", "imap_password"}
        ):
            raw_caldav = parsed.get("caldav_password")
            raw_imap = parsed.get("imap_password")
            caldav_pw = (
                raw_caldav
                if isinstance(raw_caldav, str)
                and raw_caldav
                and "\r" not in raw_caldav
                and "\n" not in raw_caldav
                else None
            )
            imap_pw = (
                raw_imap
                if isinstance(raw_imap, str)
                and raw_imap
                and "\r" not in raw_imap
                and "\n" not in raw_imap
                else None
            )
            return caldav_pw, imap_pw
    return secret, secret


def _env_name(raw: object, field_name: str) -> str:
    if not isinstance(raw, str) or _ENV_RE.fullmatch(raw) is None:
        raise ConfigError(
            f"config.{field_name} должен быть именем переменной окружения"
        )
    return raw


def _int_range(raw: object, name: str, lo: int, hi: int) -> int:
    if isinstance(raw, bool) or not isinstance(raw, int) or not lo <= raw <= hi:
        raise ConfigError(f"config.{name} должен быть целым числом {lo}..{hi}")
    return raw


def _pos_float(raw: object, name: str) -> float:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)) or float(raw) <= 0:
        raise ConfigError(f"config.{name} должен быть положительным числом")
    return float(raw)


def _normalize_timezone(raw: object) -> str:
    if not isinstance(raw, str) or not raw.strip() or len(raw) > 64:
        raise ConfigError("config.default_timezone должен быть именем часового пояса")
    tz_name = raw.strip()
    try:
        ZoneInfo(tz_name)
    except ZoneInfoNotFoundError as exc:
        raise ConfigError(f"Неизвестный часовой пояс: {tz_name}") from exc
    return tz_name


def parse_config(raw: object) -> MailCalendarConfig:
    if not isinstance(raw, dict):
        raise ConfigError("config должен быть объектом")
    unknown = set(map(str, raw)) - _CONFIG_KEYS
    if unknown:
        raise ConfigError(f"неизвестные поля config: {', '.join(sorted(unknown))}")

    defaults = MailCalendarConfig()
    connection_dir_env: str | None = None
    if raw.get("connection_dir_env") is not None:
        connection_dir_env = _env_name(raw["connection_dir_env"], "connection_dir_env")

    secret_env: str | None = None
    if raw.get("secret_env") is not None:
        secret_env = _env_name(raw["secret_env"], "secret_env")

    caldav_url = normalize_caldav_url(raw.get("caldav_url"), on_error=ConfigError)
    imap_host = normalize_imap_host(raw.get("imap_host"), on_error=ConfigError)
    if connection_dir_env is None and caldav_url is None and imap_host is None:
        raise ConfigError("config требует connection_dir_env либо caldav_url/imap_host")

    return MailCalendarConfig(
        connection_dir_env=connection_dir_env,
        secret_env=secret_env,
        caldav_enabled=normalize_bool(
            raw.get("caldav_enabled", defaults.caldav_enabled),
            label="config.caldav_enabled",
            on_error=ConfigError,
        ),
        caldav_url=caldav_url,
        caldav_username=normalize_optional_username(
            raw.get("caldav_username"),
            label="config.caldav_username",
            on_error=ConfigError,
        ),
        imap_enabled=normalize_bool(
            raw.get("imap_enabled", defaults.imap_enabled),
            label="config.imap_enabled",
            on_error=ConfigError,
        ),
        imap_host=imap_host,
        imap_port=normalize_imap_port(
            raw.get("imap_port", defaults.imap_port), on_error=ConfigError
        ),
        imap_use_ssl=normalize_bool(
            raw.get("imap_use_ssl", defaults.imap_use_ssl),
            label="config.imap_use_ssl",
            on_error=ConfigError,
        ),
        imap_username=normalize_optional_username(
            raw.get("imap_username"),
            label="config.imap_username",
            on_error=ConfigError,
        ),
        imap_folder=normalize_imap_folder(
            raw.get("imap_folder", defaults.imap_folder), on_error=ConfigError
        ),
        important_senders=normalize_important_senders(
            raw.get("important_senders"), on_error=ConfigError
        ),
        meeting_lead_minutes=normalize_meeting_lead_minutes(
            raw.get("meeting_lead_minutes", defaults.meeting_lead_minutes),
            on_error=ConfigError,
        ),
        poll_interval_seconds=normalize_poll_interval(
            raw.get("poll_interval_seconds", defaults.poll_interval_seconds),
            on_error=ConfigError,
        ),
        ca_file=normalize_ca_file(raw.get("ca_file"), on_error=ConfigError),
        connect_timeout_seconds=_pos_float(
            raw.get("connect_timeout_seconds", defaults.connect_timeout_seconds),
            "connect_timeout_seconds",
        ),
        request_timeout_seconds=_pos_float(
            raw.get("request_timeout_seconds", defaults.request_timeout_seconds),
            "request_timeout_seconds",
        ),
        max_response_bytes=_int_range(
            raw.get("max_response_bytes", defaults.max_response_bytes),
            "max_response_bytes",
            4096,
            10_485_760,
        ),
        max_events_per_poll=_int_range(
            raw.get("max_events_per_poll", defaults.max_events_per_poll),
            "max_events_per_poll",
            1,
            200,
        ),
        max_mail_per_poll=_int_range(
            raw.get("max_mail_per_poll", defaults.max_mail_per_poll),
            "max_mail_per_poll",
            1,
            100,
        ),
        max_mail_body_chars=_int_range(
            raw.get("max_mail_body_chars", defaults.max_mail_body_chars),
            "max_mail_body_chars",
            200,
            16000,
        ),
        default_timezone=_normalize_timezone(
            raw.get("default_timezone", defaults.default_timezone)
        ),
    )


def load_secret(env_name: str, *, allow_missing: bool = False) -> str | None:
    value = os.environ.get(env_name)
    if value is None:
        if allow_missing:
            return None
        raise ConfigError(f"переменная окружения {env_name} не задана")
    if not value or value.strip() != value or "\n" in value or "\r" in value:
        raise ConfigError(
            f"переменная {env_name} пустая или содержит недопустимые пробелы/переносы"
        )
    return value


def validate_events_list_input(payload: object) -> tuple[int, int, bool]:
    if not isinstance(payload, dict):
        raise _bad_request("input должен быть объектом")
    unknown = set(payload) - {"hours_ahead", "limit", "include_memory_context"}
    if unknown:
        raise _bad_request(f"неизвестные поля input: {', '.join(sorted(unknown))}")
    hours_ahead = payload.get("hours_ahead", 24)
    if (
        isinstance(hours_ahead, bool)
        or not isinstance(hours_ahead, int)
        or not 1 <= hours_ahead <= 168
    ):
        raise _bad_request("hours_ahead должен быть целым числом 1..168")
    limit = payload.get("limit", 10)
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 50:
        raise _bad_request("limit должен быть целым числом 1..50")
    include_memory = payload.get("include_memory_context", True)
    if not isinstance(include_memory, bool):
        raise _bad_request("include_memory_context должен быть булевым")
    return hours_ahead, limit, include_memory


@dataclass(frozen=True)
class MailSearchInput:
    query: str | None
    sender: str | None
    unseen_only: bool
    folder: str | None
    limit: int


def validate_mail_search_input(payload: object) -> MailSearchInput:
    if not isinstance(payload, dict):
        raise _bad_request("input должен быть объектом")
    unknown = set(payload) - {"query", "sender", "unseen_only", "folder", "limit"}
    if unknown:
        raise _bad_request(f"неизвестные поля input: {', '.join(sorted(unknown))}")

    raw_query = payload.get("query")
    query: str | None = None
    if raw_query is not None:
        if not isinstance(raw_query, str) or len(raw_query) > 500:
            raise _bad_request("query должен быть строкой до 500 символов")
        cleaned_q = raw_query.strip()
        query = cleaned_q or None

    raw_sender = payload.get("sender")
    sender: str | None = None
    if raw_sender is not None:
        if not isinstance(raw_sender, str) or len(raw_sender) > 256:
            raise _bad_request("sender должен быть строкой до 256 символов")
        cleaned_s = raw_sender.strip().lower()
        sender = cleaned_s or None

    unseen_only = payload.get("unseen_only", False)
    if not isinstance(unseen_only, bool):
        raise _bad_request("unseen_only должен быть булевым")

    raw_folder = payload.get("folder")
    folder: str | None = None
    if raw_folder is not None:
        folder = normalize_imap_folder(raw_folder, on_error=_bad_request)

    limit = payload.get("limit", 10)
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 50:
        raise _bad_request("limit должен быть целым числом 1..50")

    return MailSearchInput(
        query=query,
        sender=sender,
        unseen_only=unseen_only,
        folder=folder,
        limit=limit,
    )


@dataclass(frozen=True)
class MailReadInput:
    mailbox_ref: str | None
    uid: str
    folder: str | None
    max_chars: int


def validate_mail_read_input(payload: object) -> MailReadInput:
    if not isinstance(payload, dict):
        raise _bad_request("input должен быть объектом")
    unknown = set(payload) - {"uid", "folder", "max_chars", "mailbox_ref"}
    if unknown:
        raise _bad_request(f"неизвестные поля input: {', '.join(sorted(unknown))}")
    raw_uid = payload.get("uid")
    if isinstance(raw_uid, int) and not isinstance(raw_uid, bool) and raw_uid > 0:
        uid = str(raw_uid)
    elif isinstance(raw_uid, str) and _UID_RE.fullmatch(raw_uid.strip()) is not None:
        uid = raw_uid.strip()
    else:
        raise _bad_request("uid должен быть положительным числовым идентификатором")

    raw_folder = payload.get("folder")
    folder: str | None = None
    if raw_folder is not None:
        folder = normalize_imap_folder(raw_folder, on_error=_bad_request)

    max_chars = payload.get("max_chars", 4000)
    if (
        isinstance(max_chars, bool)
        or not isinstance(max_chars, int)
        or not 100 <= max_chars <= 16000
    ):
        raise _bad_request("max_chars должен быть целым числом 100..16000")

    mailbox_ref = payload.get("mailbox_ref")
    if mailbox_ref is not None and (
        not isinstance(mailbox_ref, str)
        or re.fullmatch(r"[a-f0-9]{64}", mailbox_ref) is None
    ):
        raise _bad_request("Некорректный mailbox_ref из результата поиска")
    return MailReadInput(
        mailbox_ref=mailbox_ref, uid=uid, folder=folder, max_chars=max_chars
    )


def validate_poll_input(payload: object) -> str | None:
    if not isinstance(payload, dict):
        raise _bad_request("input должен быть объектом")
    unknown = set(payload) - {"request_id"}
    if unknown:
        raise _bad_request(f"неизвестные поля input: {', '.join(sorted(unknown))}")
    raw = payload.get("request_id")
    if raw is None:
        return None
    if not isinstance(raw, str) or _ID_RE.fullmatch(raw) is None:
        raise _bad_request("request_id должен быть непустым идентификатором")
    return cast(str, raw)


def validate_status_input(payload: object) -> None:
    if not isinstance(payload, dict) or payload:
        raise _bad_request("status принимает пустой объект")


def validate_request_lookup_input(payload: object) -> str:
    if not isinstance(payload, dict) or set(payload) != {"request_id"}:
        raise _bad_request("Ожидается единственное поле request_id")
    raw = payload["request_id"]
    if not isinstance(raw, str) or _ID_RE.fullmatch(raw) is None:
        raise _bad_request("request_id должен быть непустым идентификатором")
    return raw
