from __future__ import annotations

import asyncio
import copy
import sqlite3
import subprocess
from pathlib import Path
from typing import cast

import pytest
from serafima_plugin_api import ConfigError, JsonObject, ServiceError
from serafima_plugin_api.context import canonical_json
from serafima_plugin_sdk import (
    WorkFailureClient,
    failure_event_id_from_ref,
    validate_execute_output,
    work_failure_id,
    work_failure_snapshot_sha256,
)

from conftest import CONFIG, CONTEXT, TARGET, EnvStub, event_payload, sc_payload
from serafima_assistant.context import SOURCE_PROMPT, process_turn
from serafima_assistant.failures import accept_failure
from serafima_assistant.history import get_v3, history_v3
from serafima_assistant.plugin import create_ar_origin, create_outcomes_origin
from serafima_assistant.results import accept_event
from serafima_assistant.schema import SCHEMA_V3
from serafima_assistant.store import ConversationStore, StoreError
from serafima_assistant.triggers import canonical_list_bytes, sha256_hex, turn_group


def source(code: str = "repair_exhausted", conversation_id: str = "a") -> JsonObject:
    work_ref: JsonObject = {"provider_instance_id": "work_ar", "work_id": "work_1"}
    snapshot: JsonObject = {
        "work_ref": work_ref,
        "admission": {
            "key": {"issuer_instance_id": "report", "launch_id": "a" * 64},
            "work_ref": work_ref,
            "intent_sha256": "b" * 64,
        },
        "goal": "Проверить проект",
        "phase": "failed",
        "reason": {
            "code": code,
            "message": "Непроверенный текст источника [[/private/path:51]]",
            "details": {},
        },
        "assistant_return": {
            "conversation_ref": {
                "provider_instance_id": "assistant",
                "conversation_id": conversation_id,
            },
            "reply_to": dict(TARGET),
        },
    }
    ref: JsonObject = {
        "work_ref": work_ref,
        "failure_id": work_failure_id(work_ref),
        "sha256": work_failure_snapshot_sha256(snapshot),
    }
    return {
        "failure_ref": ref,
        **{key: value for key, value in snapshot.items() if key != "work_ref"},
    }


def event(read: JsonObject) -> JsonObject:
    ref = cast(JsonObject, read["failure_ref"])
    return {
        "event_id": failure_event_id_from_ref(ref),
        "failure_ref": ref,
        **cast(JsonObject, read["assistant_return"]),
    }


def reader(
    read: JsonObject, calls: list[JsonObject] | None = None
) -> WorkFailureClient:
    async def invoke(payload: JsonObject, context: object) -> JsonObject:
        if calls is not None:
            calls.append(payload)
        return copy.deepcopy(read)

    return WorkFailureClient(invoke)


class Forbidden:
    async def collect(self, *args: object) -> JsonObject:
        raise AssertionError("failure вызвал context")

    async def execute(self, *args: object) -> JsonObject:
        raise AssertionError("failure вызвал модель")


async def process(
    store: ConversationStore, turn_id: str, conversation_id: str = "a"
) -> JsonObject:
    return await process_turn(
        store,
        conversation_id,
        turn_id,
        execution=None,
        max_active_conversations=2,
        source_prompt=SOURCE_PROMPT,
        max_history_turns=8,
        max_context_chars=4000,
        max_prepared_chars=24000,
        context_client=Forbidden(),
        agent_client=Forbidden(),
        reaction_agent_client=Forbidden(),
        context=None,
        register_cancel_event=lambda: None,
    )


