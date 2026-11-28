#!/usr/bin/env python3
"""Generate a Stackchan ESP32 pairing key (serafima:...) matching pairing.cpp."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

BRIDGE_SRC = (
    Path(__file__).resolve().parents[2] / "plugins" / "bridge-stackchan" / "src"
)
if str(BRIDGE_SRC) not in sys.path:
    sys.path.insert(0, str(BRIDGE_SRC))

from serafima_bridge_stackchan.pairing import (  # noqa: E402
    build_pairing_key,
    pem_cert_sha256_hex,
)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Сформировать ключ подключения Стакчана (role=body)."
    )
    parser.add_argument(
        "--host", required=True, help="Хост или IP сервера (например 192.168.1.10)"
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
    args = parser.parse_args()

    if args.fingerprint:
        fingerprint = args.fingerprint
    elif args.cert:
        fingerprint = pem_cert_sha256_hex(args.cert)
    else:
        parser.error("Нужно указать --cert или --fingerprint")

    if args.token:
        token = args.token
    elif args.token_file:
        token = args.token_file.read_text(encoding="utf-8").strip()
    else:
        parser.error("Нужно указать --token или --token-file")

    ws_path = args.path if args.path.startswith("/") else f"/{args.path}"
    url = f"wss://{args.host}:{args.port}{ws_path}"
    print(build_pairing_key(url=url, token=token, fingerprint=fingerprint))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
