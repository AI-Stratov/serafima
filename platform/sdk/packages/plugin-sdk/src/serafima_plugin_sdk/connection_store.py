"""Protected 0700/0600 SQLite connection and credential stores for plugins."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import stat
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import cast
from urllib.parse import urlsplit

from serafima_plugin_api import ConfigError, JsonObject, ServiceError, canonical_json

ENV_NAME_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,127}\Z")
LOOPBACK_HTTP_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
MAX_TOKEN_BYTES = 16_384
MAX_REQUEST_ID_CHARS = 128
_SIDECAR_SUFFIXES = ("-wal", "-shm", "-journal")


def resolve_connection_directory(
    name: object,
    environ: Mapping[str, str] | None = None,
    *,
    label: str = "подключения",
) -> Path:
    if not isinstance(name, str) or ENV_NAME_RE.fullmatch(name) is None:
        raise ConfigError("connection_dir_env должен быть именем переменной окружения")
    value = (os.environ if environ is None else environ).get(name)
    if not isinstance(value, str) or not value.startswith("/") or "\x00" in value:
        raise ConfigError(f"Каталог {label} не задан абсолютным путём")
    return Path(value)


def normalize_http_url(
    raw: object,
    *,
    label: str = "base_url",
    allow_loopback_http: bool = True,
    allow_empty: bool = True,
    max_length: int = 2048,
    on_error: Callable[[str], Exception],
) -> str | None:
    if raw is None:
        if allow_empty:
            return None
        raise on_error(f"{label} должен быть непустой строкой")
    if not isinstance(raw, str):
        raise on_error(f"{label} должен быть строкой")
    cleaned = raw.strip().rstrip("/") if allow_empty else raw.rstrip("/")
    if not cleaned:
        if allow_empty:
            return None
        raise on_error(f"{label} должен быть непустой строкой")
    if len(cleaned) > max_length or any(
        char.isspace() or ord(char) < 32 for char in cleaned
    ):
        raise on_error(f"Некорректный адрес {label}")
    try:
        parts = urlsplit(cleaned)
        port = parts.port
    except ValueError as exc:
        raise on_error(f"Некорректный адрес {label}") from exc
    allowed_schemes = ("http", "https") if allow_loopback_http else ("https",)
    if (
        parts.scheme not in allowed_schemes
        or not parts.hostname
        or port == 0
        or parts.username is not None
        or parts.password is not None
        or parts.query
        or parts.fragment
        or any(part in {".", ".."} for part in parts.path.split("/"))
    ):
        raise on_error(f"{label} должен быть http(s) URL без userinfo и query")
    if parts.scheme == "http" and parts.hostname.lower() not in LOOPBACK_HTTP_HOSTS:
        raise on_error(
            f"Удалённый адрес {label} должен использовать HTTPS"
            " (HTTP допустим только для localhost)"
        )
    return cleaned


def normalize_ca_file(
    raw: object, *, on_error: Callable[[str], Exception]
) -> str | None:
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise on_error("ca_file должен быть строкой")
    cleaned = raw.strip()
    if not cleaned:
        return None
    if "\x00" in cleaned or len(cleaned) > 1024:
        raise on_error("Некорректный путь к CA-файлу")
    return cleaned


def request_fingerprint(operation: str, payload: JsonObject) -> str:
    return hashlib.sha256(
        canonical_json({"operation": operation, "input": payload}).encode("utf-8")
    ).hexdigest()


class ProtectedConnectionStore:
    _bump_user_version: bool = True

    def __init__(
        self,
        directory: Path,
        filename: str,
        *,
        unavailable_message: str,
        bad_request_message: str,
    ) -> None:
        self._directory = Path(directory)
        self._filename = filename
        self._path = self._directory / filename
        self._unavailable_message = unavailable_message
        self._bad_request_message = bad_request_message

    def _bad_request(self, message: str | None = None) -> ServiceError:
        return ServiceError("bad_request", message or self._bad_request_message, {})

    def _prepare_file(self) -> None:
        self._directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        descriptor = os.open(
            self._directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        )
        try:
            uid = os.getuid()
            dir_meta = os.fstat(descriptor)
            if dir_meta.st_uid != uid or stat.S_IMODE(dir_meta.st_mode) != 0o700:
                raise OSError(self._unavailable_message)
            opened = os.open(
                self._filename,
                os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW,
                0o600,
                dir_fd=descriptor,
            )
            try:
                file_meta = os.fstat(opened)
                if (
                    not stat.S_ISREG(file_meta.st_mode)
                    or file_meta.st_uid != uid
                    or stat.S_IMODE(file_meta.st_mode) != 0o600
                    or file_meta.st_nlink != 1
                ):
                    raise OSError(self._unavailable_message)
            finally:
                os.close(opened)
            for suffix in _SIDECAR_SUFFIXES:
                try:
                    side_meta = os.stat(
                        f"{self._filename}{suffix}",
                        dir_fd=descriptor,
                        follow_symlinks=False,
                    )
                except FileNotFoundError:
                    continue
                if (
                    not stat.S_ISREG(side_meta.st_mode)
                    or side_meta.st_uid != uid
                    or stat.S_IMODE(side_meta.st_mode) != 0o600
                    or side_meta.st_nlink != 1
                ):
                    raise OSError(self._unavailable_message)
        finally:
            os.close(descriptor)

    def _create(self, connection: sqlite3.Connection) -> None:
        raise NotImplementedError

    @contextmanager
    def _database(self) -> Iterator[sqlite3.Connection]:
        connection: sqlite3.Connection | None = None
        try:
            self._prepare_file()
            connection = sqlite3.connect(
                self._path.as_uri() + "?mode=rw",
                uri=True,
                timeout=5.0,
                isolation_level=None,
            )
            connection.execute("PRAGMA busy_timeout = 5000")
            version = connection.execute("PRAGMA user_version").fetchone()[0]
            if version not in (0, 1):
                raise sqlite3.DatabaseError("unsupported connection store version")
            connection.execute("PRAGMA journal_mode = WAL")
            connection.execute("PRAGMA synchronous = FULL")
            connection.execute("PRAGMA secure_delete = ON")
            if version == 0:
                connection.execute("BEGIN IMMEDIATE")
                if connection.execute("PRAGMA user_version").fetchone()[0] == 0:
                    self._create(connection)
                    if self._bump_user_version:
                        connection.execute("PRAGMA user_version = 1")
                connection.execute("COMMIT")
            yield connection
        except (OSError, ValueError, sqlite3.Error) as exc:
            raise ServiceError("unavailable", self._unavailable_message, {}) from exc
        finally:
            if connection is not None:
                connection.close()

    @staticmethod
    def _saved(
        connection: sqlite3.Connection, scope: str, request_id: str, fingerprint: str
    ) -> JsonObject | None:
        row = connection.execute(
            "SELECT fingerprint, receipt FROM requests WHERE scope = ? AND request_id = ?",
            (scope, request_id),
        ).fetchone()
        if row is None:
            return None
        if row[0] != fingerprint:
            raise ServiceError(
                "request_id_conflict", "Запрос уже использован с другими данными", {}
            )
        return cast(JsonObject, json.loads(row[1]))

    @staticmethod
    def _remember(
        connection: sqlite3.Connection,
        scope: str,
        request_id: str,
        fingerprint: str,
        receipt: JsonObject,
    ) -> None:
        connection.execute(
            "INSERT INTO requests VALUES (?, ?, ?, ?)",
            (scope, request_id, fingerprint, canonical_json(receipt)),
        )

    def _validate_request_id(self, request_id: object) -> str:
        if (
            not isinstance(request_id, str)
            or not 1 <= len(request_id) <= MAX_REQUEST_ID_CHARS
        ):
            raise self._bad_request()
        return request_id

    def _validate_revision(self, value: object, prefix: str) -> str:
        if (
            not isinstance(value, str)
            or re.fullmatch(re.escape(prefix) + r"[1-9][0-9]{0,12}\Z", value) is None
        ):
            raise self._bad_request()
        return value

    def _request_status(self, scope: str, request_id: object) -> JsonObject:
        valid_id = self._validate_request_id(request_id)
        with self._database() as connection:
            row = connection.execute(
                "SELECT receipt FROM requests WHERE scope = ? AND request_id = ?",
                (scope, valid_id),
            ).fetchone()
            if row is None:
                return {"status": "not_recorded"}
            return {"status": "done", "receipt": cast(JsonObject, json.loads(row[0]))}


class ProtectedTokenConnectionStore(ProtectedConnectionStore):
    def __init__(
        self,
        directory: Path,
        filename: str,
        *,
        token_prefix: str,
        unavailable_message: str,
        bad_request_message: str,
        invalid_token_message: str,
        stale_token_message: str,
    ) -> None:
        super().__init__(
            directory,
            filename,
            unavailable_message=unavailable_message,
            bad_request_message=bad_request_message,
        )
        self._token_prefix = token_prefix
        self._invalid_token_message = invalid_token_message
        self._stale_token_message = stale_token_message

    @staticmethod
    def _create_token_and_requests_tables(connection: sqlite3.Connection) -> None:
        connection.execute(
            "CREATE TABLE IF NOT EXISTS connection ("
            "id INTEGER PRIMARY KEY CHECK (id = 1), token TEXT, revision INTEGER NOT NULL)"
        )
        connection.execute("INSERT OR IGNORE INTO connection VALUES (1, NULL, 1)")
        connection.execute(
            "CREATE TABLE IF NOT EXISTS requests ("
            "scope TEXT NOT NULL, request_id TEXT NOT NULL,"
            " fingerprint TEXT NOT NULL, receipt TEXT NOT NULL,"
            " PRIMARY KEY (scope, request_id))"
        )

    @staticmethod
    def _token_row(connection: sqlite3.Connection) -> tuple[str | None, int]:
        row = connection.execute(
            "SELECT token, revision FROM connection WHERE id = 1"
        ).fetchone()
        if (
            row is None
            or not isinstance(row[1], int)
            or row[1] < 1
            or (row[0] is not None and not isinstance(row[0], str))
        ):
            raise sqlite3.DatabaseError("invalid connection token state")
        return cast(tuple[str | None, int], tuple(row))

    def mutate_token(
        self,
        *,
        instance_id: str,
        capability_sha256: str,
        request_id: str,
        expected_revision: str,
        operation: str,
        secret: str | None,
    ) -> JsonObject:
        valid_id = self._validate_request_id(request_id)
        self._validate_revision(expected_revision, self._token_prefix)
        if operation not in ("replace", "remove"):
            raise self._bad_request()
        if operation == "replace":
            if not isinstance(secret, str):
                raise self._bad_request(self._invalid_token_message)
            try:
                encoded_secret = secret.encode("utf-8")
            except UnicodeEncodeError as exc:
                raise self._bad_request(self._invalid_token_message) from exc
            if (
                not 1 <= len(encoded_secret) <= MAX_TOKEN_BYTES
                or secret.strip() != secret
                or "\n" in secret
                or "\r" in secret
            ):
                raise self._bad_request(self._invalid_token_message)
            new_token: str | None = secret
            secret_digest: str | None = hashlib.sha256(encoded_secret).hexdigest()
        else:
            if secret is not None:
                raise self._bad_request()
            new_token = None
            secret_digest = None
        mark = request_fingerprint(
            "token",
            {
                "instance_id": instance_id,
                "capability_sha256": capability_sha256,
                "expected_revision": expected_revision,
                "operation": operation,
                "secret_sha256": secret_digest,
            },
        )
        with self._database() as connection:
            connection.execute("BEGIN IMMEDIATE")
            saved = self._saved(connection, "token", valid_id, mark)
            if saved is not None:
                connection.execute("COMMIT")
                return saved
            current_token, current_rev = self._token_row(connection)
            current_tag = f"{self._token_prefix}{current_rev}"
            if expected_revision != current_tag:
                raise ServiceError(
                    "stale_revision",
                    self._stale_token_message,
                    {"current_resource_revision": current_tag},
                )
            changed = new_token != current_token
            next_rev = current_rev + int(changed)
            if changed:
                connection.execute(
                    "UPDATE connection SET token = ?, revision = ? WHERE id = 1",
                    (new_token, next_rev),
                )
            receipt: JsonObject = {
                "instance_id": instance_id,
                "capability_sha256": capability_sha256,
                "request_id": valid_id,
                "operation": operation,
                "resource_revision": f"{self._token_prefix}{next_rev}",
                "configured": new_token is not None,
                "changed": changed,
            }
            self._remember(connection, "token", valid_id, mark, receipt)
            connection.execute("COMMIT")
            return receipt

    def token_receipt(self, request_id: str) -> JsonObject | None:
        valid_id = self._validate_request_id(request_id)
        with self._database() as connection:
            row = connection.execute(
                "SELECT receipt FROM requests WHERE scope = 'token' AND request_id = ?",
                (valid_id,),
            ).fetchone()
            return None if row is None else cast(JsonObject, json.loads(row[0]))

    def settings_request(self, request_id: object) -> JsonObject:
        return self._request_status("settings", request_id)


class TokenOnlyConnectionStore(ProtectedTokenConnectionStore):
    _bump_user_version = False

    def _create(self, connection: sqlite3.Connection) -> None:
        self._create_token_and_requests_tables(connection)


class ProtectedUrlTokenConnectionStore(ProtectedConnectionStore):
    def __init__(
        self,
        directory: Path,
        filename: str = "connection.sqlite3",
        *,
        revision_prefix: str = "g",
        url_label: str = "сервера",
        unavailable_message: str = "Хранилище подключения недоступно",
        bad_request_message: str = "Некорректные данные подключения",
    ) -> None:
        super().__init__(
            directory,
            filename,
            unavailable_message=unavailable_message,
            bad_request_message=bad_request_message,
        )
        self._revision_prefix = revision_prefix
        self._url_label = url_label

    def _exact(self, value: object, keys: set[str]) -> JsonObject:
        if not isinstance(value, dict) or set(value) != keys:
            raise self._bad_request()
        return cast(JsonObject, value)

    def _normalize_endpoint_url(self, value: object) -> str:
        normalized = normalize_http_url(
            value,
            label=self._url_label,
            allow_loopback_http=False,
            allow_empty=False,
            max_length=8192,
            on_error=lambda _msg: self._bad_request(),
        )
        assert normalized is not None
        return normalized

    def _normalize_ascii_token(self, value: object) -> str:
        if not isinstance(value, str) or not 1 <= len(value) <= MAX_TOKEN_BYTES:
            raise self._bad_request()
        if any(ord(char) < 33 or ord(char) > 126 for char in value):
            raise self._bad_request()
        return value

    @staticmethod
    def _create_url_token_and_requests_tables(connection: sqlite3.Connection) -> None:
        connection.execute(
            "CREATE TABLE IF NOT EXISTS connection ("
            "id INTEGER PRIMARY KEY CHECK (id = 1), base_url TEXT, token TEXT,"
            " revision INTEGER NOT NULL)"
        )
        connection.execute("INSERT OR IGNORE INTO connection VALUES (1, NULL, NULL, 1)")
        connection.execute(
            "CREATE TABLE IF NOT EXISTS requests ("
            "scope TEXT NOT NULL, request_id TEXT NOT NULL,"
            " fingerprint TEXT NOT NULL, receipt TEXT NOT NULL,"
            " PRIMARY KEY (scope, request_id))"
        )

    @staticmethod
    def _connection(
        connection: sqlite3.Connection,
    ) -> tuple[str | None, str | None, int]:
        row = connection.execute(
            "SELECT base_url, token, revision FROM connection WHERE id = 1"
        ).fetchone()
        if (
            row is None
            or not isinstance(row[2], int)
            or row[2] < 1
            or (row[0] is None) != (row[1] is None)
            or (
                row[0] is not None
                and (not isinstance(row[0], str) or not isinstance(row[1], str))
            )
        ):
            raise sqlite3.DatabaseError("invalid connection state")
        return cast(tuple[str | None, str | None, int], tuple(row))

    def _public(
        self, base_url: str | None, token: str | None, revision: int
    ) -> JsonObject:
        return {
            "resource_revision": f"{self._revision_prefix}{revision}",
            "configured": token is not None,
            "instance_url": base_url,
        }

    def status(self) -> JsonObject:
        with self._database() as connection:
            return self._public(*self._connection(connection))

    def replace(self, payload: JsonObject) -> JsonObject:
        value = self._exact(
            payload, {"request_id", "expected_resource_revision", "base_url", "token"}
        )
        return self._change(
            value,
            self._normalize_endpoint_url(value["base_url"]),
            self._normalize_ascii_token(value["token"]),
            "replace",
        )

    def remove(self, payload: JsonObject) -> JsonObject:
        value = self._exact(payload, {"request_id", "expected_resource_revision"})
        return self._change(value, None, None, "remove")

    def _change(
        self,
        payload: JsonObject,
        base_url: str | None,
        token: str | None,
        operation: str,
    ) -> JsonObject:
        request_id = self._validate_request_id(payload["request_id"])
        expected = self._validate_revision(
            payload["expected_resource_revision"], self._revision_prefix
        )
        mark = request_fingerprint(operation, payload)
        with self._database() as connection:
            connection.execute("BEGIN IMMEDIATE")
            saved = self._saved(connection, "connection", request_id, mark)
            if saved is not None:
                connection.execute("COMMIT")
                return saved
            before_url, before_token, before_revision = self._connection(connection)
            current_tag = f"{self._revision_prefix}{before_revision}"
            if expected != current_tag:
                raise ServiceError(
                    "stale_revision",
                    "Подключение уже изменилось",
                    {"current_resource_revision": current_tag},
                )
            changed = (base_url, token) != (before_url, before_token)
            revision = before_revision + int(changed)
            if changed:
                connection.execute(
                    "UPDATE connection SET base_url = ?, token = ?, revision = ? WHERE id = 1",
                    (base_url, token, revision),
                )
            receipt = {
                **self._public(base_url, token, revision),
                "request_id": request_id,
                "changed": changed,
            }
            self._remember(connection, "connection", request_id, mark, receipt)
            connection.execute("COMMIT")
            return receipt

    def connection_request(self, request_id: object) -> JsonObject:
        return self._request_status("connection", request_id)


class UrlTokenOnlyConnectionStore(ProtectedUrlTokenConnectionStore):
    _bump_user_version = False

    def _create(self, connection: sqlite3.Connection) -> None:
        self._create_url_token_and_requests_tables(connection)