@pytest.mark.asyncio
async def test_failure_is_frozen_ordinary_turn_without_model_and_repeats(
    tmp_path: Path,
) -> None:
    store = ConversationStore(tmp_path, "assistant")
    store.ensure("a")
    read = source()
    calls: list[JsonObject] = []
    receipt = await accept_failure(store, reader(read, calls), event(read))
    row = store.get_turn("a", receipt["turn_id"])
    assert row.source_kind == "work_failure" and row.state == "queued"
    assert row.input_id is None and row.event_id is None
    assert row.accepted_seq == 1 and row.execution_seq is None
    assert store._conn.execute("SELECT COUNT(*) FROM result_events").fetchone()[0] == 0
    assert await process(store, receipt["turn_id"]) == {
        "conversation_id": "a",
        "turn_id": receipt["turn_id"],
        "state": "answered",
    }
    row = store.get_turn("a", receipt["turn_id"])
    assert row.handoff == "pending" and row.execution_seq == 1
    assert row.body["output"]["model_calls"] == row.body["output"]["tool_calls"] == 0
    validate_execute_output(row.body["output"], "output")
    text = row.body["reply"]["text"]
    assert "Готового результата нет" in text and "исправлений" in text
    assert "/private/path" not in text and "Непроверенный" not in text
    assert turn_group(row) == row.body["output"]["appended_messages"]
    assert all(message["role"] == "assistant" for message in turn_group(row))
    before = canonical_json(row.body)
    await process(store, receipt["turn_id"])
    assert canonical_json(store.get_turn("a", receipt["turn_id"]).body) == before
    store.close()
    store = ConversationStore(tmp_path, "assistant")
    try:
        assert await accept_failure(store, reader({}, calls), event(read)) == receipt
        assert len(calls) == 1
        assert store.get_turn("a", receipt["turn_id"]).body["reply"]["text"] == text
        assert (
            len(
                history_v3(
                    store,
                    {"conversation_id": "a", "limit": 10, "before_entry_seq": None},
                )["entries"]
            )
            == 1
        )
        trigger = get_v3(
            store, {"conversation_id": "a", "turn_id": receipt["turn_id"]}
        )["trigger"]
        assert (
            trigger["source_kind"] == "work_failure"
            and trigger["failure_ref"] == read["failure_ref"]
        )
        assert "accepted_result_ref" not in trigger
    finally:
        store.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "variant,code",
    [
        ("provider", "failure_target_mismatch"),
        ("unknown", "conversation_not_found"),
        ("target", "failure_target_mismatch"),
        ("hash", "work_protocol_error"),
        ("ref", "work_protocol_error"),
        ("phase", "work_protocol_error"),
    ],
)
async def test_failure_rejects_invalid_source_or_target(
    tmp_path: Path, variant: str, code: str
) -> None:
    store = ConversationStore(tmp_path, "assistant")
    store.ensure("a")
    store.ensure("b")
    read = source()
    payload = event(read)
    if variant == "provider":
        payload["conversation_ref"]["provider_instance_id"] = "other"
    elif variant == "unknown":
        payload["conversation_ref"]["conversation_id"] = "unknown"
    elif variant == "target":
        payload["reply_to"] = {"route": "fixture", "destination": "other"}
    elif variant == "hash":
        read["reason"]["message"] = "changed"
    elif variant == "ref":
        read = source("execution_failed")
    elif variant == "phase":
        read["phase"] = "blocked"
    with pytest.raises(ServiceError) as caught:
        await accept_failure(store, reader(read), payload)
    assert caught.value.code == code
    assert store._conn.execute("SELECT COUNT(*) FROM turns").fetchone()[0] == 0
    assert store._conn.execute("SELECT COUNT(*) FROM failure_events").fetchone()[0] == 0
    store.close()


@pytest.mark.asyncio
async def test_duplicate_changed_event_conflicts_and_unknown_read_can_retry(
    tmp_path: Path,
) -> None:
    store = ConversationStore(tmp_path, "assistant")
    store.ensure("a")
    read = source()
    payload = event(read)

    async def unavailable(payload: JsonObject, context: object) -> JsonObject:
        raise ServiceError("unavailable", "fixture ACK unknown", {})

    with pytest.raises(ServiceError, match="ACK unknown"):
        await accept_failure(store, WorkFailureClient(unavailable), payload)
    assert not store.has_work_failures()
    receipt = await accept_failure(store, reader(read), payload)
    changed = copy.deepcopy(payload)
    changed["reply_to"] = {"route": "fixture", "destination": "other"}
    with pytest.raises(ServiceError) as caught:
        await accept_failure(store, reader({}), changed)
    assert caught.value.code == "failure_event_conflict"
    assert await accept_failure(store, reader({}), payload) == receipt
    store.close()


