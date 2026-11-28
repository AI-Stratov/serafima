from __future__ import annotations

import asyncio
import json
from copy import deepcopy

import pytest
from serafima_plugin_api import ConfigError, ServiceError
from serafima_plugin_sdk.clients.assistant_change import AssistantChangeClient
from serafima_plugin_sdk.contracts import (
    change_execution as e,
    change_ingress as i,
    change_outcome as o,
)

from serafima_assistant.change_store import ChangeConversationStore
from serafima_assistant.store import ConversationStore, StoreError
from serafima_assistant.directory import prepare_directory_state
from serafima_assistant.triggers import canonical_list_bytes, sha256_hex
from serafima_plugin_sdk import build_model_payload

from change_support import Rig, source
from serafima_plugin_api.context import canonical_json
from conftest import event_payload, RESULT_GOAL, RESULT_TEXT, sc_payload


@pytest.mark.asyncio
async def test_exact_return_is_one_distinct_event_and_duplicate_ack_precedes_all_source_reads(
    tmp_path, monkeypatch
):
    rig = await Rig(tmp_path, monkeypatch).open()
    try:
        client = AssistantChangeClient(
            lambda value, context: rig.invoke("assistant.change.accept.v1", value)
        )
        receipt = await client.accept(rig.event)
        assert [alias for alias, _ in rig.calls] == [
            "change_source",
            "change_ingress",
            "change_route",
        ]
        row = rig.plugin._require_store().get_turn("main", receipt["turn_id"])
        assert (
            row.source_kind == "change_outcome"
            and row.input_id is None
            and row.event_id is None
            and row.failure_event_id is None
        )
        rig.error = ServiceError("unavailable", "Source now unavailable", {})
        assert await client.accept(rig.event) == receipt and len(rig.calls) == 3
        changed = deepcopy(rig.event)
        changed["reply_to"]["destination"] = "another-target"
        with pytest.raises(ServiceError) as error:
            await client.accept(changed)
        assert error.value.code == "change_event_conflict" and len(rig.calls) == 3
        await rig.close()
        rig = await Rig(tmp_path, monkeypatch).open(fresh=False)
        rig.error = ServiceError("unavailable", "Source now unavailable", {})
        assert await rig.invoke("assistant.change.accept.v1", rig.event) == receipt
        assert (
            rig.calls == []
            and rig.plugin._require_store()
            ._conn.execute("SELECT count(*) FROM change_events")
            .fetchone()[0]
            == 1
        )
    finally:
        await rig.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["failed", "cancelled", "blocked_unknown"])
async def test_nonaccepted_outcome_is_atomic_deterministic_zero_model_and_not_user_input(
    tmp_path, monkeypatch, kind
):
    rig = await Rig(tmp_path, monkeypatch, kind=kind).open()
    try:
        receipt = await rig.invoke("assistant.change.accept.v1", rig.event)
        payload = {"conversation_id": "main", "turn_id": receipt["turn_id"]}
        output = await rig.invoke("assistant.process.v1", payload)
        assert output["state"] == "answered" and rig.model_calls == 0
        entry = await AssistantChangeClient(
            lambda value, context: rig.invoke("assistant.get.v4", value)
        ).get_v4(payload)
        assert (
            entry["trigger"]["source_kind"] == "change_outcome"
            and entry["trigger"]["kind"] == kind
        )
        assert entry["trigger"]["outcome_ref"] == rig.event["outcome_ref"]
        assert entry["text"] and "reaction_agent" not in [name for name, _ in rig.calls]
        with pytest.raises(ServiceError) as error:
            await rig.invoke("assistant.get.v3", payload)
        assert error.value.code == "unsupported_protocol"
        with pytest.raises(ServiceError) as error:
            await rig.invoke("assistant.origin.read.v0", payload)
        assert error.value.code == "origin_unavailable"
        await rig.close()
        rig = await Rig(tmp_path, monkeypatch, kind=kind).open(fresh=False)
        assert (await rig.invoke("assistant.process.v1", payload))[
            "state"
        ] == "answered" and rig.model_calls == 0
    finally:
        await rig.close()


