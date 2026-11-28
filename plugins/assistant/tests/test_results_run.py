from __future__ import annotations

import asyncio
from collections.abc import Iterator
from pathlib import Path
from typing import cast

import pytest
from serafima_plugin_api import JsonObject
from serafima_plugin_api.context import canonical_json
from serafima_plugin_sdk import AgentClient, ScopedAssistantContextClient, WorkClient

from conftest import (
    CONTEXT,
    RESULT_GOAL,
    RESULT_TEXT,
    TARGET,
    Gate,
    event_payload,
    make_plugin,
    raw_connect,
    result_ref,
    sc_payload,
    work_stub,
)
from serafima_assistant import triggers
from serafima_assistant.context import materialize_turn, process_turn
from serafima_assistant.replies import intent_sha256
from serafima_assistant.results import accept_event, get_result
from serafima_assistant.store import ConversationStore, SCTurnRow, sc_reply_id

pytestmark = pytest.mark.asyncio

INSTANCE = "assistant"
PROMPT = "Ты Сима, тестовый ассистент."
NO_OMISSION = "\n\nКонтекст разговора: опущенных исполнений нет."
LIMITS: dict[str, int] = {
    "max_history_turns": 8,
    "max_context_chars": 4000,
    "max_prepared_chars": 24000,
}

GOLDEN_PAYLOAD_JSON = (
    '{"accepted_result_ref":{"result_id":"result_1",'
    '"sha256":"2309994801cb9d708708049c4d9fe91a2efd4feb63499212cde56f1aebb3743b",'
    '"work_ref":{"provider_instance_id":"work_ar","work_id":"work_1"}},'
    '"excerpt_policy":"head4000_tail2000.v0","goal":"Проверить README, без изменений.",'
    '"head":"Отчёт:\\nПроверка 🧪 завершена.","kind":"work_result","omitted_chars":0,'
    '"tail":"","text_sha256":"2309994801cb9d708708049c4d9fe91a2efd4feb63499212cde56f1aebb3743b",'
    '"total_chars":28}'
)
GOLDEN_CARRIER = "Внешний результат работы:\n" + GOLDEN_PAYLOAD_JSON
SAME_CARRIER_USER_CANCELLED = (
    "b03340adf921952f79f67d736b6b47bf8ee7c6444bc3b84397f9284ee3d76523"
)
SAME_CARRIER_RESULT_CANCELLED = (
    "27491ad2ef5be0b53c90d35af34665c875aac3cf5f77cd27d67a66111af0b3b7"
)
RESULT_ANSWERED_GROUP = (
    "4769b7e0ec6249de6fdd98893a2bf8977d7ff77bebed959317e096ae78d60527"
)


def state_dir(tmp_path: Path) -> Path:
    return tmp_path / "state"


@pytest.fixture
def sc(tmp_path: Path) -> Iterator[ConversationStore]:
    store = ConversationStore(tmp_path / "state", INSTANCE)
    yield store
    store.close()


def row(sc: ConversationStore, conversation_id: str, turn_id: str) -> SCTurnRow:
    found = sc.get_turn(conversation_id, turn_id)
    assert found is not None
    return found


def claim(
    sc: ConversationStore, conversation_id: str, turn_id: str, **overrides: int
) -> str:
    return sc.claim(
        conversation_id,
        turn_id,
        None,
        2,
        source_prompt=PROMPT,
        **{**LIMITS, **overrides},
    )


def user_turn(sc: ConversationStore, conversation_id: str, input_id: str) -> str:
    return str(
        sc.admit(sc_payload(conversation_id=conversation_id, input_id=input_id))[
            "turn_id"
        ]
    )


def interrupt_turn(
    sc: ConversationStore, conversation_id: str, input_id: str, target: str
) -> str:
    return str(
        sc.admit(
            sc_payload(
                conversation_id=conversation_id,
                input_id=input_id,
                mode="interrupt",
                target_turn_id=target,
            )
        )["turn_id"]
    )


def work(reads: list[JsonObject], **kwargs: object) -> WorkClient:
    return WorkClient(work_stub(reads, **kwargs))  # type: ignore[arg-type]


async def accept(
    sc: ConversationStore, payload: JsonObject | None = None, **work_kwargs: object
) -> JsonObject:
    reads: list[JsonObject] = []
    return await accept_event(
        sc, work(reads, **work_kwargs), payload or event_payload()
    )