@pytest.mark.asyncio
async def test_fifo_cancel_and_failure_context_neighbor(tmp_path: Path) -> None:
    store = ConversationStore(tmp_path, "assistant")
    store.ensure("a")
    store.ensure("b")
    user = store.admit(sc_payload())["turn_id"]
    read = source()
    receipt = await accept_failure(store, reader(read), event(read))
    later = store.admit(sc_payload(input_id="later"))["turn_id"]
    with pytest.raises(ServiceError) as caught:
        await process(store, receipt["turn_id"])
    assert caught.value.code == "assistant_not_next"
    store.cancel("a", user)
    await process(store, receipt["turn_id"])
    store.claim("a", later, None, 2)
    basis = store.get_turn("a", later).body["context_basis"]
    assert [(item["source_kind"], item["state"]) for item in basis["sources"]] == [
        ("work_failure", "answered")
    ]
    store.finish("a", later, state="cancelled")
    read_b = source(conversation_id="b")
    # Another failure belongs to a different work, not a retarget of the same event.
    read_b["failure_ref"]["work_ref"]["work_id"] = "work_2"
    read_b["admission"]["work_ref"]["work_id"] = "work_2"
    ref = read_b["failure_ref"]
    ref["failure_id"] = work_failure_id(ref["work_ref"])
    ref["sha256"] = work_failure_snapshot_sha256(
        {
            "work_ref": ref["work_ref"],
            **{k: v for k, v in read_b.items() if k != "failure_ref"},
        }
    )
    receipt_b = await accept_failure(store, reader(read_b), event(read_b))
    store.cancel("b", receipt_b["turn_id"])
    assert (await process(store, receipt_b["turn_id"], "b"))["state"] == "cancelled"
    assert store.get_turn("b", receipt_b["turn_id"]).execution_seq is None
    assert store.get_turn("b", receipt_b["turn_id"]).body["reply"] is None
    store.close()


def v3_copy(state: Path, target: Path) -> dict[str, list[tuple]]:
    tables = ("conversations", "result_events", "turns")
    with (
        sqlite3.connect(state / "conversation.sqlite3") as current,
        sqlite3.connect(target / "conversation.sqlite3") as old,
    ):
        for sql in SCHEMA_V3:
            old.execute(sql)
        rows = {}
        for table in tables:
            columns = [row[1] for row in old.execute(f"PRAGMA table_info({table})")]
            values = current.execute(
                f"SELECT {','.join(columns)} FROM {table}"
            ).fetchall()
            old.executemany(
                f"INSERT INTO {table} ({','.join(columns)}) VALUES ({','.join('?' for _ in columns)})",
                values,
            )
            rows[table] = values
        old.execute("PRAGMA user_version=3")
        return rows


@pytest.mark.asyncio
async def test_populated_v3_migration_preserves_rows_ids_hashes_handoffs(
    tmp_path: Path,
) -> None:
    from conftest import work_stub
    from serafima_plugin_sdk import WorkClient

    state = tmp_path / "current"
    target = tmp_path / "old"
    target.mkdir()
    store = ConversationStore(state, "assistant")
    store.ensure("a")
    user = store.admit(sc_payload())["turn_id"]
    store.claim("a", user, None, 2)
    messages = [
        {"role": "system", "content": SOURCE_PROMPT},
        {"role": "user", "content": "текст"},
    ]
    store.save_materialization(
        "a",
        user,
        {
            "blocks": [],
            "used_source_turn_ids": [],
            "prepared_messages": messages,
            "prepared_sha256": sha256_hex(canonical_list_bytes(messages)),
        },
    )
    store.finish(
        "a",
        user,
        state="answered",
        output={
            "text": "Сохранённый ответ",
            "appended_messages": [
                {"role": "assistant", "content": "Сохранённый ответ", "tool_calls": []}
            ],
            "model_calls": 1,
            "tool_calls": 0,
        },
    )
    store.save_delivery(
        "a", user, handoff="offering", receipt=None, delivery_error=None
    )
    store.save_delivery("a", user, handoff="unknown", receipt=None, delivery_error=None)
    accepted = await accept_event(store, WorkClient(work_stub([])), event_payload())
    store.admit(sc_payload(input_id="interrupt", mode="interrupt", target_turn_id=user))
    store.close()
    before = v3_copy(state, target)
    migrated = ConversationStore(target, "assistant")
    assert migrated._conn.execute("PRAGMA user_version").fetchone()[0] == 4
    with sqlite3.connect(state / "conversation.sqlite3") as original:
        for table, expected in before.items():
            columns = [
                row[1]
                for row in original.execute(f"PRAGMA table_info({table})")
                if row[1] != "failure_event_id"
            ]
            assert [
                tuple(row)
                for row in migrated._conn.execute(
                    f"SELECT {','.join(columns)} FROM {table}"
                )
            ] == expected
    assert migrated.get_turn("a", accepted["turn_id"]).source_kind == "work_result"
    assert not migrated.has_work_failures()
    migrated.close()
    reopened = ConversationStore(target, "assistant")
    reopened.close()


