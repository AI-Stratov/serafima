"""Strict read-only Telegram userbot client built on lazy-imported Telethon."""

from __future__ import annotations

import importlib
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from serafima_plugin_api import JsonObject, ServiceError

from serafima_telegram.contracts import (
    DEFAULT_SESSION_NAME,
    SessionBackendName,
    normalize_chat_id,
)
from serafima_telegram.session_backends import create_session_backend


@dataclass(frozen=True, slots=True)
class TelegramMessage:
    chat_id: str
    message_id: int
    text: str
    occurred_at_ms: int
    sender_name: str = ""
    sender_handle: str | None = None
    chat_title: str | None = None
    chat_username: str | None = None
    mentioned: bool = False
    message_url: str | None = None
    private_incoming: bool = False
    outgoing: bool = False


@runtime_checkable
class TelegramReadOnlyReader(Protocol):
    """Read-only transport interface; intentionally exposes zero write operations."""

    def configure_runtime(
        self,
        *,
        api_id: int | None,
        api_hash: str | None,
        session_backend: SessionBackendName,
        session_name: str,
        session_string: str | None,
        backend_dsn: str | None,
        state_dir: Path | None,
    ) -> None:
        """Apply runtime credentials and session backend configuration."""
        ...

    async def open(self) -> None:
        """Prepare the read-only client."""
        ...

    async def close(self) -> None:
        """Disconnect and release resources."""
        ...

    async def check_connection(self) -> JsonObject:
        """Verify session authorization without mutating remote state."""
        ...

    async def fetch_messages(
        self, chat_id: str, *, min_id: int = 0, limit: int = 50
    ) -> list[TelegramMessage]:
        """Read recent messages from a single allowed chat."""
        ...

    async def search_chat_messages(
        self, chat_id: str, query: str, *, limit: int = 20
    ) -> list[TelegramMessage]:
        """Search messages inside a single allowed chat."""
        ...


def _to_epoch_ms(raw_date: object) -> int:
    if isinstance(raw_date, datetime):
        dt = (
            raw_date.replace(tzinfo=UTC)
            if raw_date.tzinfo is None
            else raw_date.astimezone(UTC)
        )
        return max(0, int(dt.timestamp() * 1000))
    return int(datetime.now(UTC).timestamp() * 1000)


def _entity_target(chat_id: str) -> int | str:
    if chat_id.startswith("@"):
        return chat_id
    try:
        return int(chat_id)
    except ValueError:
        return chat_id


def _build_message_url(
    *, chat_id: str, chat_username: str | None, message_id: int
) -> str | None:
    if chat_username:
        clean_user = chat_username.lstrip("@").strip()
        if clean_user:
            return f"https://t.me/{clean_user}/{message_id}"
    if chat_id.startswith("-100") and len(chat_id) > 4:
        return f"https://t.me/c/{chat_id[4:]}/{message_id}"
    return None


def _extract_sender(msg: Any) -> tuple[str, str | None]:
    sender = getattr(msg, "sender", None)
    if sender is None:
        sender_id = getattr(msg, "sender_id", None)
        return (f"user:{sender_id}" if sender_id is not None else "unknown"), None
    username = getattr(sender, "username", None)
    handle = (
        f"@{username.lstrip('@')}"
        if isinstance(username, str) and username.strip()
        else None
    )
    first = str(getattr(sender, "first_name", "") or "").strip()
    last = str(getattr(sender, "last_name", "") or "").strip()
    title = str(getattr(sender, "title", "") or "").strip()
    full_name = " ".join(part for part in (first, last) if part) or title
    if full_name:
        return full_name, handle
    if handle:
        return handle, handle
    sender_id = getattr(sender, "id", None)
    return (f"user:{sender_id}" if sender_id is not None else "unknown"), None


def _convert_telethon_message(
    msg: Any,
    *,
    fallback_chat_id: str,
    chat_title: str | None,
    chat_username: str | None,
) -> TelegramMessage | None:
    raw_text = getattr(msg, "message", None)
    if raw_text is None:
        raw_text = getattr(msg, "raw_text", None)
    if not isinstance(raw_text, str) or not raw_text.strip():
        return None
    msg_id = getattr(msg, "id", None)
    if isinstance(msg_id, bool) or not isinstance(msg_id, int) or msg_id <= 0:
        return None
    raw_chat_id = getattr(msg, "chat_id", None)
    chat_id_str = (
        str(raw_chat_id)
        if isinstance(raw_chat_id, int)
        and not isinstance(raw_chat_id, bool)
        and raw_chat_id != 0
        else fallback_chat_id
    )
    sender_name, sender_handle = _extract_sender(msg)
    mentioned = bool(getattr(msg, "mentioned", False))
    occurred_ms = _to_epoch_ms(getattr(msg, "date", None))
    url = _build_message_url(
        chat_id=chat_id_str, chat_username=chat_username, message_id=msg_id
    )
    return TelegramMessage(
        chat_id=chat_id_str,
        message_id=msg_id,
        text=raw_text,
        occurred_at_ms=occurred_ms,
        sender_name=sender_name,
        sender_handle=sender_handle,
        chat_title=chat_title,
        chat_username=chat_username,
        mentioned=mentioned,
        message_url=url,
        private_incoming=bool(getattr(msg, "is_private", False))
        and not bool(getattr(msg, "out", False)),
        outgoing=bool(getattr(msg, "out", False)),
    )


