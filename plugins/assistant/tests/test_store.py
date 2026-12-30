from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path
from collections.abc import Callable, Iterator

import pytest
from serafima_plugin_api import JsonObject, ServiceError
from serafima_plugin_api.context import canonical_json

from conftest import raw_connect, sc_payload
from serafima_assistant import store as store_module
from serafima_assistant.context import canonical_list_bytes, sha256_hex
from serafima_assistant.inbox import submit_v1
from serafima_assistant.store import ConversationStore, StoreError

INSTANCE = "assistant"


@pytest.fixture
def sc(tmp_path: Path) -> Iterator[ConversationStore]:
    store = ConversationStore(tmp_path / "state", INSTANCE)
    yield store
    store.close()


def accepted(sc: ConversationStore, conversation_id: str, input_id: str) -> str:
    return submit_v1(
        sc, sc_payload(conversation_id=conversation_id, input_id=input_id)
    )["turn_id"]


def interrupt(
    sc: ConversationStore, conversation_id: str, input_id: str, target: str
) -> str:
    return submit_v1(
        sc,
        sc_payload(
            conversation_id=conversation_id,
            input_id=input_id,
            mode="interrupt",
            target_turn_id=target,
        ),
    )["turn_id"]


def execution_seq(sc: ConversationStore, turn_id: str) -> int | None:
    row = sc._conn.execute(
        "SELECT execution_seq FROM turns WHERE turn_id = ?", (turn_id,)
    ).fetchone()
    assert row is not None
    return row["execution_seq"]


def prepare(
    sc: ConversationStore,
    conversation_id: str,
    turn_id: str,
    text: str,
    used: list[str] | None = None,
) -> None:
    sources = used or []
    prepared = [
        {"role": "system", "content": "промпт"},
        *[{"role": "user", "content": source} for source in sources],
        {"role": "user", "content": text},
    ]
    sc.save_materialization(
        conversation_id,
        turn_id,
        {
            "blocks": [],
            "used_source_turn_ids": list(sources),
            "prepared_messages": prepared,
            "prepared_sha256": sha256_hex(canonical_list_bytes(prepared)),
        },
    )


def materialized(
    sc: ConversationStore, conversation_id: str, input_id: str, text: str
) -> str:
    turn = accepted(sc, conversation_id, input_id)
    assert sc.claim(conversation_id, turn, None, 2) == "running"
    prepare(sc, conversation_id, turn, text)
    sc.finish(
        conversation_id,
        turn,
        state="answered",
        output={
            "text": "готово",
            "appended_messages": [],
            "model_calls": 1,
            "tool_calls": 0,
        },
    )
    return turn


def edit_turn(state_dir: Path, turn_id: str, edit: Callable[[dict], None]) -> None:
    conn = raw_connect(state_dir)
    try:
        raw = conn.execute(
            "SELECT body_json FROM turns WHERE turn_id = ?", (turn_id,)
        ).fetchone()[0]
        body = json.loads(raw)
        edit(body)
        conn.execute(
            "UPDATE turns SET body_json = ? WHERE turn_id = ?",
            (canonical_json(body), turn_id),
        )
        conn.commit()
    finally:
        conn.close()


def resign_basis(body: dict) -> None:
    basis = body["context_basis"]
    payload = {key: value for key, value in basis.items() if key != "basis_sha256"}
    basis["basis_sha256"] = sha256_hex(canonical_json(payload).encode("utf-8"))


def test_claim_priority_interrupt_before_ordinary(sc: ConversationStore) -> None:
    sc.ensure("a")
    first = accepted(sc, "a", "i1")
    assert sc.claim("a", first, {"run_id": "r", "call_id": "c"}, 2) == "running"
    second = accepted(sc, "a", "i2")
    followup = interrupt(sc, "a", "i4", first)
    sc.finish("a", first, state="cancelled")
    with pytest.raises(ServiceError) as exc:
        sc.claim("a", second, None, 2)
    assert exc.value.code == "assistant_not_next"
    assert sc.claim("a", followup, None, 2) == "running"
    assert execution_seq(sc, followup) == 2
    sc.finish("a", followup, state="cancelled")
    assert sc.claim("a", second, None, 2) == "running"
    assert execution_seq(sc, second) == 3


def test_claim_ordinary_fifo_order_preserved(sc: ConversationStore) -> None:
    sc.ensure("a")
    turns = [accepted(sc, "a", f"i{n}") for n in (1, 2, 3)]
    with pytest.raises(ServiceError) as exc:
        sc.claim("a", turns[1], None, 2)
    assert exc.value.code == "assistant_not_next"
    assert sc.claim("a", turns[0], None, 2) == "running"
    assert execution_seq(sc, turns[0]) == 1


