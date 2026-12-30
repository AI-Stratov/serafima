"""Unit tests for canonical ProtectedConnectionStore and credential.v2."""

from __future__ import annotations

import sqlite3
import uuid
from pathlib import Path

import pytest
from serafima_plugin_api import ConfigError, ServiceError
from serafima_plugin_sdk.connection_store import (
    ProtectedTokenConnectionStore,
    ProtectedUrlTokenConnectionStore,
    TokenOnlyConnectionStore,
    UrlTokenOnlyConnectionStore,
    normalize_http_url,
)
from serafima_plugin_sdk.fs_security import is_posix
from serafima_plugin_sdk.credential_v2 import (
    MUTATE,
    RECEIPT,
    CredentialDescriptor,
    CredentialV2,
    TokenStoreCredentialAdapter,
)


class _OwnerStore(ProtectedTokenConnectionStore):
    def __init__(self, directory: Path) -> None:
        super().__init__(
            directory,
            "owner.sqlite3",
            token_prefix="j",
            unavailable_message="unavailable",
            bad_request_message="bad_request",
            invalid_token_message="bad_token",
            stale_token_message="stale",
        )

    @staticmethod
    def _create(connection: sqlite3.Connection) -> None:
        ProtectedTokenConnectionStore._create_token_and_requests_tables(connection)
        connection.execute(
            "CREATE TABLE IF NOT EXISTS settings ("
            "id INTEGER PRIMARY KEY CHECK (id = 1), url TEXT, revision INTEGER NOT NULL)"
        )
        connection.execute("INSERT OR IGNORE INTO settings VALUES (1, 'init', 1)")

    def read_both(self) -> tuple[str | None, int, str, int]:
        with self._database() as connection:
            tok, tok_rev = self._token_row(connection)
            url, set_rev = connection.execute(
                "SELECT url, revision FROM settings WHERE id = 1"
            ).fetchone()
            return tok, tok_rev, url, set_rev


@pytest.mark.asyncio
async def test_gateway_token_write_before_owner_open_preserves_token_and_schema(
    tmp_path: Path,
) -> None:
    conn_dir = tmp_path / "conn"
    gateway_store = TokenOnlyConnectionStore(
        conn_dir,
        "owner.sqlite3",
        token_prefix="j",
        unavailable_message="unavailable",
        bad_request_message="bad_request",
        invalid_token_message="bad_token",
        stale_token_message="stale",
    )
    desc = CredentialDescriptor("jira", "jira.token", 16_384, ("replace", "remove"))
    router = CredentialV2([TokenStoreCredentialAdapter(desc, gateway_store)])
    req_id = str(uuid.uuid4())
    res = await router.handle(
        MUTATE,
        {
            "instance_id": "jira",
            "capability_sha256": desc.sha256,
            "request_id": req_id,
            "expected_revision": "j1",
            "operation": "replace",
            "secret": "top-secret-token",
        },
    )
    assert res["resource_revision"] == "j2"
    assert res["configured"] is True

    owner = _OwnerStore(conn_dir)
    assert owner.read_both() == ("top-secret-token", 2, "init", 1)

    rec = await router.handle(
        RECEIPT,
        {
            "instance_id": "jira",
            "capability_sha256": desc.sha256,
            "request_id": req_id,
        },
    )
    assert rec["status"] == "found"
    receipt = rec["receipt"]
    assert isinstance(receipt, dict)
    assert receipt["resource_revision"] == "j2"


def test_unsupported_user_version_rejected_without_mutating_file(
    tmp_path: Path,
) -> None:
    conn_dir = tmp_path / "conn"
    conn_dir.mkdir(mode=0o700)
    db_path = conn_dir / "owner.sqlite3"
    db_path.touch(mode=0o600)
    with sqlite3.connect(db_path) as raw:
        raw.execute("PRAGMA user_version = 99")
    before = db_path.read_bytes()
    with pytest.raises(ServiceError) as caught:
        _OwnerStore(conn_dir).read_both()
    assert caught.value.code == "unavailable"
    assert db_path.read_bytes() == before


@pytest.mark.parametrize(
    "bad_url",
    [
        "http://remote.example.com/api",
        "https://remote.example.com:0/api",
        "https://remote.example.com:99999/api",
        "https://user:pass@remote.example.com/api",
        "https://remote.example.com/api?q=1",
        "https://remote.example.com/a/../b",
    ],
)
def test_normalize_http_url_rejects_unsafe_urls(bad_url: str) -> None:
    with pytest.raises(ConfigError):
        normalize_http_url(bad_url, on_error=ConfigError)


def test_sidecar_permissions_surrogate_token_and_url_token_order(
    tmp_path: Path,
) -> None:
    conn_dir = tmp_path / "url-conn"
    gw = UrlTokenOnlyConnectionStore(conn_dir)
    rep = gw.replace(
        {
            "request_id": "g-req-1",
            "expected_resource_revision": "g1",
            "base_url": "https://gitlab.example.com/",
            "token": "test-gitlab-token-1",
        }
    )
    assert rep["resource_revision"] == "g2"
    assert rep["instance_url"] == "https://gitlab.example.com"

    class _FullUrlOwner(ProtectedUrlTokenConnectionStore):
        @staticmethod
        def _create(connection: sqlite3.Connection) -> None:
            ProtectedUrlTokenConnectionStore._create_url_token_and_requests_tables(
                connection
            )
            connection.execute(
                "CREATE TABLE IF NOT EXISTS settings ("
                "id INTEGER PRIMARY KEY CHECK (id = 1), v TEXT NOT NULL)"
            )
            connection.execute("INSERT OR IGNORE INTO settings VALUES (1, 'ok')")

        def check_settings(self) -> str:
            with self._database() as db:
                return str(
                    db.execute("SELECT v FROM settings WHERE id = 1").fetchone()[0]
                )

    owner = _FullUrlOwner(conn_dir)
    assert owner.check_settings() == "ok"
    assert owner.status() == {
        "resource_revision": "g2",
        "configured": True,
        "instance_url": "https://gitlab.example.com",
    }

    tok_dir = tmp_path / "tok-conn"
    tok_store = TokenOnlyConnectionStore(
        tok_dir,
        "tok.sqlite3",
        token_prefix="j",
        unavailable_message="unavail",
        bad_request_message="bad_req",
        invalid_token_message="bad_tok",
        stale_token_message="stale",
    )
    with pytest.raises(ServiceError) as surr_err:
        tok_store.mutate_token(
            instance_id="jira",
            capability_sha256="a" * 64,
            request_id="surr-1",
            expected_revision="j1",
            operation="replace",
            secret="\ud800",
        )
    assert surr_err.value.code == "bad_request"

    if is_posix():
        wal_dir = tmp_path / "wal-bad"
        wal_dir.mkdir(mode=0o700)
        (wal_dir / "owner.sqlite3-wal").write_bytes(b"bad")
        (wal_dir / "owner.sqlite3-wal").chmod(0o644)
        with pytest.raises(ServiceError) as wal_err:
            _OwnerStore(wal_dir).read_both()
        assert wal_err.value.code == "unavailable"
