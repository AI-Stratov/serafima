"""Unit tests for Stackchan ESP32 pairing key generation."""

from __future__ import annotations

import base64
import json
from pathlib import Path

import pytest

from serafima_bridge_stackchan.cli import main as cli_main
from serafima_bridge_stackchan.pairing import build_pairing_key, pem_cert_sha256_hex


def test_build_pairing_key_matches_firmware_schema(tmp_path: Path, capsys) -> None:
    cert_bytes = b"synthetic-der-certificate"
    b64 = base64.b64encode(cert_bytes).decode("ascii")
    pem = f"-----BEGIN CERTIFICATE-----\n{b64}\n-----END CERTIFICATE-----\n"
    cert_file = tmp_path / "server.pem"
    cert_file.write_text(pem, encoding="utf-8")

    fp = pem_cert_sha256_hex(cert_file)
    assert len(fp) == 64

    key = build_pairing_key(
        url="wss://stackchan.example.local:8788/stackchan/v1/ws",
        token="body-token-123",
        fingerprint=fp.upper(),
    )
    assert key.startswith("serafima:")
    encoded = key.removeprefix("serafima:")
    padded = encoded + "=" * ((4 - len(encoded) % 4) % 4)
    decoded = json.loads(base64.urlsafe_b64decode(padded).decode("utf-8"))
    assert decoded == {
        "url": "wss://stackchan.example.local:8788/stackchan/v1/ws",
        "token": "body-token-123",
        "fingerprint": fp,
        "role": "body",
    }

    token_file = tmp_path / "token.txt"
    token_file.write_text("body-token-123\n", encoding="utf-8")
    rc = cli_main(
        [
            "--host",
            "stackchan.example.local",
            "--cert",
            str(cert_file),
            "--token-file",
            str(token_file),
        ]
    )
    assert rc == 0
    assert capsys.readouterr().out.strip() == key

    with pytest.raises(ValueError):
        build_pairing_key(
            url="ws://insecure.local:8788/ws",
            token="tok",
            fingerprint=fp,
        )
    with pytest.raises(ValueError):
        build_pairing_key(
            url="wss://ok.local:8788/ws",
            token="tok",
            fingerprint="deadbeef",
        )
