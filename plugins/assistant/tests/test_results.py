from __future__ import annotations

import hashlib
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import cast

import pytest
from serafima_plugin_api import JsonObject, ServiceError
from serafima_plugin_api.context import canonical_json
from serafima_plugin_sdk import ARAssistantClient, WorkClient

from conftest import (
    CONTEXT,
    RESULT_GOAL,
    RESULT_TEXT,
    TARGET,
    ensure_submit,
    event_payload,
    make_plugin,
    result_ref,
    sc_payload,
    stub_context,
    work_stub,
)
from serafima_assistant.results import accept_event
from serafima_assistant.store import ConversationStore, StoreError

pytestmark = pytest.mark.asyncio

INSTANCE = "assistant"

GOLDEN_EVENT_ID = "work_ar:work_1:result_1"
GOLDEN_REF_SHA = "2309994801cb9d708708049c4d9fe91a2efd4feb63499212cde56f1aebb3743b"
GOLDEN_PAYLOAD_SHA = "981bc6e2c511680ef4551a2e9e35d49979d15786c5a14ba697d2d567338a0c72"

EXCERPT_VECTORS: list[dict[str, object]] = [
    {
        "id": "6000",
        "unit": "я🦉",
        "repeat": 3000,
        "suffix": "",
        "ref_sha256": "07691f8b8b78c64ed8103c3d9b181727ad0878b3e3eff1660a922707a1ee1aa6",
        "omitted": 0,
        "payload_sha256": "7f1f3ac50766cbd66d9b775472fee8fcc716c72ed679a60e9a05649c33cf107e",
    },
    {
        "id": "6001",
        "unit": "я🦉",
        "repeat": 3000,
        "suffix": "x",
        "ref_sha256": "a9f1d6a14e6a7ab1bf9ec76f7000db8202d81de02b4ffd976211c0419ca55161",
        "omitted": 1,
        "payload_sha256": "2cd0a145f369b7dad90b933ceca0887272d486877cde5a4ffc4db5f91bb3fcb8",
    },
    {
        "id": "64000",
        "unit": "я🦉",
        "repeat": 32000,
        "suffix": "",
        "ref_sha256": "2feb9af36b74a93c9a3e8813bcc6cc755cc7cc5296f2c122d357cf621c91fac5",
        "omitted": 58000,
        "payload_sha256": "7ca98e9d205ef38e5394f0fa78cb40fe521414a202522053eac6e49ee2cefe90",
    },
]


@pytest.fixture
def sc(tmp_path: Path) -> Iterator[ConversationStore]:
    store = ConversationStore(tmp_path / "state", INSTANCE)
    yield store
    store.close()


def state_dir(tmp_path: Path) -> Path:
    return tmp_path / "state"


def work(reads: list[JsonObject], **kwargs: object) -> WorkClient:
    return WorkClient(work_stub(reads, **kwargs))  # type: ignore[arg-type]


async def accept_ok(
    sc: ConversationStore, payload: JsonObject, reads: list
) -> JsonObject:
    return await accept_event(sc, work(reads), payload)


async def test_accept_creates_queued_work_result_turn(
    tmp_path: Path, sc: ConversationStore
) -> None:
    sc.ensure("a")
    user = sc.admit(sc_payload(input_id="i1"))["turn_id"]
    payload = event_payload()
    reads: list[JsonObject] = []
    receipt = await accept_ok(sc, payload, reads)
    assert receipt == {
        "event_id": GOLDEN_EVENT_ID,
        "event_sha256": hashlib.sha256(
            canonical_json(payload).encode("utf-8")
        ).hexdigest(),
        "conversation_ref": {"provider_instance_id": INSTANCE, "conversation_id": "a"},
        "accepted_result_ref": result_ref(),
        "turn_id": receipt["turn_id"],
        "accepted_seq": 2,
    }
    assert len(reads) == 1
    row = sc.get_turn_by_event(GOLDEN_EVENT_ID)
    assert row is not None
    assert row.turn_id == receipt["turn_id"]
    assert row.source_kind == "work_result"
    assert row.input_id is None
    assert row.event_id == GOLDEN_EVENT_ID
    assert row.state == "queued"
    assert row.handoff == "none"
    assert row.accepted_seq == 2
    assert row.execution_seq is None
    assert row.requested_mode == "queued"
    assert row.effective_mode == "queued"
    assert row.interrupt_target_turn_id is None
    assert row.admission_result == "queued"
    assert set(row.body) == {
        "accepted_at",
        "cancel_requested",
        "execution",
        "context_basis",
        "context_materialization",
        "output",
        "error",
        "reply",
        "receipt",
        "delivery_error",
    }
    assert row.body["cancel_requested"] is False
    assert row.event is not None
    assert row.event["goal"] == RESULT_GOAL
    assert row.event["accepted_result_ref"] == result_ref()
    assert row.event["model_payload"]["text_sha256"] == GOLDEN_REF_SHA
    assert row.event["model_payload"]["omitted_chars"] == 0
    assert (
        hashlib.sha256(
            canonical_json(row.event["model_payload"]).encode("utf-8")
        ).hexdigest()
        == GOLDEN_PAYLOAD_SHA
    )
    event = sc.get_event(GOLDEN_EVENT_ID)
    assert event is not None
    assert event.result_text == RESULT_TEXT
    assert event.result_text_sha256 == GOLDEN_REF_SHA
    assert event.model_payload["total_chars"] == len(RESULT_TEXT)
    conn = sqlite3.connect(tmp_path / "state" / "conversation.sqlite3")
    try:
        counters = conn.execute(
            "SELECT last_accepted_seq, last_execution_seq, context_revision "
            "FROM conversations WHERE conversation_id='a'"
        ).fetchone()
        orphan = conn.execute(
            "SELECT COUNT(*) FROM result_events e LEFT JOIN turns t "
            "ON t.event_id = e.event_id WHERE t.turn_id IS NULL"
        ).fetchone()[0]
    finally:
        conn.close()
    assert counters == (2, 0, 0)
    assert orphan == 0
    assert sc.next_candidate("a") == user


