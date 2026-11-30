"""Config, allowlist normalization, secret parsing, and validators for Telegram."""

from __future__ import annotations

import json
import os
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal, cast

from serafima_plugin_api import ConfigError, JsonObject, ServiceError

SessionBackendName = Literal["sqlite", "redisthon", "alchemysession"]
ChatMode = Literal["urgent", "digest"]

SESSION_BACKENDS: tuple[SessionBackendName, ...] = (
    "sqlite",
    "redisthon",
    "alchemysession",
)
CHAT_MODES: tuple[ChatMode, ...] = ("urgent", "digest")

DEFAULT_SESSION_NAME = "serafima_readonly"
CREDENTIAL_INSTANCE_ID = "telegram"
CREDENTIAL_ID = "telegram.session"
CONNECTION_DB_NAME = "telegram_connection.sqlite3"
TOKEN_PREFIX = "t"

DEDICATED_SESSION_WARNING = (
    "Внимание: используйте отдельную read-only сессию Telegram исключительно "
    "для Серафимы. Не делите auth_key или файл сессии с другими Telegram-клиентами "
    "- параллельное использование одного auth_key приводит к разлогину или блокировке."
)

_ENV_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,127}\Z")
_ID_RE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._:-]{0,127}\Z")
_SESSION_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")
_NUMERIC_CHAT_RE = re.compile(r"-?[1-9][0-9]{0,20}\Z")
_USERNAME_CHAT_RE = re.compile(r"@?[A-Za-z][A-Za-z0-9_]{3,63}\Z")
_MAX_ALLOWED_CHATS = 100
_MAX_MENTION_HANDLES = 50
_MAX_API_ID = 2_147_483_647

_CONFIG_KEYS = frozenset(
    {
        "connection_dir_env",
        "api_id",
        "api_hash_env",
        "session_string_env",
        "session_backend",
        "session_name",
        "backend_dsn",
        "poll_interval_seconds",
        "mention_handles",
        "allowed_chats",
        "max_messages_per_chat",
        "digest_retention_hours",
        "max_message_chars",
    }
)


def _bad_request(message: str) -> ServiceError:
    return ServiceError("bad_request", message, {})


def normalize_chat_id(
    raw: object, *, on_error: Callable[[str], Exception] = _bad_request
) -> str:
    if isinstance(raw, bool) or raw is None:
        raise on_error("chat_id должен быть числом или @username")
    if isinstance(raw, int):
        if raw == 0:
            raise on_error("chat_id не может быть равен 0")
        text = str(raw)
        if _NUMERIC_CHAT_RE.fullmatch(text) is None:
            raise on_error("Некорректный числовой chat_id")
        return text
    if not isinstance(raw, str):
        raise on_error("chat_id должен быть числом или строкой")
    cleaned = raw.strip()
    if not cleaned or any(ord(ch) < 32 for ch in cleaned):
        raise on_error("chat_id должен быть непустой строкой без управляющих символов")
    if _NUMERIC_CHAT_RE.fullmatch(cleaned) is not None:
        return cleaned
    if _USERNAME_CHAT_RE.fullmatch(cleaned) is not None:
        handle = cleaned if cleaned.startswith("@") else f"@{cleaned}"
        return handle.lower()
    raise on_error("chat_id должен быть числовым ID или @username")


def safe_chat_key(chat_id: str) -> str:
    return chat_id.lstrip("@")


def normalize_session_backend(
    raw: object, *, on_error: Callable[[str], Exception] = _bad_request
) -> SessionBackendName:
    if not isinstance(raw, str) or raw not in SESSION_BACKENDS:
        raise on_error(
            f"session_backend должен быть одним из: {', '.join(SESSION_BACKENDS)}"
        )
    return cast(SessionBackendName, raw)


def normalize_session_name(
    raw: object, *, on_error: Callable[[str], Exception] = _bad_request
) -> str:
    if raw is None:
        return DEFAULT_SESSION_NAME
    if not isinstance(raw, str):
        raise on_error("session_name должен быть строкой")
    cleaned = raw.strip()
    if not cleaned:
        return DEFAULT_SESSION_NAME
    if _SESSION_NAME_RE.fullmatch(cleaned) is None or ".." in cleaned:
        raise on_error(
            "session_name должен содержать только буквы, цифры, '.', '_' или '-'"
        )
    return cleaned


