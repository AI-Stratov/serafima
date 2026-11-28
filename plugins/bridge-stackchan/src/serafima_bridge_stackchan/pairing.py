"""Stackchan ESP32 pairing key builder matching stackchan/lib/sima_core/src/pairing.cpp."""

from __future__ import annotations

import base64
import hashlib
import json
import re
from pathlib import Path
from urllib.parse import urlsplit

_HEX64_RE = re.compile(r"[0-9a-fA-F]{64}\Z")


def pem_cert_sha256_hex(cert_path: Path) -> str:
    """Compute SHA-256 hex digest of the first X.509 certificate in a PEM file."""
    raw = Path(cert_path).read_text(encoding="utf-8")
    in_block = False
    b64_lines: list[str] = []
    for line in raw.splitlines():
        stripped = line.strip()
        if stripped == "-----BEGIN CERTIFICATE-----":
            in_block = True
            continue
        if stripped == "-----END CERTIFICATE-----":
            break
        if in_block and stripped:
            b64_lines.append(stripped)
    if not b64_lines:
        raise ValueError(f"В файле нет PEM-сертификата: {cert_path}")
    der = base64.b64decode("".join(b64_lines), validate=True)
    return hashlib.sha256(der).hexdigest()


def build_pairing_key(*, url: str, token: str, fingerprint: str) -> str:
    """Encode serafima:<base64url> body pairing key for Stackchan ESP32 firmware."""
    parsed = urlsplit(url.strip())
    if parsed.scheme != "wss" or not parsed.netloc:
        raise ValueError("URL Стакчана должен использовать схему wss://")
    clean_fp = fingerprint.replace(":", "").strip().lower()
    if _HEX64_RE.fullmatch(clean_fp) is None:
        raise ValueError(
            "Отпечаток сертификата должен содержать 64 hex-символа SHA-256"
        )
    clean_token = token.strip()
    if not clean_token:
        raise ValueError("Токен подключения не может быть пустым")
    payload = json.dumps(
        {
            "url": url.strip(),
            "token": clean_token,
            "fingerprint": clean_fp,
            "role": "body",
        },
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    encoded = base64.urlsafe_b64encode(payload).rstrip(b"=").decode("ascii")
    return f"serafima:{encoded}"