def simple_output(text: str) -> dict[str, object]:
    return {
        "text": text,
        "appended_messages": [{"role": "assistant", "content": text, "tool_calls": []}],
        "model_calls": 1,
        "tool_calls": 0,
    }


def collect_stub(calls: list[JsonObject], blocks: list[JsonObject] | None = None):
    sent = [dict(item) for item in (blocks or [])]

    async def caller(payload: JsonObject, context: object) -> JsonObject:
        calls.append(dict(payload))
        return {"blocks": [dict(item) for item in sent]}

    return caller


def agent_stub(calls: list[JsonObject] | None = None, text: str = "готово"):
    async def caller(payload: JsonObject, context: object) -> JsonObject:
        if calls is not None:
            calls.append(dict(payload))
        return simple_output(text)

    return caller


def never_agent(name: str):
    async def caller(payload: JsonObject, context: object) -> JsonObject:
        raise AssertionError(f"{name} не должен вызываться")

    return caller


def reaction_stub(
    calls: list[list[JsonObject]],
    *,
    text: str = "Отчёт принят",
    gate: Gate | None = None,
):
    async def caller(payload: JsonObject, context: object) -> JsonObject:
        if gate is not None:
            gate.entered.set()
            await gate.wait_release()
        calls.append(cast("list[JsonObject]", payload["messages"]))
        return simple_output(text)

    return caller


async def run_turn(
    sc: ConversationStore,
    conversation_id: str,
    turn_id: str,
    *,
    collect,
    agent,
    reaction=None,
    **limits: int,
) -> JsonObject:
    if reaction is None:
        reaction = never_agent("reaction_agent")
    agent = AgentClient(agent)
    reaction = AgentClient(reaction)
    collect = ScopedAssistantContextClient(collect)  # type: ignore[arg-type]
    return cast(
        JsonObject,
        await process_turn(
            sc,
            conversation_id,
            turn_id,
            execution=None,
            max_active_conversations=2,
            source_prompt=PROMPT,
            context_client=collect,
            agent_client=agent,
            reaction_agent_client=reaction,
            context=None,
            register_cancel_event=lambda: None,
            **{**LIMITS, **limits},
        ),
    )


async def run_result(
    sc: ConversationStore,
    turn_id: str,
    reaction,
    *,
    conversation_id: str = "a",
    collect: ScopedAssistantContextClient | None = None,
    **limits: int,
) -> JsonObject:
    return await run_turn(
        sc,
        conversation_id,
        turn_id,
        collect=collect or collect_stub([]),
        agent=never_agent("agent"),
        reaction=reaction,
        **limits,
    )


async def run_user(
    sc: ConversationStore,
    turn_id: str,
    *,
    conversation_id: str = "a",
) -> JsonObject:
    return await run_turn(
        sc,
        conversation_id,
        turn_id,
        collect=collect_stub([]),
        agent=agent_stub(),
    )


def group_hash(kind: str, group: list[JsonObject]) -> str:
    return triggers.sha256_hex(
        canonical_json({"source_kind": kind, "messages": group}).encode("utf-8")
    )


def prepared_len(messages: list[JsonObject]) -> int:
    return len(triggers.canonical_list_text(messages))


def receipt_for(payload: JsonObject, handoff: str) -> JsonObject:
    return {
        "message_id": payload["message_id"],
        "handoff": handoff,
        "channel": "not_observed",
        "intent_sha256": intent_sha256(payload),
        "receipt_ref": f"fixture:{payload['message_id']}",
    }


async def wait_state(state: Path, turn_id: str, timeout: float = 2.0) -> str:
    async def poll() -> str:
        while True:
            conn = raw_connect(state)
            try:
                found = conn.execute(
                    "SELECT state FROM turns WHERE turn_id = ?", (turn_id,)
                ).fetchone()
            finally:
                conn.close()
            if found is not None and found[0] not in ("queued", "running"):
                return str(found[0])
            await asyncio.sleep(0.01)

    return await asyncio.wait_for(poll(), timeout)


async def raw_state(state: Path, turn_id: str) -> str:
    conn = raw_connect(state)
    try:
        found = conn.execute(
            "SELECT state FROM turns WHERE turn_id = ?", (turn_id,)
        ).fetchone()
        assert found is not None
        return str(found[0])
    finally:
        conn.close()