def normalize_backend_dsn(
    raw: object, *, on_error: Callable[[str], Exception] = _bad_request
) -> str | None:
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise on_error("backend_dsn должен быть строкой")
    cleaned = raw.strip()
    if not cleaned:
        return None
    if len(cleaned) > 2048 or any(ord(ch) < 32 or ch.isspace() for ch in cleaned):
        raise on_error("Некорректный backend_dsn")
    return cleaned


def normalize_api_id(
    raw: object, *, on_error: Callable[[str], Exception] = _bad_request
) -> int | None:
    if raw is None:
        return None
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise on_error("api_id должен быть целым числом или null")
    if raw == 0:
        return None
    if not 1 <= raw <= _MAX_API_ID:
        raise on_error(f"api_id должен быть в диапазоне 1..{_MAX_API_ID}")
    return raw


def normalize_poll_interval(
    raw: object, *, on_error: Callable[[str], Exception] = _bad_request
) -> int:
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise on_error("poll_interval_seconds должен быть целым числом")
    if raw != 0 and not 30 <= raw <= 3600:
        raise on_error("poll_interval_seconds должен быть 0 или 30..3600")
    return raw


def normalize_mention_handles(
    raw: object, *, on_error: Callable[[str], Exception] = _bad_request
) -> tuple[str, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list) or len(raw) > _MAX_MENTION_HANDLES:
        raise on_error(
            f"mention_handles должен быть списком до {_MAX_MENTION_HANDLES} элементов"
        )
    seen: set[str] = set()
    result: list[str] = []
    for item in raw:
        if not isinstance(item, str):
            raise on_error("Каждый элемент mention_handles должен быть строкой")
        cleaned = item.strip()
        if not cleaned or len(cleaned) > 64 or any(ord(ch) < 32 for ch in cleaned):
            raise on_error("Некорректное значение в mention_handles")
        lowered = cleaned.lower()
        if lowered not in seen:
            seen.add(lowered)
            result.append(cleaned)
    return tuple(result)


@dataclass(frozen=True, slots=True)
class AllowedChat:
    chat_id: str
    mode: ChatMode
    title: str | None = None

    @property
    def label(self) -> str:
        return self.title or self.chat_id

    @property
    def dedupe_chat_key(self) -> str:
        return safe_chat_key(self.chat_id)

    def to_json(self) -> JsonObject:
        payload: JsonObject = {
            "chat_id": self.chat_id,
            "mode": self.mode,
        }
        if self.title is not None:
            payload["title"] = self.title
        return payload


def parse_allowed_chats(
    raw: object, *, on_error: Callable[[str], Exception] = _bad_request
) -> tuple[AllowedChat, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list) or len(raw) > _MAX_ALLOWED_CHATS:
        raise on_error(
            f"allowed_chats должен быть списком до {_MAX_ALLOWED_CHATS} чатов"
        )
    seen: set[str] = set()
    chats: list[AllowedChat] = []
    for idx, entry in enumerate(raw):
        if not isinstance(entry, dict):
            raise on_error(f"allowed_chats[{idx}] должен быть объектом")
        unknown = set(map(str, entry)) - {"chat_id", "title", "mode"}
        if unknown:
            raise on_error(
                f"allowed_chats[{idx}]: неизвестные поля: {', '.join(sorted(unknown))}"
            )
        if "chat_id" not in entry or "mode" not in entry:
            raise on_error(f"allowed_chats[{idx}] требует поля chat_id и mode")
        chat_id = normalize_chat_id(entry["chat_id"], on_error=on_error)
        if chat_id in seen:
            raise on_error(f"Дубликат chat_id в allowed_chats: {chat_id}")
        raw_mode = entry["mode"]
        if not isinstance(raw_mode, str) or raw_mode not in CHAT_MODES:
            raise on_error(
                f"allowed_chats[{idx}].mode должен быть 'urgent' или 'digest'"
            )
        raw_title = entry.get("title")
        title: str | None = None
        if raw_title is not None:
            if not isinstance(raw_title, str):
                raise on_error(f"allowed_chats[{idx}].title должен быть строкой")
            cleaned_title = raw_title.strip()
            if len(cleaned_title) > 128 or any(ord(ch) < 32 for ch in cleaned_title):
                raise on_error(f"Некорректный allowed_chats[{idx}].title")
            title = cleaned_title or None
        seen.add(chat_id)
        chats.append(
            AllowedChat(chat_id=chat_id, mode=cast(ChatMode, raw_mode), title=title)
        )
    return tuple(chats)


