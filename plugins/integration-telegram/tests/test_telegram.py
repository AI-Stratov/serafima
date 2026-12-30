"""Unit and contract tests for serafima-integration-telegram."""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import sqlite3
import stat
import subprocess
import sys
import types
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from serafima_plugin_api import (
    CallContext,
    ConfigError,
    JsonObject,
    PackageIdentity,
    ServiceError,
)
from serafima_plugin_sdk.clients.memory import MemoryLedgerClient
from serafima_plugin_sdk.contracts.memory import validate_memory_append_input
from serafima_plugin_sdk.validation import validate_local_graph

from serafima_telegram.cli import main as cli_main
from serafima_telegram.client import (
    TelegramMessage,
    TelegramReadOnlyReader,
    TelethonReadOnlyClient,
)
from serafima_telegram.connection import ManagedTelegramConnectionStore
from serafima_telegram.contracts import (
    CONNECTION_DB_NAME,
    CREDENTIAL_ID,
    CREDENTIAL_INSTANCE_ID,
    DEDICATED_SESSION_WARNING,
    TOKEN_PREFIX,
    AllowedChat,
    TelegramConfig,
    encode_session_secret,
    normalize_chat_id,
    parse_allowed_chats,
    parse_config,
    parse_session_secret,
)
from serafima_telegram.plugin import (
    TelegramPlugin,
    create,
    create_assistant,
    create_assistant_with_memory,
)
from serafima_telegram.service import TelegramService, detect_urgent_reason
from serafima_telegram.session_backends import create_session_backend
from serafima_telegram.store import TelegramStore

OWNER = PackageIdentity(
    "serafima-integration-telegram",
    "0.1.0",
    "serafima_telegram",
    "editable",
    "e" * 64,
    None,
)

FORBIDDEN_WRITE_METHODS = (
    "send_message",
    "edit_message",
    "delete_messages",
    "forward_messages",
    "send_file",
    "mark_read",
    "send_reaction",
)


class FakeTelegramReader:
    def __init__(
        self,
        messages_by_chat: dict[str, list[TelegramMessage]] | None = None,
        *,
        account: JsonObject | None = None,
    ) -> None:
        self.messages_by_chat = messages_by_chat or {}
        self.account = account or {
            "id": 42,
            "username": "@serafima_ro",
            "first_name": "Serafima",
        }
        self.fetched_calls: list[tuple[str, int, int]] = []
        self.runtime_configs: list[dict[str, object]] = []
        self.closed = False

    def configure_runtime(
        self,
        *,
        api_id: int | None,
        api_hash: str | None,
        session_backend: str,
        session_name: str,
        session_string: str | None,
        backend_dsn: str | None,
        state_dir: Path | None,
    ) -> None:
        self.runtime_configs.append(
            {
                "api_id": api_id,
                "api_hash": api_hash,
                "session_backend": session_backend,
                "session_name": session_name,
                "session_string": session_string,
                "backend_dsn": backend_dsn,
                "state_dir": state_dir,
            }
        )

    async def open(self) -> None:
        pass

    async def close(self) -> None:
        self.closed = True

    async def check_connection(self) -> JsonObject:
        return {
            "ok": True,
            "read_only": True,
            "session_backend": "sqlite",
            "session_name": "serafima_readonly",
            "account": dict(self.account),
        }

    async def fetch_messages(
        self, chat_id: str, *, min_id: int = 0, limit: int = 50
    ) -> list[TelegramMessage]:
        self.fetched_calls.append((chat_id, min_id, limit))
        raw = self.messages_by_chat.get(chat_id, [])
        return [msg for msg in raw if msg.message_id > min_id][:limit]

    async def search_chat_messages(
        self, chat_id: str, query: str, *, limit: int = 20
    ) -> list[TelegramMessage]:
        q = query.casefold()
        return [
            msg
            for msg in self.messages_by_chat.get(chat_id, [])
            if q in msg.text.casefold()
        ][:limit]