@pytest.mark.asyncio
async def test_accepted_outcome_uses_only_existing_reaction_agent_once_and_v4_history(
    tmp_path, monkeypatch
):
    rig = await Rig(tmp_path, monkeypatch, kind="accepted").open()
    try:
        receipt = await rig.invoke("assistant.change.accept.v1", rig.event)
        payload = {"conversation_id": "main", "turn_id": receipt["turn_id"]}
        assert (await rig.invoke("assistant.process.v1", payload))[
            "state"
        ] == "answered"
        assert (await rig.invoke("assistant.process.v1", payload))[
            "state"
        ] == "answered"
        aliases = [name for name, _ in rig.calls]
        assert (
            aliases.count("reaction_agent") == 1
            and "agent" not in aliases
            and "context" not in aliases
            and "context_enrichment" not in aliases
        )
        assert rig.model_calls == 1
        page = await AssistantChangeClient(
            lambda value, context: rig.invoke("assistant.history.v4", value)
        ).history_v4(
            {"conversation_id": "main", "before_entry_seq": None, "limit": 100}
        )
        assert (
            len(page["entries"]) == 1
            and page["entries"][0]["trigger"]["kind"] == "accepted"
        )
        with pytest.raises(ServiceError) as error:
            await rig.invoke(
                "assistant.history.v3",
                {"conversation_id": "main", "before_entry_seq": None, "limit": 100},
            )
        assert error.value.code == "unsupported_protocol"
    finally:
        await rig.close()


@pytest.mark.asyncio
async def test_interrupted_actual_reaction_joins_then_cold_reopen_never_calls_model_again(
    tmp_path, monkeypatch
):
    rig = await Rig(tmp_path, monkeypatch, kind="accepted").open()
    entered, release = asyncio.Event(), asyncio.Event()
    task = None
    try:
        receipt = await rig.invoke("assistant.change.accept.v1", rig.event)

        async def hold():
            entered.set()
            await release.wait()

        rig.before_model = hold
        payload = {"conversation_id": "main", "turn_id": receipt["turn_id"]}
        task = asyncio.create_task(rig.invoke("assistant.process.v1", payload))
        await asyncio.wait_for(entered.wait(), 1)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        assert rig.model_calls == 1
        await rig.close()
        rig = await Rig(tmp_path, monkeypatch, kind="accepted").open(fresh=False)
        assert (await rig.invoke("assistant.process.v1", payload))[
            "state"
        ] == "interrupted"
        assert rig.model_calls == 0
    finally:
        release.set()
        if task is not None:
            await asyncio.gather(task, return_exceptions=True)
        await rig.close()


@pytest.mark.asyncio
async def test_foreign_configured_provider_and_raw_hash_failure_create_no_event(
    tmp_path, monkeypatch
):
    rig = await Rig(tmp_path, monkeypatch).open()
    try:
        foreign = deepcopy(rig.event)
        foreign["route_ref"]["provider_instance_id"] = "foreign"
        with pytest.raises(ServiceError) as error:
            await rig.invoke("assistant.change.accept.v1", foreign)
        assert error.value.code == "change_target_mismatch" and rig.calls == []
        rig.captured["outcome"]["outcome_json"] += " "
        with pytest.raises(ServiceError) as error:
            await rig.invoke("assistant.change.accept.v1", rig.event)
        assert error.value.code == "change_ingress_protocol_error"
        assert (
            rig.plugin._require_store()
            ._conn.execute("SELECT count(*) FROM change_events")
            .fetchone()[0]
            == 0
        )
    finally:
        await rig.close()


@pytest.mark.asyncio
async def test_hash_correct_route_from_other_workspace_generation_is_not_authority(
    tmp_path, monkeypatch
):
    rig = await Rig(tmp_path, monkeypatch).open()
    try:
        route = json.loads(rig.captured["route"]["route_json"])
        route["authority"][
            "workspace_generation"
        ] = "00000000-0000-4000-8000-000000000099"
        ref = {**rig.event["route_ref"], "sha256": e.change_sha256(route)}
        rig.captured["route"] = {
            "route_ref": ref,
            "route_json": e.canonical_change_bytes(route).decode(),
        }
        record = rig.captured["ingress"]
        record["ingress"]["route_ref"] = ref
        record["receipt"]["route_ref"] = ref
        record["receipt"]["ingress_sha256"] = e.change_sha256(record["ingress"])
        body = json.loads(rig.captured["outcome"]["outcome_json"])
        body.update(route_ref=ref, ingress_sha256=record["receipt"]["ingress_sha256"])
        body["outcome_id"] = e.change_sha256(
            {
                name: body[name]
                for name in (
                    "work_ref",
                    "work_revision",
                    "kind",
                    "route_ref",
                    "ingress_sha256",
                    "execution_input_sha256",
                    "payload",
                )
            }
        )
        outcome = {
            **rig.event["outcome_ref"],
            "outcome_id": body["outcome_id"],
            "sha256": e.change_sha256(body),
        }
        rig.captured["outcome"] = {
            "outcome_ref": outcome,
            "outcome_json": e.canonical_change_bytes(body).decode(),
        }
        rig.event.update(
            route_ref=ref,
            outcome_ref=outcome,
            event_id=o.change_event_id(outcome, ref, rig.authority["scope_sha256"]),
        )
        i.validate_change_route_read_output(rig.captured["route"])
        o.correlate_change_outcome_ingress(record, rig.captured["outcome"])
        with pytest.raises(ServiceError) as error:
            await rig.invoke("assistant.change.accept.v1", rig.event)
        assert error.value.code == "change_target_mismatch"
        assert (
            rig.plugin._require_store()
            ._conn.execute("SELECT count(*) FROM change_events")
            .fetchone()[0]
            == 0
            and rig.model_calls == 0
        )
    finally:
        await rig.close()