@dataclass(frozen=True, slots=True)
class SessionCredentials:
    api_hash: str | None = field(default=None, repr=False)
    session_string: str | None = field(default=None, repr=False)


def parse_session_secret(
    raw_secret: str | None,
    *,
    fallback_api_hash: str | None = None,
    fallback_session_string: str | None = None,
) -> SessionCredentials:
    api_hash = fallback_api_hash
    session_string = fallback_session_string
    if raw_secret is not None:
        cleaned = raw_secret.strip()
        if cleaned.startswith("{"):
            try:
                parsed = json.loads(cleaned)
            except ValueError as exc:
                raise ServiceError(
                    "bad_request",
                    "Секрет сессии Telegram содержит некорректный JSON",
                    {},
                ) from exc
            if not isinstance(parsed, dict):
                raise ServiceError(
                    "bad_request",
                    "Секрет сессии Telegram должен быть JSON-объектом или строкой",
                    {},
                )
            unknown = set(map(str, parsed)) - {"api_hash", "session_string"}
            if unknown:
                raise ServiceError(
                    "bad_request",
                    f"Неизвестные поля секрета Telegram: {', '.join(sorted(unknown))}",
                    {},
                )
            raw_hash = parsed.get("api_hash")
            if raw_hash is not None:
                if not isinstance(raw_hash, str) or not raw_hash.strip():
                    raise ServiceError(
                        "bad_request",
                        "api_hash в секрете Telegram должен быть непустой строкой",
                        {},
                    )
                api_hash = raw_hash.strip()
            raw_sess = parsed.get("session_string")
            if raw_sess is not None:
                if not isinstance(raw_sess, str) or not raw_sess.strip():
                    raise ServiceError(
                        "bad_request",
                        "session_string в секрете Telegram должен быть непустой строкой",
                        {},
                    )
                session_string = raw_sess.strip()
        elif cleaned:
            session_string = cleaned
    return SessionCredentials(api_hash=api_hash, session_string=session_string)


def encode_session_secret(*, api_hash: str | None, session_string: str | None) -> str:
    payload: dict[str, str] = {}
    if api_hash:
        payload["api_hash"] = api_hash.strip()
    if session_string:
        payload["session_string"] = session_string.strip()
    if not payload:
        raise ValueError("Нужно передать хотя бы api_hash или session_string")
    return json.dumps(payload, ensure_ascii=True, separators=(",", ":"), sort_keys=True)


@dataclass(frozen=True)
class TelegramConfig:
    connection_dir_env: str | None = None
    api_id: int | None = None
    api_hash_env: str | None = None
    session_string_env: str | None = None
    session_backend: SessionBackendName = "sqlite"
    session_name: str = DEFAULT_SESSION_NAME
    backend_dsn: str | None = None
    poll_interval_seconds: int = 0
    mention_handles: tuple[str, ...] = ()
    allowed_chats: tuple[AllowedChat, ...] = ()
    max_messages_per_chat: int = 50
    digest_retention_hours: int = 168
    max_message_chars: int = 2000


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