def stop_run(run_task: "asyncio.Task[None]") -> None:
    run_task.cancel()


async def test_reaction_execution_exact_model_request(sc: ConversationStore) -> None:
    sc.ensure("a")
    receipt = await accept(sc)
    turn_id = receipt["turn_id"]
    collect_calls: list[JsonObject] = []
    reaction_calls: list[list[JsonObject]] = []
    outcome = await run_result(
        sc,
        turn_id,
        reaction_stub(reaction_calls),
        collect=collect_stub(collect_calls),
    )
    assert outcome == {"conversation_id": "a", "turn_id": turn_id, "state": "answered"}
    assert collect_calls == []
    expected = [
        {"role": "system", "content": PROMPT + NO_OMISSION},
        {"role": "user", "content": GOLDEN_CARRIER},
    ]
    assert reaction_calls == [expected]
    stored = row(sc, "a", turn_id)
    assert stored.state == "answered"
    assert stored.handoff == "pending"
    assert stored.body["reply"] == {
        "id": sc_reply_id(INSTANCE, "a", turn_id),
        "text": "Отчёт принят",
    }
    basis = cast(JsonObject, stored.body["context_basis"])
    assert basis["sources"] == []
    assert basis["input_sha256"] == receipt["event_sha256"]
    materialization = cast(JsonObject, stored.body["context_materialization"])
    assert materialization["blocks"] == []
    assert materialization["prepared_messages"] == expected
    assert materialization["used_source_turn_ids"] == []


async def test_result_reply_goes_to_event_reply_to(tmp_path: Path) -> None:
    offers: list[JsonObject] = []
    lookups: list[JsonObject] = []

    async def offer_caller(payload: JsonObject, context: object) -> JsonObject:
        offers.append(dict(payload))
        return receipt_for(payload, "accepted")

    async def lookup_caller(payload: JsonObject, context: object) -> JsonObject:
        lookups.append(dict(payload))
        raise AssertionError("lookup не нужен при подтверждённом offer")

    plugin = make_plugin(
        state_dir(tmp_path),
        {
            "agent": never_agent("agent"),
            "reaction_agent": reaction_stub([]),
            "accepted_result": work_stub([]),
            "delivery_offer": offer_caller,
            "delivery_lookup": lookup_caller,
        },
    )
    await plugin.open()
    try:
        await plugin.provides["assistant.conversation.ensure.v1"](
            {"conversation_id": "a"}, CONTEXT
        )
        receipt = await plugin.provides["assistant.result.accept.v1"](
            event_payload(), CONTEXT
        )
        outcome = await plugin.provides["assistant.process.v1"](
            {"conversation_id": "a", "turn_id": receipt["turn_id"]}, CONTEXT
        )
        assert outcome["state"] == "answered"
        assert await plugin._delivery_pass() is True
        assert offers == [
            {
                "message_id": sc_reply_id(INSTANCE, "a", receipt["turn_id"]),
                "target": TARGET,
                "text": "Отчёт принят",
            }
        ]
        assert lookups == []
    finally:
        await plugin.close()


async def test_result_basis_sources_carry_source_kind(sc: ConversationStore) -> None:
    sc.ensure("a")
    first = user_turn(sc, "a", "i1")
    assert claim(sc, "a", first) == "running"
    await materialize_turn(
        sc,
        row(sc, "a", first),
        context_client=ScopedAssistantContextClient(collect_stub([])),  # type: ignore[arg-type]
        context=None,
    )
    sc.finish("a", first, state="answered", output=simple_output("готово"))
    receipt = await accept(sc)
    assert claim(sc, "a", receipt["turn_id"]) == "running"
    basis = cast(JsonObject, row(sc, "a", receipt["turn_id"]).body["context_basis"])
    sources = cast("list[JsonObject]", basis["sources"])
    assert [s["source_kind"] for s in sources] == ["user_input"]
    assert set(sources[0]) == {
        "turn_id",
        "execution_seq",
        "state",
        "source_kind",
        "group_sha256",
    }
    assert sources[0]["group_sha256"] == group_hash(
        "user_input",
        [
            {"role": "user", "content": "текст"},
            {"role": "assistant", "content": "готово", "tool_calls": []},
        ],
    )