@pytest.mark.asyncio
async def test_event_and_turn_rollback_together_on_actual_sqlite_insert_failure(
    tmp_path, monkeypatch
):
    rig = await Rig(tmp_path, monkeypatch).open()
    try:
        connection = rig.plugin._require_store()._conn
        connection.execute(
            "CREATE TEMP TRIGGER fail_change_turn BEFORE INSERT ON turns BEGIN SELECT RAISE(ABORT,'owned publication fault'); END"
        )
        with pytest.raises(ServiceError) as error:
            await rig.invoke("assistant.change.accept.v1", rig.event)
        assert error.value.code == "assistant_store_error"
        assert (
            connection.execute("SELECT count(*) FROM change_events").fetchone()[0] == 0
        )
        assert (
            connection.execute(
                "SELECT last_accepted_seq FROM conversations WHERE conversation_id='main'"
            ).fetchone()[0]
            == 0
        )
        await rig.close()
        rig = await Rig(tmp_path, monkeypatch).open(fresh=False)
        assert (await rig.invoke("assistant.change.accept.v1", rig.event))[
            "accepted_seq"
        ] == 1
    finally:
        await rig.close()


@pytest.mark.asyncio
async def test_close_cancels_and_awaits_held_source_read_before_closing_writer(
    tmp_path, monkeypatch
):
    rig = await Rig(tmp_path, monkeypatch).open()
    entered, release = asyncio.Event(), asyncio.Event()

    async def hold(alias):
        entered.set()
        await release.wait()

    rig.before = hold
    task = asyncio.create_task(rig.invoke("assistant.change.accept.v1", rig.event))
    await asyncio.wait_for(entered.wait(), 1)
    await rig.close()
    assert task.done() and rig.plugin._change_calls == set()
    with pytest.raises(asyncio.CancelledError):
        await task
    rig = await Rig(tmp_path, monkeypatch).open(fresh=False)
    try:
        assert (
            rig.plugin._require_store()
            ._conn.execute("SELECT count(*) FROM change_events")
            .fetchone()[0]
            == 0
        )
    finally:
        await rig.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "foreign", ["work", "workspace_generation", "assistant_generation"]
)
async def test_foreign_binding_and_old_factory_refuse_schema6_without_mutating_database(
    tmp_path, monkeypatch, foreign
):
    rig = await Rig(tmp_path, monkeypatch).open()
    authority = rig.authority
    await rig.close()
    path = tmp_path / "conversation.sqlite3"
    before = path.read_bytes()
    narrow = {
        name: authority[name]
        for name in ("scope", "scope_sha256", "assistant_generation")
    }
    with pytest.raises(StoreError):
        ConversationStore(tmp_path, "assistant", directory_authority=narrow)
    changed = deepcopy(authority)
    if foreign != "work":
        changed[foreign] = "00000000-0000-4000-8000-000000000099"
    with pytest.raises(ConfigError):
        ChangeConversationStore(
            tmp_path,
            "assistant",
            authority=changed,
            work_provider="foreign" if foreign == "work" else "change_work",
            workspace_provider="workspace",
        )
    assert path.read_bytes() == before


@pytest.mark.asyncio
async def test_next_user_turn_keeps_real_origin_and_cold_frozen_basis_after_change_reply(
    tmp_path, monkeypatch
):
    rig = await Rig(tmp_path, monkeypatch, kind="accepted").open()
    try:
        receipt = await rig.invoke("assistant.change.accept.v1", rig.event)
        await rig.invoke(
            "assistant.process.v1",
            {"conversation_id": "main", "turn_id": receipt["turn_id"]},
        )
        user = await rig.invoke(
            "assistant.submit.v1",
            {
                "conversation_id": "main",
                "input_id": "next-real-input",
                "text": "Продолжим обсуждение",
                "source_ref": "fixture:owner-next",
                "reply_to": rig.event["reply_to"],
                "mode": "queued",
            },
        )
        payload = {"conversation_id": "main", "turn_id": user["turn_id"]}
        assert (await rig.invoke("assistant.process.v1", payload))[
            "state"
        ] == "answered"
        called = [value for alias, value in rig.calls if alias == "agent"]
        assert (
            len(called) == 1
            and called[0]["invocation_context"]["turn_id"] == user["turn_id"]
        )
        assert called[0]["invocation_context"]["turn_id"] != receipt["turn_id"]
        basis = (
            rig.plugin._require_store()
            .get_turn("main", user["turn_id"])
            .body["context_basis"]
        )
        assert basis["sources"][0]["source_kind"] == "change_outcome"
        await rig.close()

        rig = await Rig(tmp_path, monkeypatch, kind="accepted").open(fresh=False)
        assert (
            rig.plugin._require_store()
            .get_turn("main", user["turn_id"])
            .body["context_basis"]
            == basis
        )
        assert (await rig.invoke("assistant.process.v1", payload))[
            "state"
        ] == "answered" and rig.model_calls == 0
    finally:
        await rig.close()


