from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from conftest import SC_BODY_KEYS, raw_connect, sc_payload
from serafima_assistant.inbox import ensure_v1, submit_v1
from serafima_assistant.store import ConversationStore, StoreError

INSTANCE = "assistant"


@pytest.fixture
def sc(tmp_path: Path) -> Iterator[ConversationStore]:
    store = ConversationStore(tmp_path / "state", INSTANCE)
    yield store
    store.close()


def raw_counters(state_dir: Path, conversation_id: str) -> tuple[int, int, int]:
    conn = raw_connect(state_dir)
    try:
        row = conn.execute(
            "SELECT last_accepted_seq, last_execution_seq, context_revision "
            "FROM conversations WHERE conversation_id=?",
            (conversation_id,),
        ).fetchone()
        return (row[0], row[1], row[2]) if row is not None else (-1, -1, -1)
    finally:
        conn.close()


def test_sc_creates_schema6_on_empty_dir(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    store = ConversationStore(state_dir, INSTANCE)
    store.close()
    assert (state_dir / "conversation.sqlite3").is_file()
    conn = raw_connect(state_dir)
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 6
        tables = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        assert {"conversations", "turns"} <= tables
        assert "result_events" not in tables
        assert "failure_events" not in tables
        indexes = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")
        }
        assert {"one_running", "pending_turns", "pending_replies"} <= indexes
    finally:
        conn.close()