async def test_answered_result_group_matches_frozen_vector(
    sc: ConversationStore,
) -> None:
    sc.ensure("a")
    receipt = await accept(sc)
    outcome = await run_result(sc, receipt["turn_id"], reaction_stub([]))
    assert outcome["state"] == "answered"
    assert (
        triggers.group_sha256(row(sc, "a", receipt["turn_id"])) == RESULT_ANSWERED_GROUP
    )


async def test_same_carrier_cancelled_groups_match_frozen_vectors(
    sc: ConversationStore,
) -> None:
    sc.ensure("a")
    user = str(
        sc.admit(sc_payload(conversation_id="a", input_id="i1", text=GOLDEN_CARRIER))[
            "turn_id"
        ]
    )
    assert claim(sc, "a", user) == "running"
    assert cast(str, row(sc, "a", user).request["text"]) == GOLDEN_CARRIER
    sc.finish("a", user, state="cancelled")
    assert triggers.group_sha256(row(sc, "a", user)) == SAME_CARRIER_USER_CANCELLED
    receipt = await accept(sc)
    assert claim(sc, "a", receipt["turn_id"]) == "running"
    sc.finish("a", receipt["turn_id"], state="cancelled")
    assert (
        triggers.group_sha256(row(sc, "a", receipt["turn_id"]))
        == SAME_CARRIER_RESULT_CANCELLED
    )


async def test_history_sources_only_terminal_executed(sc: ConversationStore) -> None:
    sc.ensure("a")
    first = user_turn(sc, "a", "i1")
    assert claim(sc, "a", first) == "running"
    await materialize_turn(
        sc,
        row(sc, "a", first),
        context_client=ScopedAssistantContextClient(collect_stub([])),  # type: ignore[arg-type]
        context=None,
    )
    sc.finish("a", first, state="answered", output=simple_output("готово"))
    result = await accept(sc)
    assert await run_result(sc, result["turn_id"], reaction_stub([])) == {
        "conversation_id": "a",
        "turn_id": result["turn_id"],
        "state": "answered",
    }
    dropped = await accept(sc, event_payload(ref=result_ref("result_2")))
    assert sc.cancel("a", dropped["turn_id"])["state"] == "cancelled"
    third = user_turn(sc, "a", "i2")
    assert claim(sc, "a", third) == "running"
    basis = cast(JsonObject, row(sc, "a", third).body["context_basis"])
    sources = cast("list[JsonObject]", basis["sources"])
    assert [(s["source_kind"], s["execution_seq"]) for s in sources] == [
        ("user_input", 1),
        ("work_result", 2),
    ]
    assert all(s["turn_id"] != dropped["turn_id"] for s in sources)
    view = get_result(sc, {"conversation_id": "a", "event_id": dropped["event_id"]})
    assert view["source"] == {"goal": RESULT_GOAL, "text": RESULT_TEXT}
    assert view["entry"]["state"] == "cancelled"
    assert view["entry"]["execution_seq"] is None


async def test_result_prepared_drops_whole_oldest_group(sc: ConversationStore) -> None:
    sc.ensure("a")
    first = user_turn(sc, "a", "i1")
    assert claim(sc, "a", first) == "running"
    await materialize_turn(
        sc,
        row(sc, "a", first),
        context_client=ScopedAssistantContextClient(collect_stub([])),  # type: ignore[arg-type]
        context=None,
    )
    sc.finish("a", first, state="answered", output=simple_output("готово"))
    receipt = await accept(sc)
    turn_id = receipt["turn_id"]
    carrier = triggers.trigger_text(row(sc, "a", turn_id))
    with_group = [
        {"role": "system", "content": PROMPT + NO_OMISSION},
        {"role": "user", "content": "текст"},
        {"role": "assistant", "content": "готово", "tool_calls": []},
        {"role": "user", "content": carrier},
    ]
    after_drop = [
        {
            "role": "system",
            "content": PROMPT + "\n\nКонтекст разговора: опущены исполнения 1..1.",
        },
        {"role": "user", "content": carrier},
    ]
    budget = prepared_len(with_group) - 1
    assert budget >= prepared_len(after_drop)
    reaction_calls: list[list[JsonObject]] = []
    outcome = await run_result(
        sc, turn_id, reaction_stub(reaction_calls), max_prepared_chars=budget
    )
    assert outcome["state"] == "answered"
    assert reaction_calls == [after_drop]
    materialization = cast(
        JsonObject, row(sc, "a", turn_id).body["context_materialization"]
    )
    assert materialization["used_source_turn_ids"] == []