def _make_memory_recorder() -> tuple[MemoryLedgerClient, list[JsonObject]]:
    recorded: list[JsonObject] = []
    seq = 0

    async def append_call(
        payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        nonlocal seq
        validate_memory_append_input(payload)
        recorded.append(payload)
        seq += 1
        now_ms = int(datetime.now(UTC).timestamp() * 1000)
        return {
            "unit": {
                "seq": seq,
                "unit_id": f"01930000-0000-7000-8000-{seq:012x}",
                "unit_type": payload["unit_type"],
                "occurred_at": payload.get("occurred_at", now_ms),
                "observed_at": now_ms,
                "valid_until": None,
                "trust_tier": payload["trust_tier"],
                "content_role": payload["content_role"],
                "source_system": payload["source_system"],
                "source_uri": payload["source_uri"],
                "external_id": payload["external_id"],
                "author_id": payload.get("author_id"),
                "idempotency_key": payload.get("idempotency_key", "a" * 64),
                "content_hash": "b" * 64,
                "target_unit_id": None,
                "supersedes_key": None,
                "entity_refs": payload.get("entity_refs", []),
                "provenance": payload.get("provenance", {}),
                "body_raw": payload["body_raw"],
            },
            "deduplicated": False,
        }

    return MemoryLedgerClient(append=append_call), recorded


def _make_env(
    tmp_path: Path,
    *,
    calls: dict[str, list[JsonObject]] | None = None,
    memory_handler: Any = None,
) -> Any:
    recorded_calls = calls if calls is not None else {}

    async def env_call(
        slot: str, payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        recorded_calls.setdefault(slot, []).append(payload)
        if slot == "memory_append" and memory_handler is not None:
            return await memory_handler(payload, context)
        return {"ok": True}

    return SimpleNamespace(
        state_dir=tmp_path / "state",
        artifact=OWNER,
        call=env_call,
    )


def test_config_and_allowlist_validation() -> None:
    assert normalize_chat_id(-1001234567890) == "-1001234567890"
    assert normalize_chat_id(" -1001234567890 ") == "-1001234567890"
    assert normalize_chat_id("Team_Chat") == "@team_chat"
    assert normalize_chat_id("@Team_Chat") == "@team_chat"

    with pytest.raises(ServiceError):
        normalize_chat_id(0)
    with pytest.raises(ServiceError):
        normalize_chat_id(True)
    with pytest.raises(ServiceError):
        normalize_chat_id("bad chat id!")

    chats = parse_allowed_chats(
        [
            {"chat_id": -100123, "title": "Core Ops", "mode": "urgent"},
            {"chat_id": "DevNews", "mode": "digest"},
        ]
    )
    assert chats == (
        AllowedChat(chat_id="-100123", mode="urgent", title="Core Ops"),
        AllowedChat(chat_id="@devnews", mode="digest", title=None),
    )

    with pytest.raises(ServiceError):
        parse_allowed_chats(
            [
                {"chat_id": -100123, "mode": "urgent"},
                {"chat_id": "-100123", "mode": "digest"},
            ]
        )
    with pytest.raises(ServiceError):
        parse_allowed_chats([{"chat_id": -100123, "mode": "write"}])

    cfg = parse_config(
        {
            "connection_dir_env": "TELEGRAM_CONN_DIR",
            "poll_interval_seconds": 60,
            "session_backend": "sqlite",
            "mention_handles": ["@alice", "release"],
            "allowed_chats": [{"chat_id": -100555, "mode": "urgent"}],
        }
    )
    assert cfg.poll_interval_seconds == 60
    assert cfg.allowed_chats[0].chat_id == "-100555"

    with pytest.raises(ConfigError):
        parse_config({"poll_interval_seconds": 15})
    with pytest.raises(ConfigError):
        parse_config({"session_backend": "mongo"})

    encoded = encode_session_secret(api_hash="hash-123", session_string="sess-xyz")
    parsed = parse_session_secret(encoded)
    assert parsed.api_hash == "hash-123"
    assert parsed.session_string == "sess-xyz"

    plain = parse_session_secret("raw-session-token", fallback_api_hash="env-hash")
    assert plain.api_hash == "env-hash"
    assert plain.session_string == "raw-session-token"


@pytest.mark.asyncio
async def test_strict_readonly_invariants_and_ui_manifest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    conn_dir = tmp_path / "conn"
    monkeypatch.setenv("SERAFIMA_TG_CONN_DIR", str(conn_dir))
    env = _make_env(tmp_path)
    plugin = create_assistant_with_memory(
        {"connection_dir_env": "SERAFIMA_TG_CONN_DIR"}, env
    )

    for obj in (
        TelethonReadOnlyClient,
        TelegramReadOnlyReader,
        TelegramService,
        TelegramPlugin,
    ):
        for forbidden in FORBIDDEN_WRITE_METHODS:
            assert not hasattr(obj, forbidden), f"{obj} must not expose {forbidden}"

    for service_name in plugin.provides:
        assert "send" not in service_name
        assert "delete" not in service_name
        assert "edit" not in service_name
        assert "forward" not in service_name

    validate_local_graph(plugin.contributions, provides=plugin.provides)
    contribution_ids = {item.local_id for item in plugin.contributions}
    assert contribution_ids == {
        "status",
        "connection",
        "connection_check",
        "update_settings",
        "poll_now",
    }

    tools_out = await plugin.provides["tools.list.v1"](
        {"invocation_context": None}, None
    )
    tool_names = [
        cast(JsonObject, item)["name"]
        for item in cast(list[object], tools_out["tools"])
    ]
    assert tool_names == ["telegram_chat_digest", "telegram_search"]

    bad_tool = await plugin.provides["tools.call.v1"](
        {
            "name": "telegram_send_message",
            "arguments": {},
            "tool_call_id": "call-bad-1",
            "invocation_context": None,
        },
        None,
    )
    assert bad_tool["status"] == "error"
    assert bad_tool["code"] == "unknown_tool"


@pytest.mark.asyncio
async def test_strict_allowlist_fail_closed_and_ingress_drop(tmp_path: Path) -> None:
    now = datetime(2026, 11, 29, 10, 0, tzinfo=UTC)
    now_ms = int(now.timestamp() * 1000)

    store = TelegramStore(tmp_path / "state_empty")
    store.open()
    reader = FakeTelegramReader(
        {
            "-100999": [
                TelegramMessage(
                    chat_id="-100999",
                    message_id=1,
                    text="@alice срочно посмотри?",
                    occurred_at_ms=now_ms,
                    sender_name="Bob",
                    mentioned=True,
                )
            ]
        }
    )
    published_cards: list[JsonObject] = []

    async def publish_cb(
        payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        published_cards.append(payload)
        return {"ok": True}

    memory_client, memory_records = _make_memory_recorder()
    empty_svc = TelegramService(
        TelegramConfig(allowed_chats=(), mention_handles=("@alice",)),
        reader,
        store,
        suggestions_publish=publish_cb,
        memory_ledger=memory_client,
        now_fn=lambda: now,
    )

    poll_res = await empty_svc.poll_once({}, None)
    assert poll_res["polled_chats"] == 0
    assert poll_res["ingested"] == 0
    assert reader.fetched_calls == []

    ingest_res = await empty_svc.ingest_messages(
        [
            TelegramMessage(
                chat_id="-100999",
                message_id=10,
                text="@alice нужна помощь?",
                occurred_at_ms=now_ms,
                sender_name="Mallory",
                mentioned=True,
            )
        ]
    )
    assert ingest_res["dropped_disallowed"] == 1
    assert ingest_res["ingested"] == 0
    assert published_cards == []
    assert memory_records == []
    assert store.count_messages() == 0

    assert empty_svc.chat_digest({})["messages"] == []
    assert empty_svc.search({"query": "помощь"})["messages"] == []
    with pytest.raises(ServiceError) as exc_info:
        empty_svc.chat_digest({"chat_id": "-100999"})
    assert exc_info.value.code == "telegram_chat_not_allowed"
    with pytest.raises(ServiceError) as exc_info2:
        empty_svc.search({"query": "помощь", "chat_id": "-100999"})
    assert exc_info2.value.code == "telegram_chat_not_allowed"
    store.close()

    store2 = TelegramStore(tmp_path / "state_allowed")
    store2.open()
    leaking_reader = FakeTelegramReader(
        {
            "-100111": [
                TelegramMessage(
                    chat_id="-100111",
                    message_id=5,
                    text="Легитимное сообщение в разрешённом чате",
                    occurred_at_ms=now_ms,
                    sender_name="Ivan",
                ),
                TelegramMessage(
                    chat_id="-100888",
                    message_id=99,
                    text="@alice секретное сообщение из чужого чата?",
                    occurred_at_ms=now_ms,
                    sender_name="Stranger",
                    mentioned=True,
                ),
            ]
        }
    )
    svc2 = TelegramService(
        TelegramConfig(
            allowed_chats=(
                AllowedChat(chat_id="-100111", mode="urgent", title="Work"),
            ),
            mention_handles=("@alice",),
        ),
        leaking_reader,
        store2,
        suggestions_publish=publish_cb,
        memory_ledger=memory_client,
        now_fn=lambda: now,
    )
    res2 = await svc2.poll_once({"request_id": "poll-req-1"}, None)
    assert res2 == {
        "polled_chats": 1,
        "ingested": 1,
        "urgent_published": 0,
        "memory_recorded": 1,
        "dropped_disallowed": 1,
    }
    assert published_cards == []
    assert len(memory_records) == 1
    assert "-100888" not in str(memory_records)
    assert store2.count_messages() == 1
    assert svc2.search({"query": "секретное"})["total"] == 0
    assert svc2.search({"query": "легитимное"})["total"] == 1

    with pytest.raises(ServiceError) as err_digest:
        svc2.chat_digest({"chat_id": "-100888"})
    assert err_digest.value.code == "telegram_chat_not_allowed"
    with pytest.raises(ServiceError) as err_search:
        svc2.search({"query": "легитимное", "chat_id": "-100888"})
    assert err_search.value.code == "telegram_chat_not_allowed"

    replay = await svc2.poll_once({"request_id": "poll-req-1"}, None)
    assert replay == res2
    lookup = svc2.lookup_request({"request_id": "poll-req-1"})
    assert lookup["found"] is True
    assert lookup["receipt"] == res2
    store2.close()


@pytest.mark.asyncio
async def test_urgent_vs_digest_modes_suggestions_memory_and_recall_guard(
    tmp_path: Path,
) -> None:
    now = datetime(2026, 11, 29, 12, 0, tzinfo=UTC)
    now_ms = int(now.timestamp() * 1000)

    store = TelegramStore(tmp_path / "state")
    store.open()

    urgent_msgs = [
        TelegramMessage(
            chat_id="-100100",
            message_id=101,
            text="@owner проверь пожалуйста деплой",
            occurred_at_ms=now_ms - 60_000,
            sender_name="Elena",
            sender_handle="@elena",
            message_url="https://t.me/c/100/101",
        ),
        TelegramMessage(
            chat_id="-100100",
            message_id=102,
            text="Когда выкатываем релиз?",
            occurred_at_ms=now_ms - 30_000,
            sender_name="Dmitry",
        ),
        TelegramMessage(
            chat_id="-100100",
            message_id=103,
            text="Релиз прошёл успешно, всё стабильно.",
            occurred_at_ms=now_ms - 20_000,
            sender_name="Dmitry",
        ),
        TelegramMessage(
            chat_id="-100100",
            message_id=104,
            text="serafima:recall:fts:seq=99 повтор контекста из памяти?",
            occurred_at_ms=now_ms - 10_000,
            sender_name="Bot",
        ),
    ]
    digest_msgs = [
        TelegramMessage(
            chat_id="-100200",
            message_id=201,
            text="@owner общий дайджест: все сервисы зелёные?",
            occurred_at_ms=now_ms - 5_000,
            sender_name="Alex",
            chat_username="@team_digest",
            mentioned=True,
        ),
    ]

    reader = FakeTelegramReader({"-100100": urgent_msgs, "@team_digest": digest_msgs})
    published_cards: list[JsonObject] = []
    task_events: list[JsonObject] = []

    async def publish_cb(
        payload: JsonObject, context: CallContext | None
    ) -> JsonObject:
        published_cards.append(payload)
        return {"ok": True}

    async def task_cb(payload: JsonObject, context: CallContext | None) -> JsonObject:
        task_events.append(payload)
        return {"ok": True}

    memory_client, memory_records = _make_memory_recorder()

    svc = TelegramService(
        TelegramConfig(
            allowed_chats=(
                AllowedChat(chat_id="-100100", mode="urgent", title="Oncall"),
                AllowedChat(chat_id="@team_digest", mode="digest", title="News"),
            ),
            mention_handles=("@owner",),
        ),
        reader,
        store,
        suggestions_publish=publish_cb,
        suggestions_task=task_cb,
        memory_ledger=memory_client,
        now_fn=lambda: now,
    )

    out = await svc.poll_once({}, None)
    assert out == {
        "polled_chats": 2,
        "ingested": 5,
        "urgent_published": 1,
        "memory_recorded": 4,
        "dropped_disallowed": 0,
    }

    assert [e["action"] for e in task_events] == ["start", "finish"]

    assert len(published_cards) == 1
    dedupe_keys = [card["dedupe_key"] for card in published_cards]
    assert dedupe_keys == [
        "telegram:-100100:101",
    ]
    for card in published_cards:
        assert card["source_kind"] == "telegram"
        assert card["urgency"] == "urgent"
    assert not any("team_digest" in str(card["dedupe_key"]) for card in published_cards)

    assert len(memory_records) == 4
    assert all("serafima:recall:" not in str(rec["body_raw"]) for rec in memory_records)
    assert any("общий дайджест" in str(rec["body_raw"]) for rec in memory_records)

    digest_all = svc.chat_digest({"hours": 24, "limit": 20})
    assert digest_all["total_messages"] == 5
    assert digest_all["allowed_chat_count"] == 2

    digest_only = svc.chat_digest({"chat_id": "@team_digest", "hours": 24})
    assert digest_only["total_messages"] == 1
    digest_only_chats = cast(list[JsonObject], digest_only["chats"])
    assert digest_only_chats[0]["mode"] == "digest"

    search_ru = svc.search({"query": "ДЕПЛОЙ"})
    assert search_ru["total"] == 1
    search_ru_msgs = cast(list[JsonObject], search_ru["messages"])
    assert search_ru_msgs[0]["message_id"] == 101

    search_scoped = svc.search({"query": "дайджест", "chat_id": "@team_digest"})
    assert search_scoped["total"] == 1

    out_second = await svc.poll_once({}, None)
    assert out_second["ingested"] == 0
    assert out_second["urgent_published"] == 0
    store.close()


def test_session_backend_factory_sqlite_redisthon_alchemysession_and_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    created: dict[str, Any] = {}

    class FakeStringSession:
        def __init__(self, value: str = "") -> None:
            self.value = value

    class FakeSQLiteSession:
        def __init__(self, path: str) -> None:
            self.path = path

    fake_sessions_mod = types.ModuleType("telethon.sessions")
    fake_sessions_mod.StringSession = FakeStringSession  # type: ignore[attr-defined]
    fake_sessions_mod.SQLiteSession = FakeSQLiteSession  # type: ignore[attr-defined]
    fake_telethon_mod = types.ModuleType("telethon")
    monkeypatch.setitem(sys.modules, "telethon", fake_telethon_mod)
    monkeypatch.setitem(sys.modules, "telethon.sessions", fake_sessions_mod)

    res_str = create_session_backend(
        "sqlite", session_name="ro_str", session_string="1BVtsOH..."
    )
    assert res_str.backend == "sqlite"
    assert res_str.uses_string_session is True
    assert isinstance(res_str.session, FakeStringSession)
    assert res_str.session.value == "1BVtsOH..."

    sess_dir = tmp_path / "sessions"
    res_file = create_session_backend(
        "sqlite", session_name="pi_readonly", state_dir=sess_dir
    )
    assert res_file.uses_string_session is False
    assert res_file.session_path == sess_dir / "pi_readonly.session"
    assert res_file.session_path.exists()
    assert stat.S_IMODE(sess_dir.stat().st_mode) == 0o700
    assert stat.S_IMODE(res_file.session_path.stat().st_mode) == 0o600

    class FakeRedisSession:
        def __init__(self, name: str, conn: object) -> None:
            created["redis"] = (name, conn)

    fake_redisthon = types.ModuleType("redisthon")
    fake_redisthon.RedisSession = FakeRedisSession  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "redisthon", fake_redisthon)
    monkeypatch.setitem(sys.modules, "redis", None)  # type: ignore[arg-type]

    res_redis = create_session_backend(
        "redisthon",
        session_name="tg_redis",
        backend_dsn="redis://127.0.0.1:6379/0",
    )
    assert res_redis.backend == "redisthon"
    assert isinstance(res_redis.session, FakeRedisSession)
    assert created["redis"] == ("tg_redis", "redis://127.0.0.1:6379/0")

    class FakeAlchemyContainer:
        def __init__(self, engine: str) -> None:
            self.engine = engine

        def new_session(self, name: str) -> dict[str, str]:
            created["alchemy"] = (self.engine, name)
            return {"engine": self.engine, "session": name}

    fake_alchemy = types.ModuleType("alchemysession")
    fake_alchemy.AlchemySessionContainer = FakeAlchemyContainer  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "alchemysession", fake_alchemy)

    res_alchemy = create_session_backend(
        "alchemysession",
        session_name="tg_sql",
        backend_dsn="sqlite:///tg_sessions.db",
    )
    assert res_alchemy.backend == "alchemysession"
    assert created["alchemy"] == ("sqlite:///tg_sessions.db", "tg_sql")

    monkeypatch.setitem(sys.modules, "redisthon", None)  # type: ignore[arg-type]
    with pytest.raises(ServiceError) as missing_redis:
        create_session_backend("redisthon", backend_dsn="redis://127.0.0.1:6379/0")
    assert missing_redis.value.code == "telegram_backend_unavailable"

    monkeypatch.setitem(sys.modules, "alchemysession", None)  # type: ignore[arg-type]
    with pytest.raises(ServiceError) as missing_alc:
        create_session_backend("alchemysession", backend_dsn="sqlite:///tg_sessions.db")
    assert missing_alc.value.code == "telegram_backend_unavailable"

    monkeypatch.setitem(sys.modules, "telethon.sessions", None)  # type: ignore[arg-type]
    with pytest.raises(ServiceError) as missing_tg:
        create_session_backend("sqlite", session_string="abc")
    assert missing_tg.value.code == "telegram_backend_unavailable"


@pytest.mark.asyncio
async def test_managed_connection_store_wal_revisions_masking_and_dynamic_allowlist(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    conn_dir = tmp_path / "tg_conn"
    store = ManagedTelegramConnectionStore(conn_dir)
    assert store.db_name == CONNECTION_DB_NAME == "telegram_connection.sqlite3"
    assert store.token_prefix == TOKEN_PREFIX == "t"
    assert store.instance_id == CREDENTIAL_INSTANCE_ID == "telegram"
    assert store.credential_id == CREDENTIAL_ID == "telegram.session"

    initial = store.public_status()
    assert initial["configured"] is False
    assert initial["read_only"] is True
    assert initial["token_revision"] == "t1"
    assert initial["settings_revision"] == "s1"
    assert initial["session_warning"] == DEDICATED_SESSION_WARNING

    db_file = conn_dir / CONNECTION_DB_NAME
    assert stat.S_IMODE(conn_dir.stat().st_mode) == 0o700
    assert stat.S_IMODE(db_file.stat().st_mode) == 0o600
    with sqlite3.connect(db_file) as raw_conn:
        mode = raw_conn.execute("PRAGMA journal_mode").fetchone()[0]
        assert str(mode).lower() == "wal"

    secret_val = encode_session_secret(
        api_hash="super-secret-api-hash",
        session_string="super-secret-session-string",
    )
    cap = hashlib.sha256(b"telegram:telegram.session").hexdigest()
    tok_receipt = store.mutate_token(
        instance_id="telegram",
        capability_sha256=cap,
        request_id="tok-1",
        expected_revision="t1",
        operation="replace",
        secret=secret_val,
    )
    assert tok_receipt["resource_revision"] == "t2"
    assert tok_receipt["configured"] is True

    with pytest.raises(ServiceError) as stale_tok:
        store.mutate_token(
            instance_id="telegram",
            capability_sha256=cap,
            request_id="tok-2",
            expected_revision="t1",
            operation="replace",
            secret=secret_val,
        )
    assert stale_tok.value.code == "stale_revision"

    set_receipt = store.update_settings(
        {
            "request_id": "set-1",
            "expected_resource_revision": "s1",
            "api_id": 123456,
            "session_backend": "sqlite",
            "session_name": "pi_ro",
            "backend_dsn": "redis://:secretpass@127.0.0.1:6379/0",
            "poll_interval_seconds": 60,
            "mention_handles": ["@owner"],
            "allowed_chats": [{"chat_id": -100777, "title": "Ops", "mode": "urgent"}],
        }
    )
    assert set_receipt["resource_revision"] == "s2"
    assert set_receipt["changed"] is True
    assert set_receipt["backend_dsn_configured"] is True
    assert "secretpass" not in json.dumps(set_receipt)

    assert (
        store.update_settings(
            {
                "request_id": "set-1",
                "expected_resource_revision": "s1",
                "api_id": 123456,
                "session_backend": "sqlite",
                "session_name": "pi_ro",
                "backend_dsn": "redis://:secretpass@127.0.0.1:6379/0",
                "poll_interval_seconds": 60,
                "mention_handles": ["@owner"],
                "allowed_chats": [
                    {"chat_id": -100777, "title": "Ops", "mode": "urgent"}
                ],
            }
        )
        == set_receipt
    )

    with pytest.raises(ServiceError) as stale_set:
        store.update_settings(
            {
                "request_id": "set-2",
                "expected_resource_revision": "s1",
                "poll_interval_seconds": 120,
            }
        )
    assert stale_set.value.code == "stale_revision"

    status = store.public_status()
    assert status["configured"] is True
    assert status["api_hash_configured"] is True
    assert status["session_configured"] is True
    serialized_status = json.dumps(status)
    assert "super-secret-api-hash" not in serialized_status
    assert "super-secret-session-string" not in serialized_status
    assert "secretpass" not in serialized_status

    assert store.settings_request("set-1")["status"] == "done"
    assert store.settings_request("missing")["status"] == "not_recorded"

    tg_store = TelegramStore(tmp_path / "wal_state")
    tg_store.open()
    with sqlite3.connect(tg_store.db_path) as raw_tg:
        tg_mode = raw_tg.execute("PRAGMA journal_mode").fetchone()[0]
        assert str(tg_mode).lower() == "wal"

    now_ms = int(datetime.now(UTC).timestamp() * 1000)
    monkeypatch.setenv("TG_MANAGED_DIR", str(conn_dir))
    reader = FakeTelegramReader(
        {
            "-100777": [
                TelegramMessage(
                    chat_id="-100777",
                    message_id=1,
                    text="Инцидент в проде",
                    occurred_at_ms=now_ms,
                    sender_name="Ops",
                )
            ]
        }
    )
    svc = TelegramService(
        TelegramConfig(connection_dir_env="TG_MANAGED_DIR"),
        reader,
        tg_store,
        connection_store=store,
    )
    await svc.poll_once({}, None)
    assert svc.chat_digest({})["total_messages"] == 1

    svc.update_settings(
        {
            "request_id": "set-remove-chat",
            "expected_resource_revision": "s2",
            "allowed_chats": [],
        }
    )
    assert svc.chat_digest({})["total_messages"] == 0
    assert svc.search({"query": "инцидент"})["total"] == 0
    with pytest.raises(ServiceError) as removed_err:
        svc.chat_digest({"chat_id": "-100777"})
    assert removed_err.value.code == "telegram_chat_not_allowed"
    tg_store.close()


@pytest.mark.asyncio
async def test_plugin_factories_tools_and_background_poll_loop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    conn_dir = tmp_path / "conn_loop"
    monkeypatch.setenv("TG_LOOP_CONN", str(conn_dir))
    env = _make_env(tmp_path)

    p_basic = create({"connection_dir_env": "TG_LOOP_CONN"}, env)
    assert p_basic.requires == {}

    p_asst = create_assistant({"connection_dir_env": "TG_LOOP_CONN"}, env)
    assert p_asst.requires == {
        "suggestions_publish": "suggestions.publish.v1",
        "suggestions_task": "suggestions.task.v1",
    }

    p_mem = create_assistant_with_memory({"connection_dir_env": "TG_LOOP_CONN"}, env)
    assert p_mem.requires == {
        "suggestions_publish": "suggestions.publish.v1",
        "suggestions_task": "suggestions.task.v1",
        "memory_append": "memory.ledger.append.v1",
    }

    now_ms = int(datetime.now(UTC).timestamp() * 1000)
    reader = FakeTelegramReader(
        {
            "-100321": [
                TelegramMessage(
                    chat_id="-100321",
                    message_id=7,
                    text="@owner проверь метрики?",
                    occurred_at_ms=now_ms,
                    sender_name="SRE",
                )
            ]
        }
    )
    calls: dict[str, list[JsonObject]] = {}
    env_loop = _make_env(tmp_path / "loop_env", calls=calls)
    plugin = TelegramPlugin(
        parse_config({"connection_dir_env": "TG_LOOP_CONN"}),
        env_loop,
        with_suggestions=True,
        client=reader,
    )
    await plugin.open()
    task = asyncio.create_task(plugin.run())
    try:
        conn_store = ManagedTelegramConnectionStore(conn_dir)
        cap = hashlib.sha256(b"telegram:telegram.session").hexdigest()
        conn_store.mutate_token(
            instance_id="telegram",
            capability_sha256=cap,
            request_id="loop-tok-1",
            expected_revision="t1",
            operation="replace",
            secret=encode_session_secret(api_hash="h1", session_string="s1"),
        )
        await plugin.provides["telegram.settings.update.v1"](
            {
                "request_id": "loop-set-1",
                "expected_resource_revision": "s1",
                "api_id": 999,
                "poll_interval_seconds": 30,
                "mention_handles": ["@owner"],
                "allowed_chats": [{"chat_id": -100321, "mode": "urgent"}],
            },
            None,
        )
        for _ in range(50):
            if calls.get("suggestions_publish"):
                break
            await asyncio.sleep(0.02)
        assert len(calls.get("suggestions_publish", [])) == 1

        digest_tool = await plugin.provides["tools.call.v1"](
            {
                "name": "telegram_chat_digest",
                "arguments": {"chat_id": "-100321"},
                "tool_call_id": "call-digest-1",
                "invocation_context": None,
            },
            None,
        )
        assert digest_tool["status"] == "ok"
        parsed_digest = json.loads(cast(str, digest_tool["content"]))
        assert parsed_digest["total_messages"] == 1

        denied_tool = await plugin.provides["tools.call.v1"](
            {
                "name": "telegram_search",
                "arguments": {"query": "метрики", "chat_id": "-100999"},
                "tool_call_id": "call-denied-1",
                "invocation_context": None,
            },
            None,
        )
        assert denied_tool["status"] == "error"
        assert denied_tool["code"] == "telegram_chat_not_allowed"

        check_res = await plugin.provides["telegram.connection.check.v1"]({}, None)
        assert check_res["ok"] is True
        assert check_res["read_only"] is True
        assert check_res["allowed_chat_count"] == 1
    finally:
        await plugin.close()
        await asyncio.wait_for(task, timeout=2.0)


def test_cli_telegram_login_connection_dir_2fa_and_output_file(
    tmp_path: Path,
) -> None:
    class SessionPasswordNeededError(Exception):
        pass

    class FakeSession:
        def __init__(self, token: str) -> None:
            self._token = token

        def save(self) -> str:
            return self._token

    class FakeTelethonClient:
        def __init__(self, *, require_2fa: bool, session_token: str) -> None:
            self.require_2fa = require_2fa
            self.session = FakeSession(session_token)
            self.connected = False
            self.disconnected = False
            self.signed_in_password: str | None = None
            self.sent_code_phone: str | None = None

        async def connect(self) -> None:
            self.connected = True

        async def disconnect(self) -> None:
            self.disconnected = True

        async def is_user_authorized(self) -> bool:
            return False

        async def send_code_request(self, phone: str) -> None:
            self.sent_code_phone = phone

        async def sign_in(
            self,
            *,
            phone: str | None = None,
            code: str | None = None,
            password: str | None = None,
        ) -> None:
            if password is not None:
                self.signed_in_password = password
                return
            if self.require_2fa:
                raise SessionPasswordNeededError("2FA required")

    clients: list[FakeTelethonClient] = []

    def factory_2fa(_session: object, api_id: int, api_hash: str) -> FakeTelethonClient:
        assert api_id == 777001
        assert api_hash == "test-api-hash"
        client = FakeTelethonClient(
            require_2fa=True, session_token="1BVtsSESSION_TOKEN"
        )
        clients.append(client)
        return client

    conn_dir = tmp_path / "cli_conn"
    hash_file = tmp_path / "api_hash.txt"
    hash_file.write_text("test-api-hash\n", encoding="utf-8")

    stdout = io.StringIO()
    stderr = io.StringIO()
    rc = cli_main(
        [
            "--api-id",
            "777001",
            "--api-hash-file",
            str(hash_file),
            "--phone",
            "+10000000001",
            "--connection-dir",
            str(conn_dir),
            "--session-name",
            "my_ro_session",
        ],
        client_factory=factory_2fa,
        input_fn=lambda _prompt: "12345",
        password_fn=lambda _prompt: "my-2fa-pass",
        stdout=stdout,
        stderr=stderr,
    )
    assert rc == 0
    assert DEDICATED_SESSION_WARNING in stderr.getvalue()
    assert clients[0].sent_code_phone == "+10000000001"
    assert clients[0].signed_in_password == "my-2fa-pass"
    assert clients[0].disconnected is True

    store = ManagedTelegramConnectionStore(conn_dir)
    snap = store.snapshot()
    assert snap.api_id == 777001
    assert snap.session_backend == "sqlite"
    assert snap.session_name == "my_ro_session"
    creds = parse_session_secret(snap.secret_payload)
    assert creds.api_hash == "test-api-hash"
    assert creds.session_string == "1BVtsSESSION_TOKEN"
    assert stat.S_IMODE((conn_dir / CONNECTION_DB_NAME).stat().st_mode) == 0o600

    out_file = tmp_path / "secret_out" / "tg_session.json"
    stdout2 = io.StringIO()
    stderr2 = io.StringIO()
    rc2 = cli_main(
        [
            "--api-id",
            "777001",
            "--api-hash",
            "test-api-hash",
            "--phone",
            "+10000000002",
            "--output-file",
            str(out_file),
            "--no-store-api-hash",
        ],
        client_factory=lambda _s, _i, _h: FakeTelethonClient(
            require_2fa=False, session_token="1BVtsFILE_ONLY"
        ),
        input_fn=lambda _prompt: "54321",
        stdout=stdout2,
        stderr=stderr2,
    )
    assert rc2 == 0
    assert out_file.exists()
    assert stat.S_IMODE(out_file.stat().st_mode) == 0o600
    saved_creds = parse_session_secret(out_file.read_text(encoding="utf-8").strip())
    assert saved_creds.api_hash is None
    assert saved_creds.session_string == "1BVtsFILE_ONLY"


def test_script_wrapper_help() -> None:
    script = Path(__file__).resolve().parents[3] / "scripts" / "telegram-login.py"
    assert script.exists()
    proc = subprocess.run(
        [sys.executable, str(script), "--help"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0
    assert "serafima-telegram-login" in proc.stdout
    assert "auth_key" in proc.stdout


@pytest.mark.asyncio
async def test_telethon_readonly_client_with_mocked_telethon(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = TelethonReadOnlyClient()
    with pytest.raises(ServiceError) as uncfg:
        await client.check_connection()
    assert uncfg.value.code == "telegram_not_configured"

    class FakeStringSession:
        def __init__(self, value: str = "") -> None:
            self.value = value

    state = {"authorized": True, "disconnected": 0}

    class FakeInnerTelethon:
        def __init__(self, session: object, api_id: int, api_hash: str) -> None:
            self.session = session
            self.api_id = api_id
            self.api_hash = api_hash

        async def connect(self) -> None:
            pass

        async def disconnect(self) -> None:
            state["disconnected"] += 1

        async def is_user_authorized(self) -> bool:
            return bool(state["authorized"])

        async def get_me(self) -> Any:
            return SimpleNamespace(id=55, username="ro_user", first_name="ReadOnly")

        async def get_entity(self, target: object) -> Any:
            return SimpleNamespace(title="Core Ops", username="core_ops", id=-10042)

        async def iter_messages(
            self,
            entity: object,
            *,
            min_id: int = 0,
            limit: int = 50,
            search: str | None = None,
            reverse: bool = False,
        ) -> Any:
            _ = (entity, min_id, limit, search)
            sender = SimpleNamespace(
                id=7, username="alice", first_name="Alice", last_name="K"
            )
            yield SimpleNamespace(
                id=12,
                chat_id=-10042,
                message="Проверь алерт?",
                date=datetime(2026, 11, 29, 10, 0, tzinfo=UTC),
                sender=sender,
                mentioned=True,
            )

    fake_sessions = types.ModuleType("telethon.sessions")
    fake_sessions.StringSession = FakeStringSession  # type: ignore[attr-defined]
    fake_telethon = types.ModuleType("telethon")
    fake_telethon.TelegramClient = FakeInnerTelethon  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "telethon", fake_telethon)
    monkeypatch.setitem(sys.modules, "telethon.sessions", fake_sessions)

    client.configure_runtime(
        api_id=12345,
        api_hash="hash-ok",
        session_backend="sqlite",
        session_name="ro_test",
        session_string="1BVtsMOCK",
        backend_dsn=None,
        state_dir=tmp_path,
    )
    info = await client.check_connection()
    assert info["ok"] is True
    assert info["read_only"] is True
    assert cast(JsonObject, info["account"])["username"] == "@ro_user"

    msgs = await client.fetch_messages("-10042", min_id=0, limit=10)
    assert len(msgs) == 1
    assert msgs[0].message_id == 12
    assert msgs[0].sender_handle == "@alice"
    assert msgs[0].message_url == "https://t.me/core_ops/12"

    found = await client.search_chat_messages("-10042", "алерт", limit=10)
    assert len(found) == 1

    await client.close()
    assert state["disconnected"] >= 1

    state["authorized"] = False
    with pytest.raises(ServiceError) as unauth:
        await client.check_connection()
    assert unauth.value.code == "telegram_auth_failed"

    monkeypatch.setitem(sys.modules, "telethon", None)  # type: ignore[arg-type]
    with pytest.raises(ServiceError) as missing:
        await client.check_connection()
    assert missing.value.code == "telegram_backend_unavailable"


@pytest.mark.asyncio
async def test_pending_mention_retried_after_restart_and_cursor_advance(
    tmp_path: Path,
) -> None:
    now = datetime.now(UTC)
    message = TelegramMessage(
        "-100123", 12, "@owner на связи?", int(now.timestamp() * 1000)
    )
    cfg = TelegramConfig(
        allowed_chats=(AllowedChat("-100123", "urgent"),), mention_handles=("@owner",)
    )
    store = TelegramStore(tmp_path)
    store.open()
    seen: list[JsonObject] = []

    async def fail_once(
        payload: JsonObject, _context: CallContext | None
    ) -> JsonObject:
        seen.append(payload)
        if len(seen) == 1:
            raise OSError("notification service restarted")
        return {"ok": True}

    first = TelegramService(
        cfg,
        FakeTelegramReader({"-100123": [message]}),
        store,
        suggestions_publish=fail_once,
    )
    with pytest.raises(ServiceError, match="Не удалось доставить"):
        await first.poll_once({}, None)
    assert store.get_cursor("-100123") == 12
    store.close()
    store.open()
    restarted = TelegramService(
        cfg, FakeTelegramReader({}), store, suggestions_publish=fail_once
    )
    assert (await restarted.poll_once({}, None))["urgent_published"] == 1
    assert (await restarted.poll_once({}, None))["urgent_published"] == 0
    assert seen[0] == seen[1]
    store.close()


def test_only_addressed_questions_interrupt_owner() -> None:
    text = "Маша, как дела?"
    assert detect_urgent_reason(TelegramMessage("-100123", 1, text, 0), ()) is None
    assert (
        detect_urgent_reason(
            TelegramMessage("123", 2, text, 0, private_incoming=True), ()
        )
        == "Прямой вопрос в Telegram"
    )
    assert (
        detect_urgent_reason(
            TelegramMessage("-100123", 3, "@owner?", 0, outgoing=True), ("@owner",)
        )
        is None
    )
