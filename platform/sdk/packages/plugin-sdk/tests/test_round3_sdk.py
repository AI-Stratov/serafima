"""Unit tests for SQLite command receipts, tool provider router, and skill builders."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from serafima_plugin_api import CallContext, JsonObject, ServiceError

from serafima_plugin_sdk.http_pool import RotatingBearerJsonClient
from serafima_plugin_sdk.sqlite_store import (
    CommandReceiptStore,
    command_fingerprint,
    immediate_transaction,
    open_plugin_sqlite,
)
from serafima_plugin_sdk.tools_provider import ToolProviderRouter


def test_command_receipt_store_migrates_legacy_table_and_clears_crashed_pending(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "legacy.sqlite3"
    raw = sqlite3.connect(db_path)
    raw.execute(
        """
        CREATE TABLE command_receipts (
            request_id TEXT PRIMARY KEY,
            response_json TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
        """
    )
    raw.execute(
        "INSERT INTO command_receipts VALUES (?, ?, ?)",
        ("legacy-ok", json.dumps({"status": "ok", "v": 1}), "2026-11-01T00:00:00Z"),
    )
    raw.execute(
        "INSERT INTO command_receipts VALUES (?, ?, ?)",
        (
            "comment:legacy-jira",
            json.dumps({"fingerprint": "fp-j1", "result": {"comment_id": "10"}}),
            "2026-11-01T00:00:01Z",
        ),
    )
    raw.execute(
        "INSERT INTO command_receipts VALUES (?, ?, ?)",
        (
            "crashed-req",
            json.dumps({"status": "pending", "fingerprint": "fp-crash"}),
            "2026-11-01T00:00:02Z",
        ),
    )
    raw.commit()
    raw.close()

    conn = open_plugin_sqlite(db_path)
    ledger = CommandReceiptStore(max_entries=3)
    try:
        ledger.ensure_schema(conn, clear_stale_pending=True)
        conn.commit()

        assert ledger.lookup(conn, "crashed-req") == (False, None, None)
        assert ledger.check(conn, "legacy-ok", "any-fp") == {"status": "ok", "v": 1}
        assert ledger.check(conn, "comment:legacy-jira", "fp-j1") == {
            "comment_id": "10"
        }
        with pytest.raises(ServiceError) as conflict:
            ledger.check(conn, "comment:legacy-jira", "fp-other")
        assert conflict.value.code == "request_id_conflict"

        fp1 = command_fingerprint("op", 1)
        assert ledger.reserve(conn, "r1", fp1) is None
        with pytest.raises(ServiceError) as in_prog:
            ledger.reserve(conn, "r1", fp1)
        assert in_prog.value.code == "in_progress"
        with pytest.raises(ServiceError) as pending_conflict:
            ledger.reserve(conn, "r1", command_fingerprint("op", 2))
        assert pending_conflict.value.code == "request_id_conflict"

        ledger.finalize(conn, "r1", fp1, {"status": "ok", "n": 1})
        assert ledger.reserve(conn, "r1", fp1) == {"status": "ok", "n": 1}

        for idx in (2, 3, 4):
            fp_i = command_fingerprint("op", idx)
            ledger.save(conn, f"r{idx}", {"status": "ok", "n": idx}, fingerprint=fp_i)
        conn.commit()

        count = conn.execute("SELECT COUNT(*) FROM command_receipts").fetchone()[0]
        assert count == 3
    finally:
        conn.close()


@pytest.mark.asyncio
async def test_tool_provider_router_sync_and_async_dispatch() -> None:
    specs: tuple[JsonObject, ...] = (
        {
            "name": "sync_echo",
            "description": "Синхронное эхо",
            "input_schema": {
                "type": "object",
                "properties": {"x": {"type": "integer"}},
                "required": ["x"],
                "additionalProperties": False,
            },
        },
        {
            "name": "async_fail",
            "description": "Асинхронная ошибка",
            "input_schema": {
                "type": "object",
                "properties": {},
                "required": [],
                "additionalProperties": False,
            },
        },
    )

    async def fail_handler(args: dict, ctx: CallContext | None) -> dict:
        raise ServiceError("custom_err", "Описание ошибки", {})

    router = ToolProviderRouter(
        specs,
        {
            "sync_echo": lambda args, _ctx: {"echo": args["x"]},
            "async_fail": fail_handler,
        },
        unknown_tool_message="Инструмент не найден",
    )
    assert router.tool_names == ("sync_echo", "async_fail")

    listed = await router.list({"invocation_context": None}, None)
    tools_list = listed["tools"]
    assert isinstance(tools_list, list)
    assert [
        cast_tool["name"] for cast_tool in tools_list if isinstance(cast_tool, dict)
    ] == [
        "sync_echo",
        "async_fail",
    ]

    ok = await router.call(
        {
            "name": "sync_echo",
            "arguments": {"x": 7},
            "tool_call_id": "tc-1",
            "invocation_context": None,
        },
        None,
    )
    assert ok == {"status": "ok", "content": '{"echo":7}'}

    err = await router.call(
        {
            "name": "async_fail",
            "arguments": {},
            "tool_call_id": "tc-2",
            "invocation_context": None,
        },
        None,
    )
    assert err == {
        "status": "error",
        "code": "custom_err",
        "message": "Описание ошибки",
        "execution_state": "failed_during_execution",
    }

    unknown = await router.call(
        {
            "name": "other_tool",
            "arguments": {},
            "tool_call_id": "tc-3",
            "invocation_context": None,
        },
        None,
    )
    assert unknown == {
        "status": "error",
        "code": "unknown_tool",
        "message": "Инструмент не найден",
        "execution_state": "rejected_before_execution",
    }


def test_immediate_transaction_recovers_dangling_sqlite_transaction(
    tmp_path: Path,
) -> None:
    conn = open_plugin_sqlite(tmp_path / "tx.sqlite3")
    try:
        conn.execute("CREATE TABLE items (id TEXT PRIMARY KEY)")
        conn.commit()

        conn.execute("INSERT INTO items VALUES ('dangling')")
        assert conn.in_transaction

        with pytest.raises(RuntimeError):
            with immediate_transaction(conn):
                conn.execute("INSERT INTO items VALUES ('rolled-back')")
                raise RuntimeError("boom")
        assert not conn.in_transaction

        with immediate_transaction(conn):
            conn.execute("INSERT INTO items VALUES ('committed')")
        rows = [r[0] for r in conn.execute("SELECT id FROM items").fetchall()]
        assert rows == ["committed"]
    finally:
        conn.close()


@pytest.mark.asyncio
async def test_rotating_bearer_client_preserves_pool_on_bad_ca_file(
    tmp_path: Path,
) -> None:
    pool = RotatingBearerJsonClient(
        error_prefix="jira",
        service_label="Jira",
        base_url="https://jira.example",
        token="secret",
        ca_file=None,
        connect_timeout_seconds=2.0,
        request_timeout_seconds=5.0,
        max_response_bytes=4096,
    )
    await pool.open()
    initial = pool._client
    assert initial is not None
    try:
        pool.configure_runtime(
            "https://jira.example", "secret", str(tmp_path / "missing-ca.pem")
        )
        with pytest.raises(ServiceError) as exc_info:
            async with pool._lease_client():
                pass
        assert exc_info.value.code == "jira_tls_config"
        assert pool._client is initial
        assert pool._inflight == {}
    finally:
        await pool.close()
    assert initial.is_closed
