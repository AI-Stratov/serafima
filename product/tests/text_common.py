"""Ephemeral TLS fixture and WebSocket test constants for personal assistant tests."""

from __future__ import annotations

import atexit
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

from ws_client import TEXT_PROTOCOL, ws_connect  # noqa: F401

BEARER_ENV = "SERAFIMA_TEXT_BEARER"
CERT_ENV = "SERAFIMA_TEXT_CERT"
KEY_ENV = "SERAFIMA_TEXT_KEY"
BEARER_TOKEN = "text-sc-test-bearer"


def _create_ephemeral_tls_pair() -> tuple[Path, Path]:
    tmp_dir = Path(tempfile.mkdtemp(prefix="serafima-test-tls-")).resolve()
    atexit.register(shutil.rmtree, tmp_dir, True)
    cert_path = tmp_dir / "localhost.crt"
    key_path = tmp_dir / "localhost.key"
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-keyout",
            str(key_path),
            "-out",
            str(cert_path),
            "-days",
            "1",
            "-nodes",
            "-subj",
            "/CN=127.0.0.1",
            "-addext",
            "subjectAltName=IP:127.0.0.1,DNS:localhost",
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return cert_path, key_path


CERT_FILE, KEY_FILE = _create_ephemeral_tls_pair()


@pytest.fixture
def gateway_secrets(monkeypatch):
    monkeypatch.setenv(BEARER_ENV, BEARER_TOKEN)
    monkeypatch.setenv(CERT_ENV, str(CERT_FILE))
    monkeypatch.setenv(KEY_ENV, str(KEY_FILE))
    return BEARER_TOKEN