async def test_accept_interleaves_with_user_turns(sc: ConversationStore) -> None:
    sc.ensure("a")
    first = sc.admit(sc_payload(input_id="i1"))["turn_id"]
    reads: list[JsonObject] = []
    receipt = await accept_ok(sc, event_payload(), reads)
    second = sc.admit(sc_payload(input_id="i2"))["turn_id"]
    assert sc.next_candidate("a") == first
    assert sc.claim("a", first, None, 2) == "running"
    sc.finish("a", first, state="cancelled")
    assert sc.next_candidate("a") == receipt["turn_id"]
    assert sc.claim("a", receipt["turn_id"], None, 2) == "running"
    sc.finish("a", receipt["turn_id"], state="cancelled")
    assert sc.next_candidate("a") == second
    result_row = sc.get_turn_by_event(GOLDEN_EVENT_ID)
    assert result_row is not None
    assert result_row.state == "cancelled"
    assert [row.accepted_seq for row in sc.list_turns("a", None, 10)] == [1, 2, 3]


async def test_accept_dedup_same_receipt_without_second_read(
    sc: ConversationStore,
) -> None:
    sc.ensure("a")
    payload = event_payload()
    reads: list[JsonObject] = []
    first = await accept_ok(sc, payload, reads)
    second = await accept_ok(sc, payload, reads)
    assert len(reads) == 1
    assert second == first


async def test_accept_dedup_survives_reopen_and_unavailable_provider(
    tmp_path: Path,
) -> None:
    state_dir = tmp_path / "state"
    setup = ConversationStore(state_dir, INSTANCE)
    setup.ensure("a")
    payload = event_payload()
    reads: list[JsonObject] = []
    first = await accept_ok(setup, payload, reads)
    setup.close()
    fresh = ConversationStore(state_dir, INSTANCE)
    try:
        again = await accept_event(
            fresh,
            work(reads, error=ServiceError("work_unavailable", "нет", {})),
            payload,
        )
        assert len(reads) == 1
        assert again == first
    finally:
        fresh.close()


async def test_accept_conflict_on_different_payload(sc: ConversationStore) -> None:
    sc.ensure("a")
    reads: list[JsonObject] = []
    payload = event_payload()
    first = await accept_ok(sc, payload, reads)
    conflicting = event_payload(reply_to={"route": "fixture", "destination": "other"})
    with pytest.raises(ServiceError) as exc:
        await accept_ok(sc, conflicting, reads)
    assert exc.value.code == "result_event_conflict"
    stored = sc.get_event(GOLDEN_EVENT_ID)
    assert stored is not None
    assert stored.receipt == first
    assert sc.next_candidate("a") == first["turn_id"]


async def test_accept_rejects_event_id_not_matching_ref(sc: ConversationStore) -> None:
    sc.ensure("a")
    reads: list[JsonObject] = []
    with pytest.raises(ServiceError) as exc:
        await accept_ok(
            sc,
            event_payload(event_id="work_ar:work_1:другой"),
            reads,
        )
    assert exc.value.code == "bad_request"
    assert reads == []
    assert sc.get_event("work_ar:work_1:другой") is None


