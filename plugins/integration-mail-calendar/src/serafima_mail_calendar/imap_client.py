"""Strictly read-only IMAP client using stdlib imaplib (EXAMINE + BODY.PEEK only)."""

from __future__ import annotations

import asyncio
import email
import email.policy
import email.utils
import hashlib
import imaplib
import json
import re
import ssl
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC
from email.header import decode_header
from email.message import EmailMessage
from email.parser import BytesParser
from html.parser import HTMLParser
from typing import Any, Protocol, cast

from serafima_plugin_api import JsonObject, JsonValue, ServiceError

from serafima_mail_calendar.contracts import MailCalendarConfig

_UID_TOKEN_RE = re.compile(rb"UID\s+(\d+)", re.IGNORECASE)
_FLAGS_RE = re.compile(rb"FLAGS\s+\(([^)]*)\)", re.IGNORECASE)
_NON_PEEK_BODY_RE = re.compile(r"\b(?:RFC822|BODY(?!\.PEEK)\[)", re.IGNORECASE)

_HEADER_FETCH_SPEC = (
    "(FLAGS BODY.PEEK[HEADER.FIELDS (FROM TO SUBJECT DATE MESSAGE-ID)])"
)
_FULL_FETCH_SPEC = "(FLAGS BODY.PEEK[])"


class _HtmlTextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._parts: list[str] = []
        self._skip = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lower = tag.lower()
        if lower in ("script", "style"):
            self._skip = True
        elif lower in ("br", "p", "div", "li", "tr"):
            self._parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in ("script", "style"):
            self._skip = False

    def handle_data(self, data: str) -> None:
        if not self._skip and data:
            self._parts.append(data)

    def text(self) -> str:
        return "".join(self._parts)


def _html_to_text(raw_html: str) -> str:
    parser = _HtmlTextExtractor()
    parser.feed(raw_html)
    parser.close()
    lines = [line.strip() for line in parser.text().splitlines()]
    return "\n".join(line for line in lines if line)


def _decode_mime_header(raw: object) -> str:
    if raw is None:
        return ""
    text = str(raw)
    parts: list[str] = []
    for chunk, charset in decode_header(text):
        if isinstance(chunk, bytes):
            encoding = charset or "utf-8"
            try:
                parts.append(chunk.decode(encoding, errors="replace"))
            except LookupError:
                parts.append(chunk.decode("utf-8", errors="replace"))
        else:
            parts.append(chunk)
    return "".join(parts).strip()


def _parse_email_date(raw: str) -> str:
    if not raw.strip():
        return ""
    try:
        dt = email.utils.parsedate_to_datetime(raw)
    except (TypeError, ValueError):
        return raw.strip()
    if dt is None:
        return raw.strip()
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _extract_email_address(raw_from: str) -> str:
    _, addr = email.utils.parseaddr(raw_from)
    return addr.strip().lower()


def _parse_flags(meta: bytes) -> tuple[str, ...]:
    match = _FLAGS_RE.search(meta)
    if match is None:
        return ()
    raw = match.group(1).decode("ascii", errors="ignore").strip()
    if not raw:
        return ()
    return tuple(token for token in raw.split() if token)


def _assert_readonly_fetch_spec(spec: str) -> str:
    if _NON_PEEK_BODY_RE.search(spec) is not None or "BODY.PEEK[" not in spec.upper():
        raise ServiceError(
            "imap_read_only_violation",
            "Запрещённый IMAP FETCH без BODY.PEEK",
            {},
        )
    return spec


def _quote_imap_mailbox(folder: str) -> str:
    escaped = folder.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"' if any(ch.isspace() for ch in folder) else folder


def _default_connection_factory(
    host: str,
    port: int,
    use_ssl: bool,
    timeout: float,
    ssl_context: ssl.SSLContext | None,
) -> imaplib.IMAP4:
    if use_ssl:
        return imaplib.IMAP4_SSL(
            host=host,
            port=port,
            ssl_context=ssl_context,
            timeout=timeout,
        )
    return imaplib.IMAP4(host=host, port=port, timeout=timeout)


ImapConnectionFactory = Callable[[str, int, bool, float, ssl.SSLContext | None], Any]


