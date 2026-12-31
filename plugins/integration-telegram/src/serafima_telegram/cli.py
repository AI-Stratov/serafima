"""CLI utility serafima-telegram-login for creating a dedicated read-only session."""

from __future__ import annotations

import argparse
import asyncio
import getpass
import hashlib
import importlib
import os
import sys
import uuid
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, TextIO

from serafima_plugin_api import JsonObject, ServiceError

from serafima_telegram.connection import ManagedTelegramConnectionStore
from serafima_telegram.contracts import (
    CREDENTIAL_ID,
    CREDENTIAL_INSTANCE_ID,
    DEDICATED_SESSION_WARNING,
    DEFAULT_SESSION_NAME,
    SESSION_BACKENDS,
    encode_session_secret,
    normalize_api_id,
    normalize_backend_dsn,
    normalize_session_backend,
    normalize_session_name,
)
from serafima_telegram.session_backends import (
    create_session_backend,
    write_private_file,
)

ClientFactory = Callable[[object, int, str], Any]


def default_client_factory(session: object, api_id: int, api_hash: str) -> Any:
    try:
        telethon_mod = importlib.import_module("telethon")
    except ImportError as exc:
        raise ServiceError(
            "telegram_backend_unavailable",
            "Для интерактивного входа установите extra 'telethon' (pip install telethon)",
            {"missing_package": "telethon"},
        ) from exc
    client_cls = getattr(telethon_mod, "TelegramClient", None)
    if client_cls is None:
        raise ServiceError(
            "telegram_backend_unavailable",
            "telethon.TelegramClient недоступен",
            {},
        )
    return client_cls(session, api_id, api_hash)


def _new_string_session() -> object:
    try:
        sessions_mod = importlib.import_module("telethon.sessions")
    except ImportError as exc:
        raise ServiceError(
            "telegram_backend_unavailable",
            "Для создания StringSession установите extra 'telethon'",
            {"missing_package": "telethon"},
        ) from exc
    string_cls = getattr(sessions_mod, "StringSession", None)
    if string_cls is None:
        raise ServiceError(
            "telegram_backend_unavailable",
            "telethon.sessions.StringSession недоступен",
            {},
        )
    return string_cls()