def test_v3_migration_rolls_back_after_rebuild_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import serafima_assistant.schema as schema

    state = tmp_path / "current"
    target = tmp_path / "old"
    target.mkdir()
    store = ConversationStore(state, "assistant")
    store.ensure("a")
    store.admit(sc_payload())
    store.close()
    v3_copy(state, target)
    db = target / "conversation.sqlite3"
    before = db.read_bytes()
    check = schema.check_schema

    def fail_after_rebuild(conn: sqlite3.Connection, version: int) -> None:
        check(conn, version)
        if version == 4:
            raise ValueError("fixture after rebuild")

    monkeypatch.setattr(schema, "check_schema", fail_after_rebuild)
    with pytest.raises(StoreError, match="after rebuild"):
        ConversationStore(target, "assistant")
    assert db.read_bytes() == before
    with sqlite3.connect(db) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 3
        assert conn.execute("SELECT COUNT(*) FROM turns").fetchone()[0] == 1
        assert (
            conn.execute(
                "SELECT 1 FROM sqlite_master WHERE name='failure_events'"
            ).fetchone()
            is None
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("seam", ["claim", "finish"])
async def test_process_death_inside_failure_transaction_leaves_queued(
    tmp_path: Path, seam: str
) -> None:
    store = ConversationStore(tmp_path, "assistant")
    store.ensure("a")
    read = source()
    receipt = await accept_failure(store, reader(read), event(read))
    store.close()
    script = """import os,sys
from pathlib import Path
from serafima_assistant.store import ConversationStore
s=ConversationStore(Path(sys.argv[1]),'assistant')
seam=sys.argv[3]
if seam=='claim':
 s._finish=lambda *a,**k:os._exit(71)
else:
 f=s._finish
 def die(*a,**k):
  f(*a,**k)
  os._exit(72)
 s._finish=die
s.finish_failure('a',sys.argv[2],None,2,source_prompt='test',max_history_turns=8,max_context_chars=4000,max_prepared_chars=24000)
"""
    import sys

    result = subprocess.run(
        [sys.executable, "-c", script, str(tmp_path), receipt["turn_id"], seam],
        timeout=10,
    )
    assert result.returncode == (71 if seam == "claim" else 72)
    store = ConversationStore(tmp_path, "assistant")
    assert store.get_turn("a", receipt["turn_id"]).state == "queued"
    assert store.get_turn("a", receipt["turn_id"]).execution_seq is None
    await process(store, receipt["turn_id"])
    assert len(store.pending_replies()) == 1
    assert store._conn.execute(
        "SELECT context_revision,last_execution_seq FROM conversations WHERE conversation_id='a'"
    ).fetchone()[:] == (1, 1)
    store.close()


@pytest.mark.asyncio
async def test_new_factory_delivery_and_legacy_reopen_fail_closed(
    tmp_path: Path,
) -> None:
    read = source()

    async def invoke_source(payload: JsonObject, context: object) -> JsonObject:
        return read

    async def forbidden(payload: JsonObject, context: object) -> JsonObject:
        raise AssertionError("model/tool/context called")

    env = EnvStub(
        tmp_path,
        {
            "failure_source": invoke_source,
            "agent": forbidden,
            "reaction_agent": forbidden,
            "context": forbidden,
        },
    )
    plugin = create_outcomes_origin(CONFIG, env)
    await plugin.open()
    plugin._store.ensure("a")
    receipt = await plugin.provides["assistant.failure.accept.v1"](event(read), CONTEXT)
    assert plugin._wake.is_set()
    await plugin.provides["assistant.process.v1"](
        {"conversation_id": "a", "turn_id": receipt["turn_id"]}, CONTEXT
    )
    assert plugin._wake_delivery.is_set()
    row = plugin._store.pending_replies()[0]
    plugin._store.save_delivery(
        "a", row.turn_id, handoff="offering", receipt=None, delivery_error=None
    )
    plugin._store.save_delivery(
        "a", row.turn_id, handoff="unknown", receipt=None, delivery_error=None
    )
    assert (
        await plugin.provides["assistant.history.v3"](
            {"conversation_id": "a", "before_entry_seq": None, "limit": 10}, CONTEXT
        )
    )["entries"][0]["text"] == row.body["reply"]["text"]
    await plugin.close()
    legacy = create_ar_origin(CONFIG, env)
    with pytest.raises(ConfigError, match="ошибках работ"):
        await legacy.open()
    reopened = create_outcomes_origin(CONFIG, env)
    await reopened.open()
    assert (
        await reopened.provides["assistant.failure.accept.v1"](event(read), CONTEXT)
        == receipt
    )
    assert reopened._store.get_turn("a", row.turn_id).handoff == "unknown"
    await reopened.close()


@pytest.mark.asyncio
async def test_failure_accept_transaction_rolls_back_receipt_with_turn_insert(
    tmp_path: Path,
) -> None:
    store = ConversationStore(tmp_path, "assistant")
    store.ensure("a")
    read = source()
    store._conn.execute(
        "CREATE TRIGGER reject_failure BEFORE INSERT ON turns WHEN NEW.source_kind='work_failure' BEGIN SELECT RAISE(ABORT,'fixture admission failed'); END"
    )
    with pytest.raises(StoreError, match="admission failed"):
        await accept_failure(store, reader(read), event(read))
    assert not store.has_work_failures()
    assert store.list_turns("a", None, 10) == []
    assert (
        store._conn.execute(
            "SELECT last_accepted_seq FROM conversations WHERE conversation_id='a'"
        ).fetchone()[0]
        == 0
    )
    store._conn.execute("DROP TRIGGER reject_failure")
    receipt = await accept_failure(store, reader(read), event(read))
    assert receipt["accepted_seq"] == 1
    store.close()


@pytest.mark.asyncio
async def test_concurrent_duplicate_source_reads_admit_once(tmp_path: Path) -> None:
    store = ConversationStore(tmp_path, "assistant")
    store.ensure("a")
    read = source()
    ready = asyncio.Event()
    reads = 0

    async def invoke(payload: JsonObject, context: object) -> JsonObject:
        nonlocal reads
        reads += 1
        if reads == 2:
            ready.set()
        await ready.wait()
        return copy.deepcopy(read)

    receipts = await asyncio.wait_for(
        asyncio.gather(
            accept_failure(store, WorkFailureClient(invoke), event(read)),
            accept_failure(store, WorkFailureClient(invoke), event(read)),
        ),
        2,
    )
    assert receipts[0] == receipts[1]
    assert len(store.list_turns("a", None, 10)) == 1
    store.close()


@pytest.mark.asyncio
async def test_owned_scheduler_delivers_failure_without_manual_process_or_model(
    tmp_path: Path,
) -> None:
    from serafima_assistant.replies import intent_sha256

    read = source("unknown_terminal_reason")
    delivered = asyncio.Event()
    offers: list[JsonObject] = []

    async def invoke_source(payload: JsonObject, context: object) -> JsonObject:
        return read

    async def forbidden(payload: JsonObject, context: object) -> JsonObject:
        raise AssertionError("model/tool/context called")

    async def offer(payload: JsonObject, context: object) -> JsonObject:
        offers.append(payload)
        delivered.set()
        return {
            "message_id": payload["message_id"],
            "handoff": "accepted",
            "channel": "not_observed",
            "intent_sha256": intent_sha256(payload),
            "receipt_ref": "fixture:receipt",
        }

    env = EnvStub(
        tmp_path,
        {
            "failure_source": invoke_source,
            "agent": forbidden,
            "reaction_agent": forbidden,
            "context": forbidden,
            "delivery_offer": offer,
            "delivery_lookup": forbidden,
        },
    )
    plugin = create_outcomes_origin(CONFIG, env)
    env._callers["process"] = plugin.provides["assistant.process.v1"]
    await plugin.open()
    plugin._store.ensure("a")
    task = asyncio.create_task(plugin.run())
    try:
        receipt = await plugin.provides["assistant.failure.accept.v1"](
            event(read), CONTEXT
        )
        await asyncio.wait_for(delivered.wait(), 2)
        row = plugin._store.get_turn("a", receipt["turn_id"])
        assert row.state == "answered" and row.handoff == "accepted"
        assert "Работа завершилась с ошибкой" in row.body["reply"]["text"]
        assert (
            row.body["output"]["model_calls"] == row.body["output"]["tool_calls"] == 0
        )
        assert (
            await plugin.provides["assistant.failure.accept.v1"](event(read), CONTEXT)
            == receipt
        )
        await asyncio.sleep(0)
        assert len(offers) == 1
        assert (
            "assistant.get.v2" not in plugin.provides
            and "assistant.history.v2" not in plugin.provides
        )
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await plugin.close()


@pytest.mark.asyncio
async def test_frozen_failure_text_survives_template_change_and_reopen(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = ConversationStore(tmp_path, "assistant")
    store.ensure("a")
    read = source()
    receipt = await accept_failure(store, reader(read), event(read))
    frozen = store.get_failure_event(receipt["event_id"])["message_text"]
    store.close()
    monkeypatch.setattr(
        "serafima_assistant.store.failure_text", lambda _: "Новый текст шаблона"
    )
    store = ConversationStore(tmp_path, "assistant")
    await process(store, receipt["turn_id"])
    assert store.get_turn("a", receipt["turn_id"]).body["reply"]["text"] == frozen
    assert await accept_failure(store, reader({}), event(read)) == receipt
    store.close()


@pytest.mark.asyncio
async def test_real_user_after_reopened_failure_reaches_v1_agent_with_truthful_history(
    tmp_path: Path,
) -> None:
    from serafima_plugin_sdk import AgentV1Client, ScopedAssistantContextClient

    state = tmp_path / "state"
    store = ConversationStore(state, "assistant")
    store.ensure("a")
    read = source()
    receipt = await accept_failure(store, reader(read), event(read))
    await process(store, receipt["turn_id"])
    notice = store.get_turn("a", receipt["turn_id"]).body["reply"]["text"]
    store.close()
    store = ConversationStore(state, "assistant")
    turn = store.admit(sc_payload(input_id="after-failure", text="Что произошло?"))[
        "turn_id"
    ]
    inputs: list[JsonObject] = []

    async def collect(payload: JsonObject, context: object) -> JsonObject:
        return {"blocks": []}

    async def agent(payload: JsonObject, context: object) -> JsonObject:
        inputs.append(payload)
        return {
            "text": "Проверенного результата нет",
            "appended_messages": [
                {
                    "role": "assistant",
                    "content": "Проверенного результата нет",
                    "tool_calls": [],
                }
            ],
            "model_calls": 1,
            "tool_calls": 0,
        }

    outcome = await process_turn(
        store,
        "a",
        turn,
        execution=None,
        max_active_conversations=2,
        source_prompt=SOURCE_PROMPT,
        max_history_turns=8,
        max_context_chars=4000,
        max_prepared_chars=24000,
        context_client=ScopedAssistantContextClient(collect),
        agent_client=AgentV1Client(agent),
        reaction_agent_client=Forbidden(),
        context=None,
        register_cancel_event=lambda: None,
    )
    assert outcome["state"] == "answered"
    assert len(inputs) == 1
    assert inputs[0]["messages"][1:] == [
        {"role": "assistant", "content": notice, "tool_calls": []},
        {"role": "user", "content": "Что произошло?"},
    ]
    assert inputs[0]["invocation_context"]["turn_id"] == turn
    row = store.get_turn("a", turn)
    assert row.body["context_basis"]["sources"][0]["source_kind"] == "work_failure"
    assert row.body["context_materialization"]["used_source_turn_ids"] == [
        receipt["turn_id"]
    ]
    store.close()
    reopened = ConversationStore(state, "assistant")
    assert reopened.get_turn("a", turn).state == "answered"
    reopened.close()
