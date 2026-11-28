"""CLI helper for generating Stackchan ESP32 pairing keys."""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path

from serafima_bridge_stackchan.pairing import build_pairing_key, pem_cert_sha256_hex


def main(argv: Sequence[str] | None = None) -> int:
    """Parse pairing options and print a serafima:... body pairing key."""
    parser = argparse.ArgumentParser(
        description="Сформировать ключ подключения Стакчана (role=body)."
    )
    parser.add_argument(
        "--host", required=True, help="Хост или IP сервера (например 192.0.2.10)"
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8788,
        help="Порт WebSocket Стакчана (по умолчанию 8788)",
    )
    parser.add_argument("--path", default="/stackchan/v1/ws", help="Путь WebSocket")
    parser.add_argument("--cert", type=Path, help="Путь к PEM-сертификату сервера")
    parser.add_argument("--fingerprint", help="Готовый SHA-256 отпечаток (64 hex)")
    parser.add_argument("--token-file", type=Path, help="Файл с bearer-токеном")
    parser.add_argument("--token", help="Bearer-токен строкой")
    args = parser.parse_args(list(argv) if argv is not None else None)

    if args.fingerprint:
        fingerprint = args.fingerprint
    elif args.cert:
        try:
            fingerprint = pem_cert_sha256_hex(args.cert)
        except (OSError, ValueError) as exc:
            parser.error(str(exc))
    else:
        parser.error("Нужно указать --cert или --fingerprint")

    if args.token:
        token = args.token
    elif args.token_file:
        try:
            token = args.token_file.read_text(encoding="utf-8").strip()
        except OSError as exc:
            parser.error(str(exc))
    else:
        parser.error("Нужно указать --token или --token-file")

    ws_path = args.path if args.path.startswith("/") else f"/{args.path}"
    url = f"wss://{args.host}:{args.port}{ws_path}"
    try:
        print(build_pairing_key(url=url, token=token, fingerprint=fingerprint))
    except ValueError as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