async def perform_login(
    *,
    api_id: int,
    api_hash: str,
    phone: str | None,
    backend: str = "sqlite",
    session_name: str = DEFAULT_SESSION_NAME,
    backend_dsn: str | None = None,
    connection_dir: Path | None = None,
    output_file: Path | None = None,
    store_api_hash: bool = True,
    client_factory: ClientFactory | None = None,
    input_fn: Callable[[str], str] = input,
    password_fn: Callable[[str], str] = getpass.getpass,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
) -> dict[str, object]:
    out = stdout if stdout is not None else sys.stdout
    err = stderr if stderr is not None else sys.stderr
    norm_backend = normalize_session_backend(backend)
    norm_name = normalize_session_name(session_name)
    norm_dsn = normalize_backend_dsn(backend_dsn)
    valid_api_id = normalize_api_id(api_id)
    if valid_api_id is None:
        raise ServiceError("bad_request", "api_id обязателен и должен быть > 0", {})
    cleaned_hash = api_hash.strip()
    if not cleaned_hash:
        raise ServiceError("bad_request", "api_hash должен быть непустой строкой", {})

    print(DEDICATED_SESSION_WARNING, file=err)

    factory = client_factory if client_factory is not None else default_client_factory
    use_string_session = norm_backend == "sqlite"
    if use_string_session:
        session_obj: object = (
            _new_string_session() if client_factory is None else object()
        )
    else:
        backend_res = create_session_backend(
            norm_backend,
            session_name=norm_name,
            backend_dsn=norm_dsn,
        )
        session_obj = backend_res.session

    client = factory(session_obj, valid_api_id, cleaned_hash)
    await client.connect()
    try:
        if not await client.is_user_authorized():
            resolved_phone = (phone or "").strip() or input_fn(
                "Номер телефона Telegram (+...): "
            ).strip()
            await client.send_code_request(resolved_phone)
            code = input_fn("Код подтверждения из Telegram: ").strip()
            try:
                await client.sign_in(phone=resolved_phone, code=code)
            except Exception as exc:
                if type(exc).__name__ == "SessionPasswordNeededError":
                    twofa = password_fn("Пароль 2FA Telegram: ")
                    await client.sign_in(password=twofa)
                else:
                    raise

        session_string: str | None = None
        if use_string_session:
            session_attr = getattr(client, "session", session_obj)
            save_fn = getattr(session_attr, "save", None)
            if callable(save_fn):
                saved_val = save_fn()
                if isinstance(saved_val, str) and saved_val.strip():
                    session_string = saved_val.strip()
            if session_string is None:
                raise ServiceError(
                    "telegram_unavailable",
                    "Не удалось извлечь строку сессии из Telethon",
                    {},
                )
    finally:
        await client.disconnect()

    secret_payload: str | None = (
        encode_session_secret(
            api_hash=cleaned_hash if store_api_hash else None,
            session_string=session_string,
        )
        if (store_api_hash or session_string is not None)
        else None
    )

    saved_to: str
    if connection_dir is not None:
        store = ManagedTelegramConnectionStore(connection_dir)
        snap = store.snapshot()
        if secret_payload is not None:
            cap_hash = hashlib.sha256(
                f"{CREDENTIAL_INSTANCE_ID}:{CREDENTIAL_ID}".encode("utf-8")
            ).hexdigest()
            store.mutate_token(
                instance_id=CREDENTIAL_INSTANCE_ID,
                capability_sha256=cap_hash,
                request_id=f"cli-token-{uuid.uuid4().hex}",
                expected_revision=snap.token_revision,
                operation="replace",
                secret=secret_payload,
            )
        settings_payload: JsonObject = {
            "request_id": f"cli-settings-{uuid.uuid4().hex}",
            "expected_resource_revision": snap.settings_revision,
            "api_id": valid_api_id,
            "session_backend": norm_backend,
            "session_name": norm_name,
        }
        if norm_dsn is not None:
            settings_payload["backend_dsn"] = norm_dsn
        store.update_settings(settings_payload)
        saved_to = str(connection_dir / ManagedTelegramConnectionStore.db_name)
        print(
            f"Сессия Telegram (read-only) сохранена в защищённое хранилище: {saved_to}",
            file=out,
        )
    elif output_file is not None:
        file_content = (
            f"{secret_payload}\n" if secret_payload is not None else f"{norm_name}\n"
        )
        target = write_private_file(output_file, file_content)
        saved_to = str(target)
        print(
            f"Сессия Telegram (read-only) сохранена в файл с правами 0600: {saved_to}",
            file=out,
        )
    else:
        saved_to = "stdout"
        if secret_payload is not None:
            print(secret_payload, file=out)
        else:
            print(f"Сессия {norm_name} авторизована в backend {norm_backend}", file=out)

    return {
        "ok": True,
        "read_only": True,
        "backend": norm_backend,
        "session_name": norm_name,
        "saved_to": saved_to,
        "session_warning": DEDICATED_SESSION_WARNING,
    }


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="serafima-telegram-login",
        description=(
            "Создать отдельную read-only сессию Telegram userbot для Серафимы "
            "(не делите auth_key с другими клиентами)."
        ),
    )
    parser.add_argument(
        "--api-id",
        type=int,
        default=None,
        help="Telegram API ID (или переменная TELEGRAM_API_ID)",
    )
    parser.add_argument(
        "--api-hash",
        default=None,
        help="Telegram API Hash (или --api-hash-file / TELEGRAM_API_HASH)",
    )
    parser.add_argument(
        "--api-hash-file",
        type=Path,
        default=None,
        help="Файл с Telegram API Hash",
    )
    parser.add_argument(
        "--phone",
        default=None,
        help="Номер телефона Telegram в международном формате",
    )
    parser.add_argument(
        "--backend",
        choices=list(SESSION_BACKENDS),
        default="sqlite",
        help="Backend хранения сессии (по умолчанию sqlite)",
    )
    parser.add_argument(
        "--session-name",
        default=DEFAULT_SESSION_NAME,
        help=f"Имя сессии (по умолчанию {DEFAULT_SESSION_NAME})",
    )
    parser.add_argument(
        "--backend-dsn",
        default=None,
        help="DSN для redisthon или alchemysession",
    )
    parser.add_argument(
        "--connection-dir",
        type=Path,
        default=None,
        help="Каталог ManagedTelegramConnectionStore (права 0700/0600)",
    )
    parser.add_argument(
        "--output-file",
        type=Path,
        default=None,
        help="Сохранить секрет сессии в файл с правами 0600",
    )
    parser.add_argument(
        "--no-store-api-hash",
        action="store_true",
        help="Сохранить только session_string (api_hash будет читаться из env)",
    )
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    client_factory: ClientFactory | None = None,
    input_fn: Callable[[str], str] = input,
    password_fn: Callable[[str], str] = getpass.getpass,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
) -> int:
    if stdout is None:
        reconfigure = getattr(sys.stdout, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="replace")
    if stderr is None:
        reconfigure = getattr(sys.stderr, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="replace")
    parser = _build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    err = stderr if stderr is not None else sys.stderr

    api_id_val = args.api_id
    if api_id_val is None:
        raw_env_id = os.environ.get("TELEGRAM_API_ID", "").strip()
        if raw_env_id:
            try:
                api_id_val = int(raw_env_id)
            except ValueError:
                parser.error("TELEGRAM_API_ID должен быть целым числом")
        else:
            parser.error("Нужно указать --api-id или TELEGRAM_API_ID")

    api_hash_val: str | None = args.api_hash
    if api_hash_val is None and args.api_hash_file is not None:
        api_hash_val = args.api_hash_file.read_text(encoding="utf-8").strip()
    if api_hash_val is None:
        api_hash_val = os.environ.get("TELEGRAM_API_HASH", "").strip() or None
    if not api_hash_val:
        parser.error("Нужно указать --api-hash, --api-hash-file или TELEGRAM_API_HASH")

    if args.connection_dir is not None and args.output_file is not None:
        parser.error("Нельзя указывать одновременно --connection-dir и --output-file")

    try:
        asyncio.run(
            perform_login(
                api_id=api_id_val,
                api_hash=api_hash_val,
                phone=args.phone,
                backend=args.backend,
                session_name=args.session_name,
                backend_dsn=args.backend_dsn,
                connection_dir=args.connection_dir,
                output_file=args.output_file,
                store_api_hash=not args.no_store_api_hash,
                client_factory=client_factory,
                input_fn=input_fn,
                password_fn=password_fn,
                stdout=stdout,
                stderr=stderr,
            )
        )
    except ServiceError as exc:
        print(f"Ошибка [{exc.code}]: {exc.message}", file=err)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