@pytest.mark.asyncio
async def test_schema5_to6_keeps_every_legacy_business_column_and_frozen_basis_byte(
    tmp_path, monkeypatch
):
    rig = Rig(tmp_path, monkeypatch)
    narrow = {
        name: rig.authority[name]
        for name in ("scope", "scope_sha256", "assistant_generation")
    }
    prepare_directory_state(tmp_path, "assistant", narrow, fresh=True)
    old = ConversationStore(tmp_path, "assistant", directory_authority=narrow)
    user = old.admit(sc_payload(conversation_id="main", text="Legacy turn"))
    old.claim("main", user["turn_id"], None, 2)
    messages = [
        {"role": "system", "content": "Fixture"},
        {"role": "user", "content": "Legacy turn"},
    ]
    old.save_materialization(
        "main",
        user["turn_id"],
        {
            "blocks": [],
            "used_source_turn_ids": [],
            "prepared_messages": messages,
            "prepared_sha256": sha256_hex(canonical_list_bytes(messages)),
        },
        enrichment_observation={
            "provider_instance_id": "workspace",
            "status": "not_applicable",
            "error": None,
        },
    )
    old.finish(
        "main",
        user["turn_id"],
        state="answered",
        output={
            "text": "Legacy reply",
            "appended_messages": [
                {"role": "assistant", "content": "Legacy reply", "tool_calls": []}
            ],
            "model_calls": 1,
            "tool_calls": 0,
        },
    )
    event = event_payload(conversation_id="main")
    old.accept_event(
        event,
        goal=RESULT_GOAL,
        result_text=RESULT_TEXT,
        model_payload=build_model_payload(
            RESULT_TEXT, RESULT_GOAL, event["accepted_result_ref"]
        ),
    )
    tables = (
        "conversations",
        "turns",
        "result_events",
        "failure_events",
        "directory_authority",
        "context_enrichment",
    )
    columns = {
        table: ",".join(
            row[1] for row in old._conn.execute("PRAGMA table_info(" + table + ")")
        )
        for table in tables
    }
    protected = {
        table: [
            tuple(row)
            for row in old._conn.execute(
                "SELECT " + columns[table] + " FROM " + table + " ORDER BY rowid"
            )
        ]
        for table in tables
    }
    old.close()
    await rig.open(fresh=False)
    try:
        store = rig.plugin._require_store()
        assert store._conn.execute("PRAGMA user_version").fetchone()[0] == 6
        for table in tables:
            assert [
                tuple(row)
                for row in store._conn.execute(
                    "SELECT " + columns[table] + " FROM " + table + " ORDER BY rowid"
                )
            ] == protected[table]
        assert store.get_turn("main", user["turn_id"]).state == "answered"
    finally:
        await rig.close()


@pytest.mark.asyncio
async def test_v4_utf8_history_returns_complete_bounded_pages_without_a_cursor_loop(
    tmp_path, monkeypatch
):
    rig = await Rig(tmp_path, monkeypatch).open()
    try:
        for number in range(1, 36):
            rig.event, rig.captured = source(
                goal="🧪" * 7998 + str(number), serial=number
            )
            assert (await rig.invoke("assistant.change.accept.v1", rig.event))[
                "accepted_seq"
            ] == number
        client = AssistantChangeClient(
            lambda value, context: rig.invoke("assistant.history.v4", value)
        )
        before = None
        entries = []
        pages = 0
        while True:
            page = await client.history_v4(
                {"conversation_id": "main", "before_entry_seq": before, "limit": 100}
            )
            assert len(canonical_json(page).encode()) <= 1048576 and page["entries"]
            entries.extend(row["accepted_seq"] for row in page["entries"])
            after = page["next_before_entry_seq"]
            assert (
                after is None
                or after == page["entries"][0]["accepted_seq"]
                and (before is None or after < before)
            )
            before = after
            pages += 1
            if before is None:
                break
        assert (
            pages > 1
            and len(entries) == len(set(entries)) == 35
            and sorted(entries) == list(range(1, 36))
        )
        assert rig.model_calls == 0
    finally:
        await rig.close()