def test_claim_two_followups_fifo_then_ordinary(sc: ConversationStore) -> None:
    sc.ensure("a")
    target = accepted(sc, "a", "i1")
    assert sc.claim("a", target, None, 2) == "running"
    f1 = interrupt(sc, "a", "f1", target)
    f2 = interrupt(sc, "a", "f2", target)
    ordinary = accepted(sc, "a", "i2")
    sc.finish("a", target, state="cancelled")
    assert sc.claim("a", f1, None, 2) == "running"
    assert execution_seq(sc, f1) == 2
    sc.finish("a", f1, state="cancelled")
    assert sc.claim("a", f2, None, 2) == "running"
    assert execution_seq(sc, f2) == 3
    sc.finish("a", f2, state="cancelled")
    assert sc.claim("a", ordinary, None, 2) == "running"
    assert execution_seq(sc, ordinary) == 4


def test_claim_nested_followup_order_f2_before_f3(sc: ConversationStore) -> None:
    sc.ensure("a")
    target = accepted(sc, "a", "i1")
    assert sc.claim("a", target, None, 2) == "running"
    f1 = interrupt(sc, "a", "f1", target)
    f2 = interrupt(sc, "a", "f2", target)
    sc.finish("a", target, state="cancelled")
    assert sc.claim("a", f1, None, 2) == "running"
    f3 = interrupt(sc, "a", "f3", f1)
    with pytest.raises(ServiceError) as exc:
        sc.claim("a", f2, None, 2)
    assert exc.value.code == "assistant_not_next"
    sc.finish("a", f1, state="cancelled")
    assert sc.claim("a", f2, None, 2) == "running"
    sc.finish("a", f2, state="cancelled")
    assert sc.claim("a", f3, None, 2) == "running"
    assert execution_seq(sc, f3) == 4


def test_claim_skips_queued_cancelled(sc: ConversationStore) -> None:
    sc.ensure("a")
    first = accepted(sc, "a", "i1")
    second = accepted(sc, "a", "i2")
    sc.cancel("a", first)
    assert sc.claim("a", first, None, 2) == "cancelled"
    assert sc.claim("a", second, None, 2) == "running"
    assert execution_seq(sc, second) == 1


def test_claim_running_in_conversation_blocks(sc: ConversationStore) -> None:
    sc.ensure("a")
    target = accepted(sc, "a", "i1")
    assert sc.claim("a", target, None, 2) == "running"
    followup = interrupt(sc, "a", "f1", target)
    with pytest.raises(ServiceError) as exc:
        sc.claim("a", followup, None, 2)
    assert exc.value.code == "assistant_not_next"
    assert execution_seq(sc, followup) is None


def test_claim_requested_running_or_terminal_returns_state(
    sc: ConversationStore,
) -> None:
    sc.ensure("a")
    turn = accepted(sc, "a", "i1")
    assert sc.claim("a", turn, {"run_id": "r", "call_id": "c"}, 2) == "running"
    sc.finish(
        "a", turn, state="answered", output={"text": "ответ", "appended_messages": []}
    )
    assert sc.claim("a", turn, None, 2) == "answered"
    assert execution_seq(sc, turn) == 1


def test_claim_running_turn_raises(sc: ConversationStore) -> None:
    sc.ensure("a")
    turn = accepted(sc, "a", "i1")
    assert sc.claim("a", turn, None, 2) == "running"
    with pytest.raises(ServiceError) as exc:
        sc.claim("a", turn, None, 2)
    assert exc.value.code == "assistant_turn_running"


def test_claim_instance_capacity(sc: ConversationStore) -> None:
    sc.ensure("a")
    sc.ensure("b")
    first = accepted(sc, "a", "i1")
    second = accepted(sc, "b", "b1")
    assert sc.claim("a", first, None, 2) == "running"
    with pytest.raises(ServiceError) as exc:
        sc.claim("b", second, None, 1)
    assert exc.value.code == "assistant_capacity"
    assert execution_seq(sc, second) is None
    assert sc.claim("b", second, None, 2) == "running"
    assert execution_seq(sc, second) == 1


def test_claim_unknown_scopes(sc: ConversationStore) -> None:
    sc.ensure("a")
    foreign = accepted(sc, "a", "i1")
    with pytest.raises(ServiceError) as exc:
        sc.claim("b", foreign, None, 2)
    assert exc.value.code == "conversation_not_found"
    with pytest.raises(ServiceError) as exc:
        sc.claim("a", "missing", None, 2)
    assert exc.value.code == "not_found"


