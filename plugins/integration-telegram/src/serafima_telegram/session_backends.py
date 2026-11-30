"""Optional Telethon session backend factory (sqlite, redisthon, alchemysession)."""

from __future__ import annotations

import importlib
import os
import stat
from dataclasses import dataclass
from pathlib import Path

from serafima_plugin_api import ServiceError

from serafima_telegram.contracts import (
    DEFAULT_SESSION_NAME,
    SessionBackendName,
    normalize_backend_dsn,
    normalize_session_backend,
    normalize_session_name,
)


@dataclass(frozen=True, slots=True)
class SessionBackendResult:
    backend: SessionBackendName
    session_name: str
    session: object
    session_path: Path | None = None
    uses_string_session: bool = False


def ensure_private_dir(directory: Path) -> Path:
    resolved = Path(directory)
    resolved.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(resolved, 0o700)
    return resolved


def ensure_private_file(path: Path) -> Path:
    parent = ensure_private_dir(path.parent)
    descriptor = os.open(parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        opened = os.open(
            path.name,
            os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW,
            0o600,
            dir_fd=descriptor,
        )
        try:
            meta = os.fstat(opened)
            if not stat.S_ISREG(meta.st_mode) or meta.st_nlink != 1:
                raise ServiceError(
                    "unavailable",
                    "Небезопасный файл сессии Telegram (симлинк или жесткая ссылка)",
                    {},
                )
            os.fchmod(opened, 0o600)
        finally:
            os.close(opened)
    finally:
        os.close(descriptor)
    return path


def write_private_file(path: Path, content: str) -> Path:
    target = ensure_private_file(path)
    parent = target.parent
    descriptor = os.open(parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        opened = os.open(
            target.name,
            os.O_WRONLY | os.O_TRUNC | os.O_NOFOLLOW,
            0o600,
            dir_fd=descriptor,
        )
        try:
            os.fchmod(opened, 0o600)
            os.write(opened, content.encode("utf-8"))
        finally:
            os.close(opened)
    finally:
        os.close(descriptor)
    return target


def _import_telethon_sessions() -> object:
    try:
        return importlib.import_module("telethon.sessions")
    except ImportError as exc:
        raise ServiceError(
            "telegram_backend_unavailable",
            "Библиотека telethon не установлена (extra 'telethon')",
            {"backend": "sqlite", "missing_package": "telethon"},
        ) from exc


def _create_sqlite_backend(
    *,
    session_name: str,
    state_dir: Path | None,
    session_string: str | None,
) -> SessionBackendResult:
    sessions_mod = _import_telethon_sessions()
    if session_string is not None and session_string.strip():
        string_cls = getattr(sessions_mod, "StringSession", None)
        if string_cls is None:
            raise ServiceError(
                "telegram_backend_unavailable",
                "telethon.sessions.StringSession недоступен",
                {"backend": "sqlite"},
            )
        return SessionBackendResult(
            backend="sqlite",
            session_name=session_name,
            session=string_cls(session_string.strip()),
            session_path=None,
            uses_string_session=True,
        )

    if state_dir is None:
        raise ServiceError(
            "bad_request",
            "Для локального sqlite backend требуется state_dir или session_string",
            {"backend": "sqlite"},
        )
    sqlite_cls = getattr(sessions_mod, "SQLiteSession", None)
    if sqlite_cls is None:
        raise ServiceError(
            "telegram_backend_unavailable",
            "telethon.sessions.SQLiteSession недоступен",
            {"backend": "sqlite"},
        )
    session_file = ensure_private_file(Path(state_dir) / f"{session_name}.session")
    session_obj = sqlite_cls(str(session_file))
    ensure_private_file(session_file)
    return SessionBackendResult(
        backend="sqlite",
        session_name=session_name,
        session=session_obj,
        session_path=session_file,
        uses_string_session=False,
    )


def _create_redisthon_backend(
    *, session_name: str, redis_url: str | None
) -> SessionBackendResult:
    if not redis_url:
        raise ServiceError(
            "bad_request",
            "Для backend redisthon требуется backend_dsn (redis_url)",
            {"backend": "redisthon"},
        )
    try:
        redisthon_mod = importlib.import_module("redisthon")
    except ImportError as exc:
        raise ServiceError(
            "telegram_backend_unavailable",
            "Библиотека redisthon не установлена (extra 'redis')",
            {"backend": "redisthon", "missing_package": "redisthon"},
        ) from exc

    from_url = getattr(redisthon_mod, "from_url", None)
    if callable(from_url):
        session_obj = from_url(session_name, redis_url)
    else:
        redis_session_cls = getattr(redisthon_mod, "RedisSession", None)
        if redis_session_cls is None:
            raise ServiceError(
                "telegram_backend_unavailable",
                "redisthon.RedisSession недоступен",
                {"backend": "redisthon"},
            )
        redis_conn: object = redis_url
        try:
            redis_mod = importlib.import_module("redis")
        except ImportError:
            redis_mod = None
        if redis_mod is not None:
            redis_from_url = getattr(redis_mod, "from_url", None)
            if callable(redis_from_url):
                redis_conn = redis_from_url(redis_url)
        session_obj = redis_session_cls(session_name, redis_conn)

    return SessionBackendResult(
        backend="redisthon",
        session_name=session_name,
        session=session_obj,
        session_path=None,
        uses_string_session=False,
    )


def _create_alchemysession_backend(
    *, session_name: str, db_url: str | None
) -> SessionBackendResult:
    if not db_url:
        raise ServiceError(
            "bad_request",
            "Для backend alchemysession требуется backend_dsn (db_url)",
            {"backend": "alchemysession"},
        )
    try:
        alchemy_mod = importlib.import_module("alchemysession")
    except ImportError as exc:
        raise ServiceError(
            "telegram_backend_unavailable",
            "Библиотека telethon-session-sqlalchemy (alchemysession) не установлена (extra 'sqlalchemy')",
            {
                "backend": "alchemysession",
                "missing_package": "telethon-session-sqlalchemy",
            },
        ) from exc

    container_cls = getattr(alchemy_mod, "AlchemySessionContainer", None)
    if container_cls is None:
        raise ServiceError(
            "telegram_backend_unavailable",
            "alchemysession.AlchemySessionContainer недоступен",
            {"backend": "alchemysession"},
        )
    container = container_cls(db_url)
    session_obj = container.new_session(session_name)
    return SessionBackendResult(
        backend="alchemysession",
        session_name=session_name,
        session=session_obj,
        session_path=None,
        uses_string_session=False,
    )


def create_session_backend(
    backend: str = "sqlite",
    *,
    session_name: str = DEFAULT_SESSION_NAME,
    state_dir: Path | None = None,
    session_string: str | None = None,
    backend_dsn: str | None = None,
    redis_url: str | None = None,
    db_url: str | None = None,
) -> SessionBackendResult:
    normalized_backend = normalize_session_backend(backend)
    normalized_name = normalize_session_name(session_name)
    effective_dsn = normalize_backend_dsn(backend_dsn or redis_url or db_url)

    if normalized_backend == "sqlite":
        return _create_sqlite_backend(
            session_name=normalized_name,
            state_dir=state_dir,
            session_string=session_string,
        )
    if normalized_backend == "redisthon":
        return _create_redisthon_backend(
            session_name=normalized_name,
            redis_url=effective_dsn,
        )
    return _create_alchemysession_backend(
        session_name=normalized_name,
        db_url=effective_dsn,
    )