async def test_accept_unknown_conversation_rejected_before_read(
    sc: ConversationStore,
) -> None:
    reads: list[JsonObject] = []
    with pytest.raises(ServiceError) as exc:
        await accept_ok(sc, event_payload(conversation_id="ghost"), reads)
    assert exc.value.code == "conversation_not_found"
    assert reads == []
    assert sc.get_event(GOLDEN_EVENT_ID) is None


async def test_accept_provider_failure_leaves_event_unoccupied(
    sc: ConversationStore,
) -> None:
    sc.ensure("a")
    payload = event_payload()
    with pytest.raises(ServiceError):
        await accept_event(
            sc,
            work([], error=ServiceError("work_unavailable", "нет", {})),
            payload,
        )
    assert sc.get_event(GOLDEN_EVENT_ID) is None
    reads: list[JsonObject] = []
    receipt = await accept_ok(sc, payload, reads)
    assert receipt["event_id"] == GOLDEN_EVENT_ID


async def test_accept_rejects_null_assistant_return(sc: ConversationStore) -> None:
    sc.ensure("a")
    payload = event_payload()
    reads: list[JsonObject] = []
    with pytest.raises(ServiceError) as exc:
        await accept_event(sc, work(reads, assistant_return=None), payload)
    assert exc.value.code == "result_target_mismatch"
    assert sc.get_event(GOLDEN_EVENT_ID) is None


async def test_accept_rejects_foreign_assistant_return(sc: ConversationStore) -> None:
    sc.ensure("a")
    payload = event_payload()
    reads: list[JsonObject] = []
    foreign_return: JsonObject = {
        "conversation_ref": {"provider_instance_id": INSTANCE, "conversation_id": "b"},
        "reply_to": dict(TARGET),
    }
    with pytest.raises(ServiceError) as exc:
        await accept_event(sc, work(reads, assistant_return=foreign_return), payload)
    assert exc.value.code == "result_target_mismatch"
    assert sc.get_event(GOLDEN_EVENT_ID) is None


async def test_accept_read_hash_mismatch_not_accepted(sc: ConversationStore) -> None:
    sc.ensure("a")
    payload = event_payload()
    reads: list[JsonObject] = []
    with pytest.raises(ServiceError) as exc:
        await accept_event(sc, work(reads, text="подменённый текст"), payload)
    assert exc.value.code == "work_protocol_error"
    assert sc.get_event(GOLDEN_EVENT_ID) is None


@pytest.mark.parametrize("vector", EXCERPT_VECTORS, ids=lambda v: str(v["id"]))
async def test_model_payload_golden_vectors(
    tmp_path: Path, vector: dict[str, object]
) -> None:
    store = ConversationStore(tmp_path / "state", INSTANCE)
    try:
        store.ensure("a")
        unit = cast(str, vector["unit"])
        repeat = cast(int, vector["repeat"])
        suffix = cast(str, vector["suffix"])
        text = unit * repeat + suffix
        total = repeat * 2 + len(suffix)
        payload = event_payload(ref=result_ref(text=text))
        reads: list[JsonObject] = []
        receipt = await accept_event(store, work(reads, text=text), payload)
        event = store.get_event(receipt["event_id"])
        assert event is not None
        assert event.accepted_result_ref["sha256"] == vector["ref_sha256"]
        model_payload = event.model_payload
        assert model_payload["text_sha256"] == vector["ref_sha256"]
        assert model_payload["total_chars"] == total
        assert model_payload["omitted_chars"] == vector["omitted"]
        if vector["omitted"] == 0:
            assert model_payload["head"] == text
            assert model_payload["tail"] == ""
        else:
            assert model_payload["head"] == text[:4000]
            assert model_payload["tail"] == text[-2000:]
        assert (
            hashlib.sha256(canonical_json(model_payload).encode("utf-8")).hexdigest()
            == vector["payload_sha256"]
        )
    finally:
        store.close()