@dataclass(frozen=True, slots=True)
class MailHeaderItem:
    uid: str
    folder: str
    mailbox_ref: str
    message_id: str
    sender: str
    sender_email: str
    recipients: str
    subject: str
    date: str
    flags: tuple[str, ...]

    @property
    def seen(self) -> bool:
        return any(flag.lower() == "\\seen" for flag in self.flags)

    def to_json(self) -> JsonObject:
        return {
            "uid": self.uid,
            "mailbox_ref": self.mailbox_ref,
            "folder": self.folder,
            "message_id": self.message_id,
            "from": self.sender,
            "from_email": self.sender_email,
            "to": self.recipients,
            "subject": self.subject,
            "date": self.date,
            "flags": list(self.flags),
            "seen": self.seen,
        }


@dataclass(frozen=True, slots=True)
class MailSearchPage:
    mailbox_ref: str
    items: tuple[MailHeaderItem, ...]
    truncated: bool


class ImapReader(Protocol):
    def configure_runtime(
        self,
        *,
        host: str | None,
        port: int,
        use_ssl: bool,
        username: str | None,
        password: str | None,
        default_folder: str,
        ca_file: str | None,
    ) -> None: ...

    async def check_connection(self, folder: str | None = None) -> JsonObject: ...

    async def search(
        self,
        *,
        query: str | None = None,
        sender: str | None = None,
        unseen_only: bool = False,
        folder: str | None = None,
        limit: int = 10,
        scan_cursor: tuple[str, int] | None = None,
    ) -> MailSearchPage: ...

    async def read_message(
        self,
        uid: str,
        *,
        folder: str | None = None,
        max_chars: int = 4000,
        expected_mailbox_ref: str,
    ) -> JsonObject: ...