async def test_result_context_budget_failure_zero_model_calls(
    sc: ConversationStore,
) -> None:
    sc.ensure("a")
    text = "я" * 5000
    receipt = await accept(
        sc, event_payload(ref=result_ref("result_big", text=text)), text=text
    )
    collect_calls: list[JsonObject] = []
    reaction_calls: list[list[JsonObject]] = []
    outcome = await run_result(
        sc,
        receipt["turn_id"],
        reaction_stub(reaction_calls),
        collect=collect_stub(collect_calls),
        max_prepared_chars=5000,
    )
    assert outcome["state"] == "failed"
    stored = row(sc, "a", receipt["turn_id"])
    assert stored.state == "failed"
    assert stored.body["error"]["code"] == "assistant_context_limit"
    assert reaction_calls == []
    assert collect_calls == []
    view = get_result(sc, {"conversation_id": "a", "event_id": receipt["event_id"]})
    assert view["source"]["text"] == text


async def test_queued_cancel_result_turn_not_a_source(sc: ConversationStore) -> None:
    sc.ensure("a")
    receipt = await accept(sc)
    assert sc.cancel("a", receipt["turn_id"]) == {
        "conversation_id": "a",
        "turn_id": receipt["turn_id"],
        "state": "cancelled",
        "cancel_requested": True,
    }
    stored = row(sc, "a", receipt["turn_id"])
    assert stored.state == "cancelled"
    assert stored.execution_seq is None
    group = triggers.turn_group(stored)
    assert group[0] == {"role": "user", "content": GOLDEN_CARRIER}
    assert group[1]["content"] == triggers.TURN_STATUS_TEXT["cancelled"]
    assert triggers.group_sha256(stored) == SAME_CARRIER_RESULT_CANCELLED
    third = user_turn(sc, "a", "i1")
    assert claim(sc, "a", third) == "running"
    basis = cast(JsonObject, row(sc, "a", third).body["context_basis"])
    assert basis["sources"] == []
    view = get_result(sc, {"conversation_id": "a", "event_id": receipt["event_id"]})
    assert view["source"]["text"] == RESULT_TEXT


async def test_running_cancel_discards_late_reaction_answer(
    sc: ConversationStore,
) -> None:
    sc.ensure("a")
    receipt = await accept(sc)
    turn_id = receipt["turn_id"]
    gate = Gate()
    reaction_calls: list[list[JsonObject]] = []
    task = asyncio.ensure_future(
        run_result(sc, turn_id, reaction_stub(reaction_calls, gate=gate))
    )
    await asyncio.wait_for(gate.entered.wait(), 2)
    assert sc.cancel("a", turn_id) == {
        "conversation_id": "a",
        "turn_id": turn_id,
        "state": "running",
        "cancel_requested": True,
    }
    gate.release()
    assert await task == {
        "conversation_id": "a",
        "turn_id": turn_id,
        "state": "cancelled",
    }
    assert len(reaction_calls) == 1
    stored = row(sc, "a", turn_id)
    assert stored.state == "cancelled"
    assert stored.execution_seq == 1
    assert stored.body["reply"] is None
    assert triggers.group_sha256(stored) == SAME_CARRIER_RESULT_CANCELLED
    again = await accept(sc)
    assert again["turn_id"] == turn_id


async def test_recovery_reopens_queued_result_turn(tmp_path: Path) -> None:
    state = tmp_path / "state"
    setup = ConversationStore(state, INSTANCE)
    setup.ensure("a")
    receipt = await accept(setup)
    setup.close()
    fresh = ConversationStore(state, INSTANCE)
    try:
        assert fresh.next_candidate("a") == receipt["turn_id"]
        outcome = await run_result(fresh, receipt["turn_id"], reaction_stub([]))
        assert outcome["state"] == "answered"
    finally:
        fresh.close()


