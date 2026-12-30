"""Ephemeral TLS fixture and WebSocket test constants for personal assistant tests."""

from __future__ import annotations

import pytest

from ops._demo_transport import (  # noqa: F401
    TEXT_PROTOCOL,
    create_ephemeral_tls_pair,
    ws_connect,
)

BEARER_ENV = "SERAFIMA_TEXT_BEARER"
CERT_ENV = "SERAFIMA_TEXT_CERT"
KEY_ENV = "SERAFIMA_TEXT_KEY"
BEARER_TOKEN = "text-sc-test-bearer"

CERT_FILE, KEY_FILE = create_ephemeral_tls_pair()


@pytest.fixture
def gateway_secrets(monkeypatch):
    monkeypatch.setenv(BEARER_ENV, BEARER_TOKEN)
    monkeypatch.setenv(CERT_ENV, str(CERT_FILE))
    monkeypatch.setenv(KEY_ENV, str(KEY_FILE))
    return BEARER_TOKEN