def test_v4_db_migrates_cleanly_to_v6(tmp_path: Path) -> None:
    import hashlib
    import json
    from serafima_plugin_api.context import canonical_json
    from serafima_assistant.store import _new_sc_body

    state_dir = tmp_path / "state"
    state_dir.mkdir()
    db = state_dir / "conversation.sqlite3"
    req = sc_payload("a", "i1", "Привет")
    req_json = canonical_json(req)
    req_sha = hashlib.sha256(req_json.encode("utf-8")).hexdigest()
    body_json = json.dumps(_new_sc_body(), ensure_ascii=False, sort_keys=True)
    conn = sqlite3.connect(db)
    conn.executescript(
        """
        CREATE TABLE conversations (
          conversation_id TEXT PRIMARY KEY NOT NULL,
          last_accepted_seq INTEGER NOT NULL DEFAULT 0 CHECK(last_accepted_seq >= 0),
          last_execution_seq INTEGER NOT NULL DEFAULT 0 CHECK(last_execution_seq >= 0),
          context_revision INTEGER NOT NULL DEFAULT 0 CHECK(context_revision >= 0)
        );
        CREATE TABLE result_events (
          event_id TEXT PRIMARY KEY NOT NULL,
          request_json TEXT NOT NULL,
          request_sha256 TEXT NOT NULL,
          receipt_json TEXT NOT NULL,
          accepted_result_ref_json TEXT NOT NULL,
          goal TEXT NOT NULL,
          result_text TEXT NOT NULL,
          result_text_sha256 TEXT NOT NULL,
          model_payload_json TEXT NOT NULL,
          model_payload_sha256 TEXT NOT NULL
        );
        CREATE TABLE failure_events (
          event_id TEXT PRIMARY KEY NOT NULL,
          request_json TEXT NOT NULL,
          request_sha256 TEXT NOT NULL,
          receipt_json TEXT NOT NULL,
          source_json TEXT NOT NULL,
          template_version INTEGER NOT NULL CHECK(template_version > 0),
          message_text TEXT NOT NULL,
          message_sha256 TEXT NOT NULL
        );
        CREATE TABLE turns (
          turn_id TEXT PRIMARY KEY NOT NULL,
          conversation_id TEXT NOT NULL REFERENCES conversations(conversation_id),
          source_kind TEXT NOT NULL CHECK(source_kind IN ('user_input','work_result','work_failure')),
          input_id TEXT,
          event_id TEXT UNIQUE REFERENCES result_events(event_id),
          failure_event_id TEXT UNIQUE REFERENCES failure_events(event_id),
          accepted_seq INTEGER NOT NULL CHECK(accepted_seq > 0),
          request_json TEXT NOT NULL,
          request_sha256 TEXT NOT NULL,
          requested_mode TEXT NOT NULL CHECK(requested_mode IN ('queued','interrupt')),
          effective_mode TEXT NOT NULL CHECK(effective_mode IN ('queued','interrupt')),
          interrupt_target_turn_id TEXT REFERENCES turns(turn_id),
          admission_result TEXT NOT NULL CHECK(admission_result IN ('queued','interrupt_requested','target_finished')),
          execution_seq INTEGER CHECK(execution_seq IS NULL OR execution_seq > 0),
          state TEXT NOT NULL CHECK(state IN ('queued','running','answered','failed','cancelled','interrupted')),
          handoff TEXT NOT NULL CHECK(handoff IN ('none','pending','offering','accepted','rejected','unknown')),
          body_json TEXT NOT NULL
        );
        PRAGMA user_version=4;
        """
    )
    conn.execute("INSERT INTO conversations VALUES ('a', 1, 0, 0)")
    conn.execute(
        "INSERT INTO turns VALUES ('t1', 'a', 'user_input', 'i1', NULL, NULL, 1, ?, ?, "
        "'queued', 'queued', NULL, 'queued', NULL, 'queued', 'none', ?)",
        (req_json, req_sha, body_json),
    )
    conn.commit()
    conn.close()

    store = ConversationStore(state_dir, INSTANCE)
    try:
        row = store.get_turn("a", "t1")
        assert row is not None
        assert row.input_id == "i1"
        assert row.request["text"] == "Привет"
    finally:
        store.close()

    conn = raw_connect(state_dir)
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 6
        tables = {
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        assert "result_events" not in tables
        assert "failure_events" not in tables
        assert {"conversations", "turns"} <= tables
    finally:
        conn.close()


def test_as_v1_file_rejected_read_only(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    conn = sqlite3.connect(state_dir / "conversation.sqlite3")
    conn.executescript(
        "CREATE TABLE turns (seq INTEGER PRIMARY KEY AUTOINCREMENT, "
        "turn_id TEXT UNIQUE NOT NULL, state TEXT NOT NULL, handoff TEXT NOT NULL, "
        "body_json TEXT NOT NULL);"
        "CREATE TABLE inputs (seq INTEGER PRIMARY KEY AUTOINCREMENT, "
        "input_id TEXT UNIQUE NOT NULL, request_sha256 TEXT NOT NULL, "
        "payload_json TEXT NOT NULL, turn_id TEXT UNIQUE NOT NULL "
        "REFERENCES turns(turn_id));"
        "INSERT INTO turns (turn_id, state, handoff, body_json) "
        "VALUES ('t1', 'queued', 'none', '{}');"
        "INSERT INTO inputs (input_id, request_sha256, payload_json, turn_id) "
        "VALUES ('i1', 'x', '{}', 't1');"
        f"PRAGMA user_version={1}"
    )
    conn.commit()
    conn.close()
    db = state_dir / "conversation.sqlite3"
    before = db.read_bytes()
    with pytest.raises(StoreError):
        ConversationStore(state_dir, INSTANCE)
    assert db.read_bytes() == before
    conn = raw_connect(state_dir)
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM inputs").fetchone()[0] == 1
    finally:
        conn.close()


def test_version0_with_user_table_rejected(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    db = state_dir / "conversation.sqlite3"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE alien (x INTEGER)")
    conn.commit()
    conn.close()
    before = db.read_bytes()
    with pytest.raises(StoreError):
        ConversationStore(state_dir, INSTANCE)
    assert db.read_bytes() == before


def test_corrupt_file_rejected_read_only(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    db = state_dir / "conversation.sqlite3"
    db.write_bytes(b"not a database" * 64)
    with pytest.raises(StoreError):
        ConversationStore(state_dir, INSTANCE)
    assert db.read_bytes() == b"not a database" * 64


def test_schema_checks_enforced(sc: ConversationStore, tmp_path: Path) -> None:
    sc.ensure("a")
    conn = raw_connect(tmp_path / "state")
    try:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO turns (turn_id, conversation_id, input_id, accepted_seq, "
                "request_json, request_sha256, requested_mode, effective_mode, "
                "admission_result, state, handoff, body_json) "
                "VALUES ('t', 'a', 'x', 1, '{}', 'sha', 'queued', 'queued', "
                "'queued', 'paused', 'none', '{}')"
            )
    finally:
        conn.close()


def test_ensure_idempotent(sc: ConversationStore, tmp_path: Path) -> None:
    ref = ensure_v1(sc, {"conversation_id": "a"})
    assert ref == {
        "conversation_ref": {
            "provider_instance_id": INSTANCE,
            "conversation_id": "a",
        }
    }
    ensure_v1(sc, {"conversation_id": "a"})
    conn = raw_connect(tmp_path / "state")
    try:
        assert conn.execute("SELECT COUNT(*) FROM conversations").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM turns").fetchone()[0] == 0
    finally:
        conn.close()
    assert raw_counters(tmp_path / "state", "a") == (0, 0, 0)


def test_ensure_rejects_bad_id_without_creating(sc: ConversationStore) -> None:
    from serafima_plugin_api import ServiceError

    with pytest.raises(ServiceError) as exc:
        ensure_v1(sc, {"conversation_id": "Big"})
    assert exc.value.code == "bad_request"
    with pytest.raises(ServiceError) as exc:
        sc.get_turn("Big", "t")
    assert exc.value.code == "conversation_not_found"


def test_submit_queued_receipt_and_row(sc: ConversationStore, tmp_path: Path) -> None:
    sc.ensure("a")
    receipt = submit_v1(sc, sc_payload())
    assert receipt == {
        "conversation_id": "a",
        "input_id": "i1",
        "turn_id": receipt["turn_id"],
        "accepted_seq": 1,
        "requested_mode": "queued",
        "effective_mode": "queued",
        "target_turn_id": None,
        "result": "queued",
    }
    row = sc.get_turn("a", receipt["turn_id"])
    assert row is not None
    assert row.state == "queued"
    assert row.handoff == "none"
    assert row.accepted_seq == 1
    assert row.execution_seq is None
    assert row.requested_mode == "queued"
    assert row.effective_mode == "queued"
    assert row.interrupt_target_turn_id is None
    assert row.admission_result == "queued"
    assert set(row.body) == SC_BODY_KEYS
    assert "prepared_messages" not in row.body
    assert row.body["cancel_requested"] is False
    assert row.body["context_basis"] is None
    assert row.body["context_materialization"] is None
    assert row.body["execution"] is None
    assert raw_counters(tmp_path / "state", "a") == (1, 0, 0)


def test_repeat_submit_returns_same_receipt(
    sc: ConversationStore, tmp_path: Path
) -> None:
    sc.ensure("a")
    first = submit_v1(sc, sc_payload())
    second = submit_v1(sc, sc_payload())
    assert second == first
    assert raw_counters(tmp_path / "state", "a") == (1, 0, 0)
    conn = raw_connect(tmp_path / "state")
    try:
        assert conn.execute("SELECT COUNT(*) FROM turns").fetchone()[0] == 1
    finally:
        conn.close()


def test_repeat_interrupt_after_terminal_keeps_original_decision(
    sc: ConversationStore, tmp_path: Path
) -> None:
    sc.ensure("a")
    target = submit_v1(sc, sc_payload(input_id="i1"))["turn_id"]
    assert sc.claim("a", target, {"run_id": "r", "call_id": "c"}, 2) == "running"
    request = sc_payload(input_id="i4", mode="interrupt", target_turn_id=target)
    first = submit_v1(sc, request)
    assert first["effective_mode"] == "interrupt"
    assert first["result"] == "interrupt_requested"
    assert first["accepted_seq"] == 2
    sc.finish("a", target, state="cancelled")
    again = submit_v1(sc, request)
    assert again == first
    assert raw_counters(tmp_path / "state", "a") == (2, 1, 1)
    conn = raw_connect(tmp_path / "state")
    try:
        assert conn.execute("SELECT COUNT(*) FROM turns").fetchone()[0] == 2
    finally:
        conn.close()


def test_new_interrupt_to_answered_target_falls_back_to_queued(
    sc: ConversationStore,
) -> None:
    sc.ensure("a")
    target = submit_v1(sc, sc_payload(input_id="i1"))["turn_id"]
    assert sc.claim("a", target, None, 2) == "running"
    sc.finish(
        "a",
        target,
        state="answered",
        output={"text": "ответ", "appended_messages": [], "model_calls": 1},
    )
    receipt = submit_v1(
        sc, sc_payload(input_id="i5", mode="interrupt", target_turn_id=target)
    )
    assert receipt["requested_mode"] == "interrupt"
    assert receipt["effective_mode"] == "queued"
    assert receipt["target_turn_id"] == target
    assert receipt["result"] == "target_finished"
    assert receipt["accepted_seq"] == 2
    row = sc.get_turn("a", receipt["turn_id"])
    assert row is not None
    assert row.state == "queued"
    assert row.effective_mode == "queued"
    assert row.admission_result == "target_finished"
    preserved = sc.get_turn("a", target)
    assert preserved is not None
    assert preserved.state == "answered"
    assert preserved.handoff == "pending"
    assert preserved.body["reply"] == {
        "id": f"{INSTANCE}:a:{target}:reply",
        "text": "ответ",
    }


def test_conflict_on_different_payload(sc: ConversationStore, tmp_path: Path) -> None:
    from serafima_plugin_api import ServiceError

    sc.ensure("a")
    first = submit_v1(sc, sc_payload())
    with pytest.raises(ServiceError) as exc:
        submit_v1(sc, sc_payload(text="другой текст"))
    assert exc.value.code == "input_id_conflict"
    assert raw_counters(tmp_path / "state", "a") == (1, 0, 0)
    conn = raw_connect(tmp_path / "state")
    try:
        assert conn.execute("SELECT COUNT(*) FROM turns").fetchone()[0] == 1
    finally:
        conn.close()
    row = sc.get_turn("a", first["turn_id"])
    assert row is not None
    assert row.state == "queued"


def test_submit_unknown_conversation_rejected(
    sc: ConversationStore, tmp_path: Path
) -> None:
    from serafima_plugin_api import ServiceError

    with pytest.raises(ServiceError) as exc:
        submit_v1(sc, sc_payload())
    assert exc.value.code == "conversation_not_found"
    conn = raw_connect(tmp_path / "state")
    try:
        assert conn.execute("SELECT COUNT(*) FROM conversations").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM turns").fetchone()[0] == 0
    finally:
        conn.close()


def test_interrupt_queued_target_rejected_without_accept(
    sc: ConversationStore, tmp_path: Path
) -> None:
    from serafima_plugin_api import ServiceError

    sc.ensure("a")
    target = submit_v1(sc, sc_payload(input_id="i1"))["turn_id"]
    with pytest.raises(ServiceError) as exc:
        submit_v1(
            sc, sc_payload(input_id="i2", mode="interrupt", target_turn_id=target)
        )
    assert exc.value.code == "target_not_running"
    assert raw_counters(tmp_path / "state", "a") == (1, 0, 0)
    conn = raw_connect(tmp_path / "state")
    try:
        assert conn.execute("SELECT COUNT(*) FROM turns").fetchone()[0] == 1
    finally:
        conn.close()


def test_interrupt_unknown_target_rejected_without_accept(
    sc: ConversationStore, tmp_path: Path
) -> None:
    from serafima_plugin_api import ServiceError

    sc.ensure("a")
    with pytest.raises(ServiceError) as exc:
        submit_v1(
            sc, sc_payload(input_id="i2", mode="interrupt", target_turn_id="missing")
        )
    assert exc.value.code == "not_found"
    assert raw_counters(tmp_path / "state", "a") == (0, 0, 0)
    conn = raw_connect(tmp_path / "state")
    try:
        assert conn.execute("SELECT COUNT(*) FROM turns").fetchone()[0] == 0
    finally:
        conn.close()


def test_interrupt_foreign_target_rejected_without_accept(
    sc: ConversationStore, tmp_path: Path
) -> None:
    from serafima_plugin_api import ServiceError

    sc.ensure("a")
    sc.ensure("b")
    foreign = submit_v1(sc, sc_payload(conversation_id="b", input_id="b1"))["turn_id"]
    with pytest.raises(ServiceError) as exc:
        submit_v1(
            sc,
            sc_payload(
                conversation_id="a",
                input_id="a1",
                mode="interrupt",
                target_turn_id=foreign,
            ),
        )
    assert exc.value.code == "target_mismatch"
    assert raw_counters(tmp_path / "state", "a") == (0, 0, 0)
    assert raw_counters(tmp_path / "state", "b") == (1, 0, 0)


def test_interrupt_running_target_sets_cancel_requested(
    sc: ConversationStore, tmp_path: Path
) -> None:
    sc.ensure("a")
    target = submit_v1(sc, sc_payload(input_id="i1"))["turn_id"]
    assert sc.claim("a", target, {"run_id": "r", "call_id": "c"}, 2) == "running"
    receipt = submit_v1(
        sc, sc_payload(input_id="i4", mode="interrupt", target_turn_id=target)
    )
    assert receipt["effective_mode"] == "interrupt"
    assert receipt["result"] == "interrupt_requested"
    assert receipt["target_turn_id"] == target
    assert receipt["accepted_seq"] == 2
    row = sc.get_turn("a", target)
    assert row is not None
    assert row.state == "running"
    assert row.body["cancel_requested"] is True
    assert raw_counters(tmp_path / "state", "a") == (2, 1, 0)