async def test_recovery_marks_running_result_turn_interrupted(tmp_path: Path) -> None:
    state = tmp_path / "state"
    setup = ConversationStore(state, INSTANCE)
    setup.ensure("a")
    receipt = await accept(setup)
    assert setup.claim("a", receipt["turn_id"], None, 2) == "running"
    setup.close()
    fresh = ConversationStore(state, INSTANCE)
    try:
        stored = row(fresh, "a", receipt["turn_id"])
        assert stored.state == "interrupted"
        assert stored.execution_seq == 1
        group = triggers.turn_group(stored)
        assert group[0] == {"role": "user", "content": GOLDEN_CARRIER}
        assert group[1]["content"] == triggers.TURN_STATUS_TEXT["interrupted"]
    finally:
        fresh.close()


async def test_late_cancel_after_answered_result(sc: ConversationStore) -> None:
    sc.ensure("a")
    receipt = await accept(sc)
    turn_id = receipt["turn_id"]
    outcome = await run_result(sc, turn_id, reaction_stub([]))
    assert outcome["state"] == "answered"
    outcome = sc.cancel("a", turn_id)
    assert outcome == {
        "conversation_id": "a",
        "turn_id": turn_id,
        "state": "answered",
        "cancel_requested": False,
    }
    stored = row(sc, "a", turn_id)
    assert stored.state == "answered"
    assert stored.handoff == "pending"
    assert stored.body["reply"] is not None


async def test_interrupt_running_result_turn_admission_atomic(
    sc: ConversationStore,
) -> None:
    sc.ensure("a")
    receipt = await accept(sc)
    turn_id = receipt["turn_id"]
    gate = Gate()
    reaction_calls: list[list[JsonObject]] = []
    task = asyncio.ensure_future(
        run_result(sc, turn_id, reaction_stub(reaction_calls, gate=gate))
    )
    await asyncio.wait_for(gate.entered.wait(), 2)
    admitted = sc.admit(
        sc_payload(
            conversation_id="a",
            input_id="i1",
            mode="interrupt",
            target_turn_id=turn_id,
        )
    )
    assert admitted["result"] == "interrupt_requested"
    assert admitted["target_turn_id"] == turn_id
    assert row(sc, "a", turn_id).body["cancel_requested"] is True
    assert row(sc, "a", admitted["turn_id"]).state == "queued"
    assert sc.next_candidate("a") is None
    gate.release()
    assert await task == {
        "conversation_id": "a",
        "turn_id": turn_id,
        "state": "cancelled",
    }
    assert sc.next_candidate("a") == admitted["turn_id"]
    outcome = await run_user(sc, admitted["turn_id"])
    assert outcome["state"] == "answered"


async def test_late_event_does_not_change_frozen_claim(sc: ConversationStore) -> None:
    sc.ensure("a")
    first = user_turn(sc, "a", "i1")
    assert claim(sc, "a", first) == "running"
    await materialize_turn(
        sc,
        row(sc, "a", first),
        context_client=ScopedAssistantContextClient(collect_stub([])),  # type: ignore[arg-type]
        context=None,
    )
    sc.finish("a", first, state="answered", output=simple_output("готово"))
    second = user_turn(sc, "a", "i2")
    assert claim(sc, "a", second) == "running"
    user_basis = cast(JsonObject, row(sc, "a", second).body["context_basis"])[
        "basis_sha256"
    ]
    sc.finish("a", second, state="cancelled")
    later = await accept(sc, event_payload(ref=result_ref("result_2")))
    assert (
        cast(JsonObject, row(sc, "a", second).body["context_basis"])["basis_sha256"]
        == user_basis
    )
    assert claim(sc, "a", later["turn_id"]) == "running"
    result_basis = cast(
        JsonObject, row(sc, "a", later["turn_id"]).body["context_basis"]
    )["basis_sha256"]
    third = await accept(sc, event_payload(ref=result_ref("result_3")))
    assert (
        cast(JsonObject, row(sc, "a", later["turn_id"]).body["context_basis"])[
            "basis_sha256"
        ]
        == result_basis
    )
    assert row(sc, "a", third["turn_id"]).state == "queued"