class TelethonReadOnlyClient:
    """Lazy-imported, strictly read-only Telethon userbot reader."""

    def __init__(self) -> None:
        self._api_id: int | None = None
        self._api_hash: str | None = None
        self._session_backend: SessionBackendName = "sqlite"
        self._session_name: str = DEFAULT_SESSION_NAME
        self._session_string: str | None = None
        self._backend_dsn: str | None = None
        self._state_dir: Path | None = None
        self._client: Any = None
        self._active_signature: tuple[object, ...] | None = None

    def configure_runtime(
        self,
        *,
        api_id: int | None,
        api_hash: str | None,
        session_backend: SessionBackendName,
        session_name: str,
        session_string: str | None,
        backend_dsn: str | None,
        state_dir: Path | None,
    ) -> None:
        self._api_id = api_id
        self._api_hash = api_hash
        self._session_backend = session_backend
        self._session_name = session_name
        self._session_string = session_string
        self._backend_dsn = backend_dsn
        self._state_dir = state_dir

    def _signature(self) -> tuple[object, ...]:
        return (
            self._api_id,
            self._api_hash,
            self._session_backend,
            self._session_name,
            self._session_string,
            self._backend_dsn,
            str(self._state_dir) if self._state_dir is not None else None,
        )

    async def open(self) -> None:
        pass

    async def close(self) -> None:
        client = self._client
        self._client = None
        self._active_signature = None
        if client is not None:
            try:
                await client.disconnect()
            except Exception:
                pass

    async def _ensure_connected(self) -> Any:
        if self._api_id is None or not self._api_hash:
            raise ServiceError(
                "telegram_not_configured",
                "Не заданы api_id или api_hash Telegram",
                {},
            )
        if self._session_backend == "sqlite" and not (
            self._session_string or self._state_dir
        ):
            raise ServiceError(
                "telegram_not_configured",
                "Не задана сессия Telegram",
                {},
            )
        sig = self._signature()
        if self._client is not None and self._active_signature == sig:
            return self._client

        await self.close()
        try:
            telethon_mod = importlib.import_module("telethon")
        except ImportError as exc:
            raise ServiceError(
                "telegram_backend_unavailable",
                "Библиотека telethon не установлена (extra 'telethon')",
                {"missing_package": "telethon"},
            ) from exc
        client_cls = getattr(telethon_mod, "TelegramClient", None)
        if client_cls is None:
            raise ServiceError(
                "telegram_backend_unavailable",
                "telethon.TelegramClient недоступен",
                {},
            )

        backend_res = create_session_backend(
            self._session_backend,
            session_name=self._session_name,
            state_dir=self._state_dir,
            session_string=self._session_string,
            backend_dsn=self._backend_dsn,
        )
        client = client_cls(backend_res.session, self._api_id, self._api_hash)
        try:
            await client.connect()
            authorized = await client.is_user_authorized()
        except ServiceError:
            await client.disconnect()
            raise
        except Exception as exc:
            try:
                await client.disconnect()
            except Exception:
                pass
            raise ServiceError(
                "telegram_unavailable",
                f"Не удалось подключиться к Telegram: {exc}",
                {},
            ) from exc

        if not authorized:
            try:
                await client.disconnect()
            except Exception:
                pass
            raise ServiceError(
                "telegram_auth_failed",
                "Сессия Telegram не авторизована; выполните serafima-telegram-login",
                {},
            )

        self._client = client
        self._active_signature = sig
        return client

    async def check_connection(self) -> JsonObject:
        client = await self._ensure_connected()
        me = await client.get_me()
        username = getattr(me, "username", None)
        first_name = str(getattr(me, "first_name", "") or "").strip()
        user_id = getattr(me, "id", None)
        return {
            "ok": True,
            "read_only": True,
            "session_backend": self._session_backend,
            "session_name": self._session_name,
            "account": {
                "id": user_id if isinstance(user_id, int) else None,
                "username": (
                    f"@{username}" if isinstance(username, str) and username else None
                ),
                "first_name": first_name or None,
            },
        }

    async def fetch_messages(
        self, chat_id: str, *, min_id: int = 0, limit: int = 50
    ) -> list[TelegramMessage]:
        normalized = normalize_chat_id(chat_id)
        client = await self._ensure_connected()
        entity = await client.get_entity(_entity_target(normalized))
        chat_title = str(
            getattr(entity, "title", None)
            or getattr(entity, "first_name", None)
            or normalized
        ).strip()
        raw_user = getattr(entity, "username", None)
        chat_username = (
            f"@{raw_user.lstrip('@').lower()}"
            if isinstance(raw_user, str) and raw_user.strip()
            else None
        )
        items: list[TelegramMessage] = []
        async for msg in client.iter_messages(
            entity, min_id=min_id, limit=limit, reverse=min_id > 0
        ):
            converted = _convert_telethon_message(
                msg,
                fallback_chat_id=normalized,
                chat_title=chat_title,
                chat_username=chat_username,
            )
            if converted is not None:
                items.append(converted)
        items.sort(key=lambda item: item.message_id)
        return items

    async def search_chat_messages(
        self, chat_id: str, query: str, *, limit: int = 20
    ) -> list[TelegramMessage]:
        normalized = normalize_chat_id(chat_id)
        client = await self._ensure_connected()
        entity = await client.get_entity(_entity_target(normalized))
        chat_title = str(
            getattr(entity, "title", None)
            or getattr(entity, "first_name", None)
            or normalized
        ).strip()
        raw_user = getattr(entity, "username", None)
        chat_username = (
            f"@{raw_user.lstrip('@').lower()}"
            if isinstance(raw_user, str) and raw_user.strip()
            else None
        )
        items: list[TelegramMessage] = []
        async for msg in client.iter_messages(entity, search=query, limit=limit):
            converted = _convert_telethon_message(
                msg,
                fallback_chat_id=normalized,
                chat_title=chat_title,
                chat_username=chat_username,
            )
            if converted is not None:
                items.append(converted)
        return items