async def test_plugin_result_accept_and_get_end_to_end(tmp_path: Path) -> None:
    reads: list[JsonObject] = []
    plugin = make_plugin(state_dir(tmp_path), {"accepted_result": work_stub(reads)})
    await plugin.open()
    try:
        turn_id = await ensure_submit(plugin, "a", "i1")
        client = ARAssistantClient(
            lambda payload, ctx: plugin.provides["assistant.result.accept.v1"](
                payload, ctx
            )
        )
        receipt = await client.result_accept(event_payload(), CONTEXT)
        assert (
            receipt["event_sha256"]
            == hashlib.sha256(
                canonical_json(event_payload()).encode("utf-8")
            ).hexdigest()
        )
        view = await plugin.provides["assistant.get.v2"](
            {"conversation_id": "a", "turn_id": receipt["turn_id"]}, CONTEXT
        )
        assert view["trigger"] == {
            "source_kind": "work_result",
            "event_id": GOLDEN_EVENT_ID,
            "accepted_result_ref": result_ref(),
            "goal": RESULT_GOAL,
            "reply_to": dict(TARGET),
            "text_sha256": GOLDEN_REF_SHA,
            "omitted_chars": 0,
        }
        assert view["accepted_seq"] == 2
        assert view["state"] == "queued"
        assert turn_id != receipt["turn_id"]
        get_client = ARAssistantClient(
            lambda payload, ctx: plugin.provides["assistant.result.get.v1"](
                payload, ctx
            )
        )
        result = await get_client.result_get(
            {"conversation_id": "a", "event_id": GOLDEN_EVENT_ID}, CONTEXT
        )
        assert result["receipt"] == receipt
        assert result["source"] == {"goal": RESULT_GOAL, "text": RESULT_TEXT}
        assert result["entry"]["turn_id"] == receipt["turn_id"]
        assert result["model_payload"]["text_sha256"] == GOLDEN_REF_SHA
    finally:
        await plugin.close()


async def test_result_get_foreign_conversation_mismatch(tmp_path: Path) -> None:
    reads: list[JsonObject] = []
    plugin = make_plugin(state_dir(tmp_path), {"accepted_result": work_stub(reads)})
    await plugin.open()
    try:
        await plugin.provides["assistant.conversation.ensure.v1"](
            {"conversation_id": "a"}, CONTEXT
        )
        await plugin.provides["assistant.conversation.ensure.v1"](
            {"conversation_id": "b"}, CONTEXT
        )
        await plugin.provides["assistant.result.accept.v1"](event_payload(), CONTEXT)
        with pytest.raises(ServiceError) as exc:
            await plugin.provides["assistant.result.get.v1"](
                {"conversation_id": "b", "event_id": GOLDEN_EVENT_ID}, CONTEXT
            )
        assert exc.value.code == "event_mismatch"
        assert RESULT_TEXT not in str(exc.value)
        with pytest.raises(ServiceError) as exc:
            await plugin.provides["assistant.result.get.v1"](
                {"conversation_id": "a", "event_id": "work_ar:work_1:missing"}, CONTEXT
            )
        assert exc.value.code == "not_found"
    finally:
        await plugin.close()


async def test_scheduler_executes_work_result_turns_via_reaction_agent(
    tmp_path: Path,
) -> None:
    agent_calls: list[JsonObject] = []
    reaction_calls: list[JsonObject] = []

    async def agent_caller(payload: JsonObject, context) -> JsonObject:
        agent_calls.append(dict(payload))
        return {
            "text": "готово",
            "appended_messages": [
                {"role": "assistant", "content": "готово", "tool_calls": []}
            ],
            "model_calls": 1,
            "tool_calls": 0,
        }

    async def reaction_caller(payload: JsonObject, context) -> JsonObject:
        reaction_calls.append(dict(payload))
        return {
            "text": "Отчёт принят",
            "appended_messages": [
                {"role": "assistant", "content": "Отчёт принят", "tool_calls": []}
            ],
            "model_calls": 1,
            "tool_calls": 0,
        }

    reads: list[JsonObject] = []
    plugin = make_plugin(
        state_dir(tmp_path),
        {
            "context": stub_context([]),
            "agent": agent_caller,
            "reaction_agent": reaction_caller,
            "accepted_result": work_stub(reads),
        },
    )
    await plugin.open()
    try:
        user_turn = await ensure_submit(plugin, "a", "i1")
        receipt = await plugin.provides["assistant.result.accept.v1"](
            event_payload(), CONTEXT
        )
        outcome = await plugin.provides["assistant.process.v1"](
            {"conversation_id": "a", "turn_id": user_turn}, CONTEXT
        )
        assert outcome["state"] == "answered"
        assert len(agent_calls) == 1
        outcome = await plugin.provides["assistant.process.v1"](
            {"conversation_id": "a", "turn_id": receipt["turn_id"]}, CONTEXT
        )
        assert outcome["state"] == "answered"
        assert len(agent_calls) == 1
        assert len(reaction_calls) == 1
        store = ConversationStore(state_dir(tmp_path), INSTANCE)
        try:
            row = store.get_turn_by_event(GOLDEN_EVENT_ID)
            assert row is not None
            assert row.state == "answered"
            assert row.execution_seq == 2
        finally:
            store.close()
    finally:
        await plugin.close()