class ImapReadOnlyClient:
    def __init__(
        self,
        config: MailCalendarConfig,
        *,
        connection_factory: ImapConnectionFactory | None = None,
    ) -> None:
        self._config = config
        self._host = config.imap_host
        self._port = config.imap_port
        self._use_ssl = config.imap_use_ssl
        self._username = config.imap_username
        self._password: str | None = None
        self._default_folder = config.imap_folder
        self._ca_file = config.ca_file
        self._connection_factory = connection_factory or _default_connection_factory

    def configure_runtime(
        self,
        *,
        host: str | None,
        port: int,
        use_ssl: bool,
        username: str | None,
        password: str | None,
        default_folder: str,
        ca_file: str | None,
    ) -> None:
        self._host = host
        self._port = port
        self._use_ssl = use_ssl
        self._username = username
        self._password = password
        self._default_folder = default_folder
        self._ca_file = ca_file

    def _build_ssl_context(self) -> ssl.SSLContext | None:
        if not self._use_ssl:
            return None
        try:
            if self._ca_file is not None:
                return ssl.create_default_context(cafile=self._ca_file)
            return ssl.create_default_context()
        except (OSError, ssl.SSLError, ValueError) as exc:
            raise ServiceError(
                "imap_tls_config",
                "Не удалось загрузить сертификат CA для IMAP",
                {},
            ) from exc

    def _connect_and_examine(
        self, folder: str | None
    ) -> tuple[Any, str, int, str, str]:
        host, port, username, password = (
            self._host,
            self._port,
            self._username,
            self._password,
        )
        if not host or not username or not password:
            raise ServiceError(
                "imap_not_configured",
                "Сначала задай хост IMAP, логин и пароль",
                {},
            )
        target_folder = folder or self._default_folder
        ssl_ctx = self._build_ssl_context()
        conn: Any = None
        try:
            conn = self._connection_factory(
                host,
                port,
                self._use_ssl,
                self._config.request_timeout_seconds,
                ssl_ctx,
            )
            try:
                typ_login, _ = conn.login(username, password)
            except imaplib.IMAP4.error as exc:
                raise ServiceError(
                    "imap_auth_failed",
                    "Сервер IMAP не принял учётные данные",
                    {},
                ) from exc
            if typ_login != "OK":
                raise ServiceError(
                    "imap_auth_failed",
                    "Сервер IMAP не принял учётные данные",
                    {},
                )
            mailbox = _quote_imap_mailbox(target_folder)
            typ_sel, data_sel = conn.select(mailbox, readonly=True)
            if typ_sel != "OK":
                raise ServiceError(
                    "imap_folder_not_found",
                    f"Не удалось открыть папку IMAP {target_folder} в режиме EXAMINE",
                    {},
                )
            count = 0
            if data_sel and data_sel[0]:
                try:
                    count = int(bytes(data_sel[0]).decode("ascii", errors="ignore"))
                except (TypeError, ValueError):
                    count = 0
            _, validity = conn.response("UIDVALIDITY")
            if (
                not validity
                or not isinstance(validity[0], bytes)
                or not validity[0].isdigit()
            ):
                raise ServiceError(
                    "imap_missing_uidvalidity",
                    "Сервер IMAP не передал UIDVALIDITY папки",
                    {},
                )
            identity = json.dumps(
                [host.casefold(), port, username, target_folder, int(validity[0])]
            )
            mailbox_ref = hashlib.sha256(identity.encode()).hexdigest()
            return conn, target_folder, count, host, mailbox_ref
        except ServiceError:
            self._safe_logout(conn)
            raise
        except imaplib.IMAP4.error as exc:
            self._safe_logout(conn)
            msg = str(exc).lower()
            if any(word in msg for word in ("auth", "login", "credentials", "pass")):
                raise ServiceError(
                    "imap_auth_failed",
                    "Сервер IMAP не принял учётные данные",
                    {},
                ) from exc
            raise ServiceError(
                "imap_unavailable",
                "Ошибка протокола IMAP",
                {},
            ) from exc
        except (TimeoutError, ssl.SSLError, OSError) as exc:
            self._safe_logout(conn)
            if isinstance(exc, TimeoutError):
                raise ServiceError(
                    "imap_timeout",
                    "Превышено время ожидания ответа от IMAP",
                    {},
                ) from exc
            raise ServiceError(
                "imap_unavailable",
                "Не удалось подключиться к серверу IMAP",
                {},
            ) from exc

    @staticmethod
    def _safe_logout(conn: Any) -> None:
        if conn is None:
            return
        try:
            conn.logout()
        except Exception:
            pass

    def _check_connection_sync(self, folder: str | None) -> JsonObject:
        conn, target_folder, count, host, mailbox_ref = self._connect_and_examine(
            folder
        )
        try:
            return {
                "enabled": True,
                "ok": True,
                "status": "ok",
                "host": host,
                "port": self._port,
                "use_ssl": self._use_ssl,
                "folder": target_folder,
                "messages": count,
                "mailbox_ref": mailbox_ref,
            }
        finally:
            self._safe_logout(conn)

    async def check_connection(self, folder: str | None = None) -> JsonObject:
        return await asyncio.to_thread(self._check_connection_sync, folder)

    def _search_sync(
        self,
        *,
        query: str | None,
        sender: str | None,
        unseen_only: bool,
        folder: str | None,
        limit: int,
        scan_cursor: tuple[str, int] | None,
    ) -> MailSearchPage:
        conn, target_folder, _, _, mailbox_ref = self._connect_and_examine(folder)
        try:
            criterion = "UNSEEN" if unseen_only else "ALL"
            typ_search, data_search = conn.uid("SEARCH", None, criterion)
            if typ_search != "OK":
                raise ServiceError("imap_unavailable", "Ошибка поиска UID IMAP", {})
            if not data_search or not data_search[0]:
                return MailSearchPage(mailbox_ref, (), False)
            raw_uids = data_search[0]
            if isinstance(raw_uids, bytes):
                uid_tokens = raw_uids.decode("ascii", errors="ignore").split()
            else:
                uid_tokens = str(raw_uids).split()
            if not uid_tokens:
                return MailSearchPage(mailbox_ref, (), False)

            if scan_cursor is not None:
                last_uid = scan_cursor[1] if scan_cursor[0] == mailbox_ref else 0
                ordered = sorted(uid_tokens, key=int)
                remaining = [uid for uid in ordered if int(uid) > last_uid]
                uid_tokens = list(reversed((remaining or ordered)[:limit]))

            scan_cap = max(limit * 5, 100) if (query or sender) else limit
            recent_uids = list(reversed(uid_tokens))[:scan_cap]
            spec = _assert_readonly_fetch_spec(_HEADER_FETCH_SPEC)
            uid_set = ",".join(recent_uids)
            typ_fetch, fetch_rows = conn.uid("FETCH", uid_set, spec)
            if typ_fetch != "OK":
                raise ServiceError(
                    "imap_unavailable", "Не удалось прочитать заголовки IMAP", {}
                )

            parsed_by_uid: dict[str, MailHeaderItem] = {}
            for entry in fetch_rows:
                if not isinstance(entry, tuple) or len(entry) < 2:
                    continue
                meta_raw = entry[0]
                payload_raw = entry[1]
                if not isinstance(meta_raw, (bytes, bytearray)) or not isinstance(
                    payload_raw, (bytes, bytearray)
                ):
                    continue
                meta_bytes = bytes(meta_raw)
                uid_match = _UID_TOKEN_RE.search(meta_bytes)
                if uid_match is not None:
                    uid_str = uid_match.group(1).decode("ascii")
                else:
                    continue
                flags = _parse_flags(meta_bytes)
                msg = BytesParser(EmailMessage, policy=email.policy.default).parsebytes(
                    payload_raw, headersonly=True
                )
                from_hdr = _decode_mime_header(msg.get("From"))
                to_hdr = _decode_mime_header(msg.get("To"))
                subject_hdr = _decode_mime_header(msg.get("Subject"))
                date_hdr = _parse_email_date(_decode_mime_header(msg.get("Date")))
                message_id = _decode_mime_header(msg.get("Message-ID"))
                parsed_by_uid[uid_str] = MailHeaderItem(
                    uid=uid_str,
                    mailbox_ref=mailbox_ref,
                    folder=target_folder,
                    message_id=message_id,
                    sender=from_hdr,
                    sender_email=_extract_email_address(from_hdr),
                    recipients=to_hdr,
                    subject=subject_hdr,
                    date=date_hdr,
                    flags=flags,
                )

            sender_needle = sender.lower() if sender else None
            query_needle = query.lower() if query else None
            results: list[MailHeaderItem] = []
            for uid_str in recent_uids:
                item = parsed_by_uid.get(uid_str)
                if item is None:
                    continue
                if sender_needle is not None:
                    if (
                        sender_needle not in item.sender_email
                        and sender_needle not in item.sender.lower()
                    ):
                        continue
                if query_needle is not None:
                    haystack = f"{item.subject} {item.sender} {item.recipients}".lower()
                    if query_needle not in haystack:
                        continue
                results.append(item)
                if len(results) > limit:
                    break
            truncated = len(uid_tokens) > len(recent_uids) or len(results) > limit
            return MailSearchPage(mailbox_ref, tuple(results[:limit]), truncated)
        except ServiceError:
            raise
        except imaplib.IMAP4.error as exc:
            raise ServiceError(
                "imap_unavailable",
                "Ошибка при поиске писем в IMAP",
                {},
            ) from exc
        finally:
            self._safe_logout(conn)

    async def search(
        self,
        *,
        query: str | None = None,
        sender: str | None = None,
        unseen_only: bool = False,
        folder: str | None = None,
        limit: int = 10,
        scan_cursor: tuple[str, int] | None = None,
    ) -> MailSearchPage:
        return await asyncio.to_thread(
            self._search_sync,
            query=query,
            sender=sender,
            unseen_only=unseen_only,
            folder=folder,
            limit=limit,
            scan_cursor=scan_cursor,
        )

    @staticmethod
    def _extract_body_and_attachments(
        msg: EmailMessage,
    ) -> tuple[str, list[str]]:
        plain_parts: list[str] = []
        html_parts: list[str] = []
        attachments: list[str] = []

        if msg.is_multipart():
            for part in msg.walk():
                if part.is_multipart():
                    continue
                disposition = str(part.get_content_disposition() or "").lower()
                filename = part.get_filename()
                if disposition == "attachment" or filename:
                    if filename:
                        attachments.append(_decode_mime_header(filename))
                    continue
                ctype = part.get_content_type().lower()
                payload = part.get_payload(decode=True)
                if not isinstance(payload, (bytes, bytearray)):
                    continue
                charset = part.get_content_charset() or "utf-8"
                try:
                    decoded = bytes(payload).decode(charset, errors="replace")
                except LookupError:
                    decoded = bytes(payload).decode("utf-8", errors="replace")
                if ctype == "text/plain":
                    plain_parts.append(decoded)
                elif ctype == "text/html":
                    html_parts.append(decoded)
        else:
            ctype = msg.get_content_type().lower()
            payload = msg.get_payload(decode=True)
            if isinstance(payload, (bytes, bytearray)):
                charset = msg.get_content_charset() or "utf-8"
                try:
                    decoded = bytes(payload).decode(charset, errors="replace")
                except LookupError:
                    decoded = bytes(payload).decode("utf-8", errors="replace")
                if ctype == "text/html":
                    html_parts.append(decoded)
                else:
                    plain_parts.append(decoded)

        if plain_parts:
            body = "\n".join(part.strip() for part in plain_parts if part.strip())
        elif html_parts:
            body = _html_to_text("\n".join(html_parts))
        else:
            body = ""
        return body.strip(), attachments

    def _read_message_sync(
        self, uid: str, *, folder: str | None, max_chars: int, expected_mailbox_ref: str
    ) -> JsonObject:
        conn, target_folder, _, _, mailbox_ref = self._connect_and_examine(folder)
        try:
            if mailbox_ref != expected_mailbox_ref:
                raise ServiceError(
                    "imap_mailbox_changed",
                    "Ящик или поколение папки изменились. Найди письмо заново.",
                    {},
                )
            spec = _assert_readonly_fetch_spec(_FULL_FETCH_SPEC)
            typ_fetch, fetch_rows = conn.uid("FETCH", uid, spec)
            if typ_fetch != "OK" or not fetch_rows:
                raise ServiceError(
                    "imap_not_found",
                    f"Письмо UID {uid} не найдено в папке {target_folder}",
                    {},
                )
            raw_meta = b""
            raw_msg: bytes | None = None
            for entry in fetch_rows:
                if isinstance(entry, tuple) and len(entry) >= 2:
                    if isinstance(entry[0], (bytes, bytearray)):
                        raw_meta = bytes(entry[0])
                    if isinstance(entry[1], (bytes, bytearray)):
                        raw_msg = bytes(entry[1])
                        break
            if raw_msg is None:
                raise ServiceError(
                    "imap_not_found",
                    f"Письмо UID {uid} не найдено в папке {target_folder}",
                    {},
                )
            flags = _parse_flags(raw_meta)
            msg = BytesParser(EmailMessage, policy=email.policy.default).parsebytes(
                raw_msg
            )
            from_hdr = _decode_mime_header(msg.get("From"))
            to_hdr = _decode_mime_header(msg.get("To"))
            subject_hdr = _decode_mime_header(msg.get("Subject"))
            date_hdr = _parse_email_date(_decode_mime_header(msg.get("Date")))
            message_id = _decode_mime_header(msg.get("Message-ID"))
            full_body, attachments = self._extract_body_and_attachments(msg)
            truncated = len(full_body) > max_chars
            body = full_body[:max_chars].rstrip() if truncated else full_body
            seen = any(flag.lower() == "\\seen" for flag in flags)
            return {
                "uid": uid,
                "folder": target_folder,
                "mailbox_ref": mailbox_ref,
                "message_id": message_id,
                "from": from_hdr,
                "from_email": _extract_email_address(from_hdr),
                "to": to_hdr,
                "subject": subject_hdr,
                "date": date_hdr,
                "flags": list(flags),
                "seen": seen,
                "body": body,
                "truncated": truncated,
                "attachments": cast("list[JsonValue]", attachments),
            }
        except ServiceError:
            raise
        except imaplib.IMAP4.error as exc:
            raise ServiceError(
                "imap_unavailable",
                f"Ошибка при чтении письма UID {uid}",
                {},
            ) from exc
        finally:
            self._safe_logout(conn)

    async def read_message(
        self,
        uid: str,
        *,
        folder: str | None = None,
        max_chars: int = 4000,
        expected_mailbox_ref: str,
    ) -> JsonObject:
        return await asyncio.to_thread(
            self._read_message_sync,
            uid,
            folder=folder,
            max_chars=max_chars,
            expected_mailbox_ref=expected_mailbox_ref,
        )