async def test_accepted_vs_execution_order_with_result(sc: ConversationStore) -> None:
    sc.ensure("a")
    first = user_turn(sc, "a", "i1")
    receipt = await accept(sc)
    second = user_turn(sc, "a", "i2")
    rows = sc.list_turns("a", None, 10)
    assert [(r.source_kind, r.accepted_seq) for r in rows] == [
        ("user_input", 1),
        ("work_result", 2),
        ("user_input", 3),
    ]
    assert sc.next_candidate("a") == first
    assert (await run_user(sc, first))["state"] == "answered"
    assert sc.next_candidate("a") == receipt["turn_id"]
    reaction_calls: list[list[JsonObject]] = []
    outcome = await run_result(sc, receipt["turn_id"], reaction_stub(reaction_calls))
    assert outcome["state"] == "answered"
    assert len(reaction_calls) == 1
    assert sc.next_candidate("a") == second
    assert (await run_user(sc, second))["state"] == "answered"
    assert [r.execution_seq for r in sc.list_turns("a", None, 10)] == [1, 2, 3]
    kinds = [(r.source_kind, r.execution_seq) for r in sc.list_turns("a", None, 10)]
    assert kinds == [("user_input", 1), ("work_result", 2), ("user_input", 3)]


async def test_nested_interrupt_fifo_with_queued_result(
    sc: ConversationStore,
) -> None:
    sc.ensure("a")
    running = user_turn(sc, "a", "i1")
    assert claim(sc, "a", running) == "running"
    first = interrupt_turn(sc, "a", "i2", running)
    receipt = await accept(sc)
    sc.finish("a", running, state="cancelled")
    assert sc.next_candidate("a") == first
    assert claim(sc, "a", first) == "running"
    nested = interrupt_turn(sc, "a", "i3", first)
    sc.finish("a", first, state="cancelled")
    assert sc.next_candidate("a") == nested
    assert claim(sc, "a", nested) == "running"
    sc.finish("a", nested, state="cancelled")
    assert sc.next_candidate("a") == receipt["turn_id"]
    outcome = await run_result(sc, receipt["turn_id"], reaction_stub([]))
    assert outcome["state"] == "answered"


def conv_of(messages: list[JsonObject]) -> str:
    content = cast(str, messages[-1]["content"])
    for conversation in ("a", "b", "c"):
        if f'"result_id":"result_{conversation}"' in content:
            return conversation
    raise AssertionError("неизвестный carrier")


def plugin_work_stub():
    async def caller(payload: JsonObject, context: object) -> JsonObject:
        ref = cast(JsonObject, payload["accepted_result_ref"])
        conversation = str(ref["result_id"]).removeprefix("result_")
        return {
            "accepted_result_ref": payload["accepted_result_ref"],
            "text": RESULT_TEXT,
            "goal": RESULT_GOAL,
            "assistant_return": {
                "conversation_ref": {
                    "provider_instance_id": "assistant",
                    "conversation_id": conversation,
                },
                "reply_to": dict(TARGET),
            },
        }

    return caller


def offer_acceptor():
    async def caller(payload: JsonObject, context: object) -> JsonObject:
        return receipt_for(payload, "accepted")

    return caller


def recording_process(holder: list, calls: list[dict[str, str]]):
    async def caller(payload: JsonObject, context: object) -> JsonObject:
        calls.append(
            {
                "conversation_id": str(payload["conversation_id"]),
                "turn_id": str(payload["turn_id"]),
            }
        )
        return await holder[0].provides["assistant.process.v1"](payload, context)

    return caller


async def accept_via_plugin(plugin: object, conversation: str) -> str:
    await plugin.provides["assistant.conversation.ensure.v1"](  # type: ignore[attr-defined]
        {"conversation_id": conversation}, CONTEXT
    )
    receipt = await plugin.provides["assistant.result.accept.v1"](  # type: ignore[attr-defined]
        event_payload(
            conversation_id=conversation, ref=result_ref(f"result_{conversation}")
        ),
        CONTEXT,
    )
    return str(receipt["turn_id"])