async def test_open_rejects_schema2_dir(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    conn = sqlite3.connect(state_dir / "conversation.sqlite3")
    conn.executescript(
        "CREATE TABLE conversations (conversation_id TEXT PRIMARY KEY NOT NULL, "
        "last_accepted_seq INTEGER NOT NULL, last_execution_seq INTEGER NOT NULL, "
        "context_revision INTEGER NOT NULL);"
        "CREATE TABLE turns (turn_id TEXT PRIMARY KEY NOT NULL);"
        "INSERT INTO conversations VALUES ('a', 0, 0, 0);"
        "PRAGMA user_version=2;"
    )
    conn.commit()
    conn.close()
    with pytest.raises(StoreError):
        ConversationStore(state_dir, INSTANCE)


def corrupt_event_column(tmp_path: Path, column: str, value: str) -> None:
    conn = sqlite3.connect(tmp_path / "state" / "conversation.sqlite3")
    conn.execute(
        f"UPDATE result_events SET {column} = ? WHERE event_id = ?",
        (value, GOLDEN_EVENT_ID),
    )
    conn.commit()
    conn.close()


async def seeded_store(tmp_path: Path) -> ConversationStore:
    sc = ConversationStore(tmp_path / "state", INSTANCE)
    sc.ensure("a")
    await accept_ok(sc, event_payload(), [])
    return sc


async def test_open_rejects_corrupt_event_request_sha256(tmp_path: Path) -> None:
    sc = await seeded_store(tmp_path)
    sc.close()
    corrupt_event_column(tmp_path, "request_sha256", "broken")
    with pytest.raises(StoreError):
        ConversationStore(tmp_path / "state", INSTANCE)


async def test_open_rejects_corrupt_event_model_payload(tmp_path: Path) -> None:
    sc = await seeded_store(tmp_path)
    sc.close()
    corrupt_event_column(tmp_path, "model_payload_json", '{"kind":"broken"}')
    with pytest.raises(StoreError):
        ConversationStore(tmp_path / "state", INSTANCE)


async def test_open_rejects_corrupt_event_text(tmp_path: Path) -> None:
    sc = await seeded_store(tmp_path)
    sc.close()
    corrupt_event_column(tmp_path, "result_text", "изменённый текст")
    with pytest.raises(StoreError):
        ConversationStore(tmp_path / "state", INSTANCE)


async def test_open_rejects_orphan_event_row(tmp_path: Path) -> None:
    sc = await seeded_store(tmp_path)
    sc.close()
    conn = sqlite3.connect(tmp_path / "state" / "conversation.sqlite3")
    row = conn.execute(
        "SELECT request_json, request_sha256, receipt_json, "
        "accepted_result_ref_json, goal, result_text, result_text_sha256, "
        "model_payload_json, model_payload_sha256 FROM result_events"
    ).fetchone()
    conn.execute(
        "INSERT INTO result_events (event_id, request_json, request_sha256, "
        "receipt_json, accepted_result_ref_json, goal, result_text, "
        "result_text_sha256, model_payload_json, model_payload_sha256) "
        "VALUES ('work_ar:work_1:orphan', ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        row,
    )
    conn.commit()
    conn.close()
    with pytest.raises(StoreError):
        ConversationStore(tmp_path / "state", INSTANCE)


async def test_open_rejects_tampered_result_turn_request(tmp_path: Path) -> None:
    sc = await seeded_store(tmp_path)
    result_row = sc.get_turn_by_event(GOLDEN_EVENT_ID)
    assert result_row is not None
    turn_id = result_row.turn_id
    sc.close()
    conn = sqlite3.connect(tmp_path / "state" / "conversation.sqlite3")
    conn.execute(
        'UPDATE turns SET request_json = \'{"event_id":"x"}\' WHERE turn_id = ?',
        (turn_id,),
    )
    conn.commit()
    conn.close()
    with pytest.raises(StoreError):
        ConversationStore(tmp_path / "state", INSTANCE)


async def test_open_rejects_accepted_seq_hole_with_results(tmp_path: Path) -> None:
    sc = await seeded_store(tmp_path)
    user = sc.admit(sc_payload(input_id="i1"))["turn_id"]
    sc.close()
    conn = sqlite3.connect(tmp_path / "state" / "conversation.sqlite3")
    conn.execute("UPDATE turns SET accepted_seq=9 WHERE turn_id = ?", (user,))
    conn.commit()
    conn.close()
    with pytest.raises(StoreError):
        ConversationStore(tmp_path / "state", INSTANCE)