def test_claim_foreign_turn_mismatch(sc: ConversationStore) -> None:
    sc.ensure("a")
    sc.ensure("b")
    turn = accepted(sc, "b", "b1")
    with pytest.raises(ServiceError) as exc:
        sc.claim("a", turn, None, 2)
    assert exc.value.code == "turn_mismatch"


def test_concurrent_claim_single_winner(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    setup = ConversationStore(state_dir, INSTANCE)
    setup.ensure("a")
    turn = accepted(setup, "a", "i1")
    setup.close()
    barrier = threading.Barrier(2)
    results: dict[int, tuple[str, str]] = {}

    def worker(number: int) -> None:
        store = ConversationStore(state_dir, INSTANCE)
        try:
            barrier.wait()
            try:
                results[number] = ("ok", store.claim("a", turn, None, 2))
            except ServiceError as exc:
                results[number] = ("err", exc.code)
        finally:
            store.close()

    threads = [threading.Thread(target=worker, args=(n,)) for n in (1, 2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(results.values()) == [
        ("err", "assistant_turn_running"),
        ("ok", "running"),
    ]
    conn = sqlite3.connect(state_dir / "conversation.sqlite3")
    try:
        last_execution = conn.execute(
            "SELECT last_execution_seq FROM conversations WHERE conversation_id='a'"
        ).fetchone()[0]
        row = conn.execute(
            "SELECT execution_seq, state FROM turns WHERE turn_id=?", (turn,)
        ).fetchone()
    finally:
        conn.close()
    assert last_execution == 1
    assert row == (1, "running")


def test_concurrent_capacity_single_winner(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    setup = ConversationStore(state_dir, INSTANCE)
    setup.ensure("a")
    setup.ensure("b")
    turn_a = accepted(setup, "a", "i1")
    turn_b = accepted(setup, "b", "b1")
    setup.close()
    barrier = threading.Barrier(2)
    results: dict[str, tuple[str, str]] = {}

    def worker(key: str, turn: str) -> None:
        store = ConversationStore(state_dir, INSTANCE)
        try:
            barrier.wait()
            try:
                state = store.claim(key, turn, None, 1)
                results[key] = ("ok", state)
            except ServiceError as exc:
                results[key] = ("err", exc.code)
        finally:
            store.close()

    threads = [
        threading.Thread(target=worker, args=("a", turn_a)),
        threading.Thread(target=worker, args=("b", turn_b)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(results.values()) == [
        ("err", "assistant_capacity"),
        ("ok", "running"),
    ]


def test_finish_answered_reply_id_and_revision_once(
    sc: ConversationStore, tmp_path: Path
) -> None:
    sc.ensure("a")
    turn = accepted(sc, "a", "i1")
    assert sc.claim("a", turn, {"run_id": "r", "call_id": "c"}, 2) == "running"
    row = sc.finish(
        "a", turn, state="answered", output={"text": "ответ", "appended_messages": []}
    )
    assert row.state == "answered"
    assert row.handoff == "pending"
    assert row.body["reply"] == {
        "id": f"{INSTANCE}:a:{turn}:reply",
        "text": "ответ",
    }
    assert row.body["output"] == {"text": "ответ", "appended_messages": []}
    assert raw_revision(tmp_path / "state", "a") == 1
    with pytest.raises(StoreError):
        sc.finish("a", turn, state="answered", output={"text": "повтор"})
    assert raw_revision(tmp_path / "state", "a") == 1
    assert sc.claim("a", turn, None, 2) == "answered"
    assert raw_revision(tmp_path / "state", "a") == 1


def test_finish_failed_and_cancelled_revision(
    sc: ConversationStore, tmp_path: Path
) -> None:
    sc.ensure("a")
    failed = accepted(sc, "a", "i1")
    started = accepted(sc, "a", "i2")
    queued = accepted(sc, "a", "i3")
    assert sc.claim("a", failed, None, 2) == "running"
    sc.finish(
        "a", failed, state="failed", error={"code": "x", "message": "m", "details": {}}
    )
    assert sc.claim("a", started, None, 2) == "running"
    sc.finish("a", started, state="cancelled")
    sc.cancel("a", queued)
    row = sc.get_turn("a", queued)
    assert row is not None
    assert row.state == "cancelled"
    assert row.execution_seq is None
    assert raw_revision(tmp_path / "state", "a") == 2
    sc.cancel("a", queued)
    assert raw_revision(tmp_path / "state", "a") == 2


def raw_revision(state_dir: Path, conversation_id: str) -> int:
    conn = raw_connect(state_dir)
    try:
        return conn.execute(
            "SELECT context_revision FROM conversations WHERE conversation_id=?",
            (conversation_id,),
        ).fetchone()[0]
    finally:
        conn.close()


def raw_state(state_dir: Path, turn_id: str) -> str:
    conn = raw_connect(state_dir)
    try:
        return conn.execute(
            "SELECT state FROM turns WHERE turn_id = ?", (turn_id,)
        ).fetchone()[0]
    finally:
        conn.close()


def test_recovery_interrupted_and_cancelled(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    store = ConversationStore(state_dir, INSTANCE)
    store.ensure("a")
    store.ensure("b")
    turn_a = accepted(store, "a", "i1")
    turn_b = accepted(store, "b", "b1")
    assert store.claim("a", turn_a, None, 2) == "running"
    assert store.claim("b", turn_b, None, 2) == "running"
    store.cancel("a", turn_a)
    store.close()
    fresh = ConversationStore(state_dir, INSTANCE)
    try:
        row_a = fresh.get_turn("a", turn_a)
        row_b = fresh.get_turn("b", turn_b)
        assert row_a is not None and row_b is not None
        assert row_a.state == "cancelled"
        assert row_b.state == "interrupted"
        assert row_a.execution_seq == 1
        assert row_b.execution_seq == 1
        assert fresh.claim("a", turn_a, None, 2) == "cancelled"
        assert fresh.claim("b", turn_b, None, 2) == "interrupted"
    finally:
        fresh.close()


def test_recovery_state_and_revision_atomic(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    state_dir = tmp_path / "state"
    store = ConversationStore(state_dir, INSTANCE)
    store.ensure("a")
    store.ensure("b")
    turn_a = accepted(store, "a", "i1")
    turn_b = accepted(store, "b", "b1")
    assert store.claim("a", turn_a, None, 2) == "running"
    assert store.claim("b", turn_b, None, 2) == "running"
    store.cancel("a", turn_a)
    revision_a = raw_revision(state_dir, "a")
    revision_b = raw_revision(state_dir, "b")
    store.close()
    real_load = store_module._load_sc_body
    seen: set[str] = set()

    def interrupting_load(turn_id: str, raw: str) -> JsonObject:
        if turn_id == turn_b and turn_id in seen:
            raise StoreError("восстановление прервано до commit")
        seen.add(turn_id)
        return real_load(turn_id, raw)

    with monkeypatch.context() as patch:
        patch.setattr(store_module, "_load_sc_body", interrupting_load)
        with pytest.raises(StoreError):
            ConversationStore(state_dir, INSTANCE)
    assert raw_state(state_dir, turn_a) == "running"
    assert raw_state(state_dir, turn_b) == "running"
    assert raw_revision(state_dir, "a") == revision_a
    assert raw_revision(state_dir, "b") == revision_b
    fresh = ConversationStore(state_dir, INSTANCE)
    try:
        row_a = fresh.get_turn("a", turn_a)
        row_b = fresh.get_turn("b", turn_b)
        assert row_a is not None and row_b is not None
        assert row_a.state == "cancelled"
        assert row_b.state == "interrupted"
    finally:
        fresh.close()
    assert raw_revision(state_dir, "a") == revision_a + 1
    assert raw_revision(state_dir, "b") == revision_b + 1
    again = ConversationStore(state_dir, INSTANCE)
    try:
        row = again.get_turn("a", turn_a)
        assert row is not None
        assert row.state == "cancelled"
    finally:
        again.close()
    assert raw_revision(state_dir, "a") == revision_a + 1
    assert raw_revision(state_dir, "b") == revision_b + 1


def test_recovery_runs_once_and_keeps_counters(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    store = ConversationStore(state_dir, INSTANCE)
    store.ensure("a")
    turn = accepted(store, "a", "i1")
    assert store.claim("a", turn, None, 2) == "running"
    store.close()
    first = ConversationStore(state_dir, INSTANCE)
    try:
        row = first.get_turn("a", turn)
        assert row is not None
        assert row.state == "interrupted"
        assert row.execution_seq == 1
    finally:
        first.close()
    second = ConversationStore(state_dir, INSTANCE)
    try:
        row = second.get_turn("a", turn)
        assert row is not None
        assert row.state == "interrupted"
        assert row.execution_seq == 1
    finally:
        second.close()


def test_recovery_queued_cancelled_stays_without_execution_seq(
    tmp_path: Path,
) -> None:
    state_dir = tmp_path / "state"
    store = ConversationStore(state_dir, INSTANCE)
    store.ensure("a")
    cancelled = accepted(store, "a", "i1")
    running = accepted(store, "a", "i2")
    store.cancel("a", cancelled)
    assert store.claim("a", running, None, 2) == "running"
    store.close()
    fresh = ConversationStore(state_dir, INSTANCE)
    try:
        row = fresh.get_turn("a", cancelled)
        assert row is not None
        assert row.state == "cancelled"
        assert row.execution_seq is None
        recovered = fresh.get_turn("a", running)
        assert recovered is not None
        assert recovered.state == "interrupted"
        assert fresh.claim("a", cancelled, None, 2) == "cancelled"
    finally:
        fresh.close()


def test_recovery_no_replay_and_followup_becomes_eligible(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    store = ConversationStore(state_dir, INSTANCE)
    store.ensure("a")
    target = accepted(store, "a", "i1")
    assert store.claim("a", target, None, 2) == "running"
    followup = accepted(store, "a", "i2")
    store.close()
    fresh = ConversationStore(state_dir, INSTANCE)
    try:
        assert fresh.claim("a", target, None, 2) == "interrupted"
        assert execution_seq(fresh, target) == 1
        assert fresh.claim("a", followup, None, 2) == "running"
        assert execution_seq(fresh, followup) == 2
    finally:
        fresh.close()


def test_reply_id_stable_across_restart(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    store = ConversationStore(state_dir, INSTANCE)
    store.ensure("a")
    turn = accepted(store, "a", "i1")
    assert store.claim("a", turn, None, 2) == "running"
    prepare(store, "a", turn, "текст")
    store.finish("a", turn, state="answered", output={"text": "ответ"})
    store.close()
    fresh = ConversationStore(state_dir, INSTANCE)
    try:
        row = fresh.get_turn("a", turn)
        assert row is not None
        assert row.body["reply"] == {
            "id": f"{INSTANCE}:a:{turn}:reply",
            "text": "ответ",
        }
        assert row.handoff == "pending"
    finally:
        fresh.close()


def test_cancel_scoped_paths(sc: ConversationStore) -> None:
    sc.ensure("a")
    turn = accepted(sc, "a", "i1")
    result = sc.cancel("a", turn)
    assert result == {
        "conversation_id": "a",
        "turn_id": turn,
        "state": "cancelled",
        "cancel_requested": True,
    }
    row = sc.get_turn("a", turn)
    assert row is not None
    assert row.execution_seq is None
    with pytest.raises(ServiceError) as exc:
        sc.cancel("a", "missing")
    assert exc.value.code == "not_found"
    with pytest.raises(ServiceError) as exc:
        sc.cancel("b", turn)
    assert exc.value.code == "conversation_not_found"


def test_cancel_running_sets_flag_without_terminal(sc: ConversationStore) -> None:
    sc.ensure("a")
    turn = accepted(sc, "a", "i1")
    assert sc.claim("a", turn, None, 2) == "running"
    result = sc.cancel("a", turn)
    assert result == {
        "conversation_id": "a",
        "turn_id": turn,
        "state": "running",
        "cancel_requested": True,
    }
    row = sc.get_turn("a", turn)
    assert row is not None
    assert row.state == "running"
    assert row.execution_seq == 1


def test_cancel_followup_keeps_target_cancel_requested(sc: ConversationStore) -> None:
    sc.ensure("a")
    target = accepted(sc, "a", "i1")
    assert sc.claim("a", target, None, 2) == "running"
    followup = interrupt(sc, "a", "f1", target)
    result = sc.cancel("a", followup)
    assert result["state"] == "cancelled"
    row = sc.get_turn("a", target)
    assert row is not None
    assert row.body["cancel_requested"] is True
    cancelled = sc.get_turn("a", followup)
    assert cancelled is not None
    assert cancelled.state == "cancelled"
    assert cancelled.execution_seq is None


def test_cancel_terminal_returns_state_unchanged(sc: ConversationStore) -> None:
    sc.ensure("a")
    turn = accepted(sc, "a", "i1")
    assert sc.claim("a", turn, None, 2) == "running"
    sc.finish("a", turn, state="answered", output={"text": "ответ"})
    result = sc.cancel("a", turn)
    assert result == {
        "conversation_id": "a",
        "turn_id": turn,
        "state": "answered",
        "cancel_requested": False,
    }


def test_get_turn_scope(sc: ConversationStore) -> None:
    sc.ensure("a")
    sc.ensure("b")
    turn = accepted(sc, "b", "b1")
    assert sc.get_turn("a", "missing") is None
    with pytest.raises(ServiceError) as exc:
        sc.get_turn("a", turn)
    assert exc.value.code == "turn_mismatch"
    with pytest.raises(ServiceError) as exc:
        sc.get_turn("zz", turn)
    assert exc.value.code == "conversation_not_found"


def test_open_rejects_counter_mismatch_without_writes(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    store = ConversationStore(state_dir, INSTANCE)
    store.ensure("a")
    accepted(store, "a", "i1")
    store.close()
    db = state_dir / "conversation.sqlite3"
    conn = raw_connect(state_dir)
    conn.execute(
        "UPDATE conversations SET last_accepted_seq=5 WHERE conversation_id='a'"
    )
    conn.commit()
    conn.close()
    before = db.read_bytes()
    with pytest.raises(StoreError):
        ConversationStore(state_dir, INSTANCE)
    assert db.read_bytes() == before


def test_open_rejects_accepted_seq_holes(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    store = ConversationStore(state_dir, INSTANCE)
    store.ensure("a")
    first = accepted(store, "a", "i1")
    accepted(store, "a", "i2")
    store.close()
    conn = raw_connect(state_dir)
    conn.execute("UPDATE turns SET accepted_seq=3 WHERE turn_id=?", (first,))
    conn.commit()
    conn.close()
    with pytest.raises(StoreError):
        ConversationStore(state_dir, INSTANCE)


def test_open_rejects_execution_seq_holes(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    store = ConversationStore(state_dir, INSTANCE)
    store.ensure("a")
    first = accepted(store, "a", "i1")
    second = accepted(store, "a", "i2")
    assert store.claim("a", first, None, 2) == "running"
    prepare(store, "a", first, "первый")
    store.finish("a", first, state="answered", output={"text": "ответ"})
    assert store.claim("a", second, None, 2) == "running"
    prepare(store, "a", second, "второй")
    store.finish("a", second, state="answered", output={"text": "ответ"})
    store.close()
    conn = raw_connect(state_dir)
    conn.execute("UPDATE turns SET execution_seq=3 WHERE turn_id=?", (second,))
    conn.commit()
    conn.close()
    with pytest.raises(StoreError):
        ConversationStore(state_dir, INSTANCE)


def test_open_rejects_revision_mismatch(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    store = ConversationStore(state_dir, INSTANCE)
    store.ensure("a")
    store.close()
    conn = raw_connect(state_dir)
    conn.execute(
        "UPDATE conversations SET context_revision=9 WHERE conversation_id='a'"
    )
    conn.commit()
    conn.close()
    with pytest.raises(StoreError):
        ConversationStore(state_dir, INSTANCE)


def test_open_rejects_corrupt_body(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    store = ConversationStore(state_dir, INSTANCE)
    store.ensure("a")
    turn = accepted(store, "a", "i1")
    store.close()
    conn = raw_connect(state_dir)
    conn.execute("UPDATE turns SET body_json='{oops' WHERE turn_id=?", (turn,))
    conn.commit()
    conn.close()
    db = state_dir / "conversation.sqlite3"
    before = db.read_bytes()
    with pytest.raises(StoreError):
        ConversationStore(state_dir, INSTANCE)
    assert db.read_bytes() == before


def test_open_rejects_broken_request_hash(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    store = ConversationStore(state_dir, INSTANCE)
    store.ensure("a")
    turn = accepted(store, "a", "i1")
    store.close()
    conn = raw_connect(state_dir)
    conn.execute("UPDATE turns SET request_sha256='broken' WHERE turn_id=?", (turn,))
    conn.commit()
    conn.close()
    with pytest.raises(StoreError):
        ConversationStore(state_dir, INSTANCE)


def test_open_rejects_broken_basis_sha256(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    store = ConversationStore(state_dir, INSTANCE)
    store.ensure("a")
    turn = materialized(store, "a", "i1", "текст")
    store.close()

    def corrupt(body: dict) -> None:
        body["context_basis"]["input_sha256"] = "broken"

    edit_turn(state_dir, turn, corrupt)
    db = state_dir / "conversation.sqlite3"
    before = db.read_bytes()
    with pytest.raises(StoreError):
        ConversationStore(state_dir, INSTANCE)
    assert db.read_bytes() == before


def test_open_rejects_broken_prepared_sha256(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    store = ConversationStore(state_dir, INSTANCE)
    store.ensure("a")
    turn = materialized(store, "a", "i1", "текст")
    store.close()

    def corrupt(body: dict) -> None:
        body["context_materialization"]["prepared_sha256"] = "0" * 64

    edit_turn(state_dir, turn, corrupt)
    with pytest.raises(StoreError):
        ConversationStore(state_dir, INSTANCE)


def test_open_rejects_used_sources_not_suffix(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    store = ConversationStore(state_dir, INSTANCE)
    store.ensure("a")
    first = materialized(store, "a", "i1", "первый")
    second = accepted(store, "a", "i2")
    assert store.claim("a", second, None, 2) == "running"
    prepare(store, "a", second, "второй", used=[first])
    store.finish("a", second, state="answered", output={"text": "ответ"})
    store.close()

    def corrupt(body: dict) -> None:
        body["context_materialization"]["used_source_turn_ids"] = ["чужой"]

    edit_turn(state_dir, second, corrupt)
    with pytest.raises(StoreError):
        ConversationStore(state_dir, INSTANCE)


def test_open_rejects_answered_without_materialization(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    store = ConversationStore(state_dir, INSTANCE)
    store.ensure("a")
    turn = accepted(store, "a", "i1")
    assert store.claim("a", turn, None, 2) == "running"
    store.finish("a", turn, state="answered", output={"text": "ответ"})
    store.close()
    db = state_dir / "conversation.sqlite3"
    before = db.read_bytes()
    with pytest.raises(StoreError):
        ConversationStore(state_dir, INSTANCE)
    assert db.read_bytes() == before


def test_open_rejects_basis_on_queued_turn(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    store = ConversationStore(state_dir, INSTANCE)
    store.ensure("a")
    turn = accepted(store, "a", "i1")
    store.close()

    def corrupt(body: dict) -> None:
        body["context_basis"] = {}

    edit_turn(state_dir, turn, corrupt)
    with pytest.raises(StoreError):
        ConversationStore(state_dir, INSTANCE)


def test_open_rejects_running_without_basis(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    store = ConversationStore(state_dir, INSTANCE)
    store.ensure("a")
    turn = accepted(store, "a", "i1")
    assert store.claim("a", turn, None, 2) == "running"
    store.close()

    def corrupt(body: dict) -> None:
        body["context_basis"] = None

    edit_turn(state_dir, turn, corrupt)
    with pytest.raises(StoreError):
        ConversationStore(state_dir, INSTANCE)


def test_open_rejects_empty_basis_source_prompt(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    store = ConversationStore(state_dir, INSTANCE)
    store.ensure("a")
    turn = materialized(store, "a", "i1", "текст")
    store.close()

    def corrupt(body: dict) -> None:
        body["context_basis"]["source_prompt"] = ""
        resign_basis(body)

    edit_turn(state_dir, turn, corrupt)
    with pytest.raises(StoreError):
        ConversationStore(state_dir, INSTANCE)


def test_open_rejects_bad_basis_limits(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    store = ConversationStore(state_dir, INSTANCE)
    store.ensure("a")
    turn = materialized(store, "a", "i1", "текст")
    store.close()

    def corrupt(body: dict) -> None:
        body["context_basis"]["limits"]["max_history_turns"] = 0
        resign_basis(body)

    edit_turn(state_dir, turn, corrupt)
    with pytest.raises(StoreError):
        ConversationStore(state_dir, INSTANCE)


def test_open_rejects_bad_omitted_execution_range(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    store = ConversationStore(state_dir, INSTANCE)
    store.ensure("a")
    turn = materialized(store, "a", "i1", "текст")
    store.close()

    def corrupt(body: dict) -> None:
        body["context_basis"]["omitted_execution_range"] = [1, 1]
        resign_basis(body)

    edit_turn(state_dir, turn, corrupt)
    with pytest.raises(StoreError):
        ConversationStore(state_dir, INSTANCE)


def test_open_rejects_unordered_basis_sources(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    store = ConversationStore(state_dir, INSTANCE)
    store.ensure("a")
    materialized(store, "a", "i1", "первый")
    materialized(store, "a", "i2", "второй")
    third = accepted(store, "a", "i3")
    assert store.claim("a", third, None, 2) == "running"
    prepare(store, "a", third, "третий")
    store.finish("a", third, state="answered", output={"text": "ответ"})
    store.close()

    def corrupt(body: dict) -> None:
        sources = body["context_basis"]["sources"]
        sources.reverse()
        resign_basis(body)

    edit_turn(state_dir, third, corrupt)
    with pytest.raises(StoreError):
        ConversationStore(state_dir, INSTANCE)


def test_open_accepts_recovered_running_with_materialization(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    store = ConversationStore(state_dir, INSTANCE)
    store.ensure("a")
    first = materialized(store, "a", "i1", "первый")
    second = accepted(store, "a", "i2")
    assert store.claim("a", second, None, 2) == "running"
    prepare(store, "a", second, "второй", used=[first])
    store.close()
    fresh = ConversationStore(state_dir, INSTANCE)
    try:
        row_first = fresh.get_turn("a", first)
        row_second = fresh.get_turn("a", second)
        assert row_first is not None and row_second is not None
        assert row_first.state == "answered"
        assert row_second.state == "interrupted"
        assert row_second.body["context_basis"] is not None
        assert row_second.body["context_materialization"] is not None
    finally:
        fresh.close()


def test_scheduler_inputs_round_robin_and_candidate(sc: ConversationStore) -> None:
    sc.ensure("b")
    sc.ensure("a")
    assert sc.conversation_ids() == ["a", "b"]
    a1 = accepted(sc, "a", "i1")
    b1 = accepted(sc, "b", "i1")
    a2 = accepted(sc, "a", "i2")
    assert sc.running_conversations() == set()
    assert sc.claim("a", a1, None, 2) == "running"
    assert sc.running_conversations() == {"a"}
    assert sc.next_candidate("a") == a2
    assert sc.next_candidate("b") == b1
    sc.finish("a", a1, state="cancelled")
    assert sc.next_candidate("a") == a2


def test_scheduler_inputs_interrupt_candidate_priority(sc: ConversationStore) -> None:
    sc.ensure("a")
    first = accepted(sc, "a", "i1")
    accepted(sc, "a", "i2")
    assert sc.claim("a", first, None, 2) == "running"
    followup = interrupt(sc, "a", "i3", first)
    sc.finish("a", first, state="cancelled")
    assert sc.next_candidate("a") == followup


def test_pending_replies_ordering_and_save_delivery(
    sc: ConversationStore,
) -> None:
    from serafima_assistant.store import StateError

    sc.ensure("b")
    sc.ensure("a")
    b1 = accepted(sc, "b", "i1")
    a1 = accepted(sc, "a", "i1")
    a2 = accepted(sc, "a", "i2")
    assert sc.claim("a", a1, None, 2) == "running"
    assert sc.claim("b", b1, None, 2) == "running"
    sc.finish("a", a1, state="answered", output={"text": "ответ"})
    sc.finish("b", b1, state="answered", output={"text": "второй"})
    assert [
        (row.conversation_id, row.turn_id, row.handoff) for row in sc.pending_replies()
    ] == [
        ("a", a1, "pending"),
        ("b", b1, "pending"),
    ]
    updated = sc.save_delivery(
        "a", a1, handoff="offering", receipt=None, delivery_error=None
    )
    assert updated.handoff == "offering"
    receipt = {
        "message_id": f"assistant:{INSTANCE}:{'a'}:{a1}",
        "handoff": "accepted",
        "channel": "owner",
        "intent_sha256": "0" * 64,
        "receipt_ref": "ref-1",
    }
    accepted_row = sc.save_delivery(
        "a", a1, handoff="accepted", receipt=receipt, delivery_error=None
    )
    assert accepted_row.handoff == "accepted"
    assert accepted_row.body["receipt"] == receipt
    assert accepted_row.body["delivery_error"] is None
    assert [(row.conversation_id, row.turn_id) for row in sc.pending_replies()] == [
        ("b", b1),
    ]
    with pytest.raises(StateError):
        sc.save_delivery("a", a2, handoff="accepted", receipt=None, delivery_error=None)
    with pytest.raises(StateError):
        sc.save_delivery("a", a2, handoff="sent", receipt=None, delivery_error=None)


def test_startup_verify_is_bounded_and_full_verify_catches_old_corruption(
    tmp_path: Path,
) -> None:
    state_dir = tmp_path / "bounded"
    store = ConversationStore(state_dir, INSTANCE)
    store.ensure("c1")
    ids = [materialized(store, "c1", f"in-{i}", f"msg-{i}") for i in range(60)]
    for turn_id in ids:
        store.save_delivery(
            "c1", turn_id, handoff="offering", receipt=None, delivery_error=None
        )
        store.save_delivery(
            "c1",
            turn_id,
            handoff="accepted",
            receipt={
                "message_id": f"assistant:{INSTANCE}:c1:{turn_id}",
                "handoff": "accepted",
                "channel": "owner",
                "intent_sha256": "0" * 64,
                "receipt_ref": f"ref-{turn_id}",
            },
            delivery_error=None,
        )
    store.close()

    # Corrupt the oldest turn (outside the latest 50-turn startup window).
    raw = raw_connect(state_dir)
    raw.execute(
        "UPDATE turns SET request_sha256 = ? WHERE turn_id = ?",
        ("0" * 64, ids[0]),
    )
    raw.commit()
    raw.close()

    reopened = ConversationStore(state_dir, INSTANCE)
    try:
        with pytest.raises(StoreError, match="request_sha256"):
            reopened.verify_full_integrity()
    finally:
        reopened.close()