async def test_two_conversations_execute_result_turns_parallel(
    tmp_path: Path,
) -> None:
    both_entered = asyncio.Event()
    entered: list[str] = []

    async def reaction_caller(payload: JsonObject, context: object) -> JsonObject:
        entered.append(conv_of(cast("list[JsonObject]", payload["messages"])))
        if len(entered) == 2:
            both_entered.set()
        await asyncio.wait_for(both_entered.wait(), 2)
        return simple_output("Отчёт принят")

    holder: list = []
    calls: list[dict[str, str]] = []
    plugin = make_plugin(
        state_dir(tmp_path),
        {
            "process": recording_process(holder, calls),
            "reaction_agent": reaction_caller,
            "accepted_result": plugin_work_stub(),
            "delivery_offer": offer_acceptor(),
        },
    )
    await plugin.open()
    holder.append(plugin)
    try:
        first = await accept_via_plugin(plugin, "a")
        second = await accept_via_plugin(plugin, "b")
        run_task = asyncio.create_task(plugin.run())
        try:
            assert await wait_state(state_dir(tmp_path), first) == "answered"
            assert await wait_state(state_dir(tmp_path), second) == "answered"
            assert sorted(entered) == ["a", "b"]
            assert sorted(item["turn_id"] for item in calls) == sorted([first, second])
        finally:
            stop_run(run_task)
            with pytest.raises(asyncio.CancelledError):
                await run_task
    finally:
        await plugin.close()


async def test_capacity_executes_third_result_turn_after_slot_frees(
    tmp_path: Path,
) -> None:
    gates = {"a": Gate(), "b": Gate()}
    sequence: list[str] = []

    async def reaction_caller(payload: JsonObject, context: object) -> JsonObject:
        conversation = conv_of(cast("list[JsonObject]", payload["messages"]))
        sequence.append(f"enter:{conversation}")
        gate = gates.get(conversation)
        if gate is not None:
            gate.entered.set()
            await gate.wait_release()
        sequence.append(f"exit:{conversation}")
        return simple_output("Отчёт принят")

    holder: list = []
    calls: list[dict[str, str]] = []
    plugin = make_plugin(
        state_dir(tmp_path),
        {
            "process": recording_process(holder, calls),
            "reaction_agent": reaction_caller,
            "accepted_result": plugin_work_stub(),
            "delivery_offer": offer_acceptor(),
        },
        overrides={"max_active_conversations": 2},
    )
    await plugin.open()
    holder.append(plugin)
    try:
        turns: dict[str, str] = {}
        for conversation in ("a", "b", "c"):
            turns[conversation] = await accept_via_plugin(plugin, conversation)
        run_task = asyncio.create_task(plugin.run())
        try:
            await asyncio.wait_for(gates["a"].entered.wait(), 2)
            await asyncio.wait_for(gates["b"].entered.wait(), 2)
            assert await raw_state(state_dir(tmp_path), turns["c"]) == "queued"
            gates["a"].release()
            assert await wait_state(state_dir(tmp_path), turns["a"]) == "answered"
            assert await wait_state(state_dir(tmp_path), turns["c"]) == "answered"
            gates["b"].release()
            assert await wait_state(state_dir(tmp_path), turns["b"]) == "answered"
            assert sequence[0] == "enter:a" and sequence[1] == "enter:b"
            assert sequence.index("enter:c") > sequence.index("exit:a")
        finally:
            stop_run(run_task)
            with pytest.raises(asyncio.CancelledError):
                await run_task
    finally:
        await plugin.close()


async def test_plugin_cancel_running_result_turn(tmp_path: Path) -> None:
    gate = Gate()

    async def reaction_caller(payload: JsonObject, context: object) -> JsonObject:
        gate.entered.set()
        await gate.wait_release()
        return simple_output("Отчёт принят")

    holder: list = []
    calls: list[dict[str, str]] = []
    plugin = make_plugin(
        state_dir(tmp_path),
        {
            "process": recording_process(holder, calls),
            "reaction_agent": reaction_caller,
            "accepted_result": work_stub([]),
        },
    )
    await plugin.open()
    holder.append(plugin)
    try:
        turn_id = await accept_via_plugin(plugin, "a")
        run_task = asyncio.create_task(plugin.run())
        try:
            await asyncio.wait_for(gate.entered.wait(), 2)
            await plugin.provides["assistant.cancel.v1"](
                {"conversation_id": "a", "turn_id": turn_id}, CONTEXT
            )
            assert await wait_state(state_dir(tmp_path), turn_id) == "cancelled"
            store = cast(ConversationStore, plugin._store)
            stored = row(store, "a", turn_id)
            assert stored.body["reply"] is None
            gate.release()
        finally:
            stop_run(run_task)
            with pytest.raises(asyncio.CancelledError):
                await run_task
    finally:
        await plugin.close()