def parse_config(raw: object) -> TelegramConfig:
    if not isinstance(raw, dict):
        raise ConfigError("config должен быть объектом")
    unknown = set(map(str, raw)) - _CONFIG_KEYS
    if unknown:
        raise ConfigError(f"неизвестные поля config: {', '.join(sorted(unknown))}")

    defaults = TelegramConfig()
    connection_dir_env: str | None = None
    if raw.get("connection_dir_env") is not None:
        connection_dir_env = _env_name(raw["connection_dir_env"], "connection_dir_env")

    api_hash_env: str | None = None
    if raw.get("api_hash_env") is not None:
        api_hash_env = _env_name(raw["api_hash_env"], "api_hash_env")

    session_string_env: str | None = None
    if raw.get("session_string_env") is not None:
        session_string_env = _env_name(raw["session_string_env"], "session_string_env")

    api_id = normalize_api_id(raw.get("api_id"), on_error=ConfigError)
    session_backend = normalize_session_backend(
        raw.get("session_backend", defaults.session_backend), on_error=ConfigError
    )
    session_name = normalize_session_name(
        raw.get("session_name", defaults.session_name), on_error=ConfigError
    )
    backend_dsn = normalize_backend_dsn(raw.get("backend_dsn"), on_error=ConfigError)
    poll_interval_seconds = normalize_poll_interval(
        raw.get("poll_interval_seconds", defaults.poll_interval_seconds),
        on_error=ConfigError,
    )
    mention_handles = normalize_mention_handles(
        raw.get("mention_handles"), on_error=ConfigError
    )
    allowed_chats = parse_allowed_chats(raw.get("allowed_chats"), on_error=ConfigError)

    return TelegramConfig(
        connection_dir_env=connection_dir_env,
        api_id=api_id,
        api_hash_env=api_hash_env,
        session_string_env=session_string_env,
        session_backend=session_backend,
        session_name=session_name,
        backend_dsn=backend_dsn,
        poll_interval_seconds=poll_interval_seconds,
        mention_handles=mention_handles,
        allowed_chats=allowed_chats,
        max_messages_per_chat=_int_range(
            raw.get("max_messages_per_chat", defaults.max_messages_per_chat),
            "max_messages_per_chat",
            1,
            200,
        ),
        digest_retention_hours=_int_range(
            raw.get("digest_retention_hours", defaults.digest_retention_hours),
            "digest_retention_hours",
            1,
            720,
        ),
        max_message_chars=_int_range(
            raw.get("max_message_chars", defaults.max_message_chars),
            "max_message_chars",
            100,
            8000,
        ),
    )


def load_env_secret(env_name: str, *, allow_missing: bool = False) -> str | None:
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


def validate_digest_input(payload: object) -> tuple[str | None, int, int]:
    if not isinstance(payload, dict):
        raise _bad_request("input должен быть объектом")
    unknown = set(payload) - {"chat_id", "hours", "limit"}
    if unknown:
        raise _bad_request(f"неизвестные поля input: {', '.join(sorted(unknown))}")
    chat_id_raw = payload.get("chat_id")
    chat_id = (
        None
        if chat_id_raw is None
        else normalize_chat_id(chat_id_raw, on_error=_bad_request)
    )
    hours = payload.get("hours", 24)
    if isinstance(hours, bool) or not isinstance(hours, int) or not 1 <= hours <= 168:
        raise _bad_request("hours должен быть целым числом 1..168")
    limit = payload.get("limit", 30)
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
        raise _bad_request("limit должен быть целым числом 1..100")
    return chat_id, hours, limit


def validate_search_input(payload: object) -> tuple[str, str | None, int]:
    if not isinstance(payload, dict):
        raise _bad_request("input должен быть объектом")
    unknown = set(payload) - {"query", "chat_id", "limit"}
    if unknown:
        raise _bad_request(f"неизвестные поля input: {', '.join(sorted(unknown))}")
    query = payload.get("query")
    if not isinstance(query, str) or not query.strip() or len(query) > 500:
        raise _bad_request("query должен быть непустой строкой до 500 символов")
    chat_id_raw = payload.get("chat_id")
    chat_id = (
        None
        if chat_id_raw is None
        else normalize_chat_id(chat_id_raw, on_error=_bad_request)
    )
    limit = payload.get("limit", 20)
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 50:
        raise _bad_request("limit должен быть целым числом 1..50")
    return query.strip(), chat_id, limit
