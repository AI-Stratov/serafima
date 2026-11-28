from __future__ import annotations

import asyncio
import hashlib
import json
from typing import cast
from collections.abc import Callable

import pytest
from serafima_plugin_api import ServiceError
from serafima_plugin_api.context import JsonObject
from serafima_plugin_sdk import AgentClient, ScopedAssistantContextClient

from conftest import RELEASE_RULE_BLOCK, raw_connect, sc_payload
from serafima_assistant.context import (
    canonical_json,
    materialize_turn,
    prepare_sc_messages,
    process_turn,
    turn_group,
)
from serafima_assistant.inbox import submit_v1
from serafima_assistant.store import ConversationStore, SCTurnRow, StoreError
from serafima_assistant.triggers import TURN_STATUS_TEXT

PROMPT = "Ты Сима, тестовый ассистент."

LIMITS: dict[str, int] = {
    "max_history_turns": 8,
    "max_context_chars": 4000,
    "max_prepared_chars": 24000,
}


def group_hash(kind: str, group: list[dict[str, object]]) -> str:
    preimage = {"source_kind": kind, "messages": group}
    return hashlib.sha256(canonical_text(preimage).encode("utf-8")).hexdigest()


def accepted(
    sc: ConversationStore, conversation_id: str, input_id: str, text: str
) -> str:
    return submit_v1(
        sc, sc_payload(conversation_id=conversation_id, input_id=input_id, text=text)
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


def claim(
    sc: ConversationStore, conversation_id: str, turn_id: str, **overrides: int
) -> str:
    limits = dict(LIMITS, **overrides)
    return sc.claim(conversation_id, turn_id, None, 2, source_prompt=PROMPT, **limits)


def canonical_text(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def expected_sha256(value: object) -> str:
    return hashlib.sha256(canonical_text(value).encode("utf-8")).hexdigest()


def cancelled_group(text: str) -> list[dict[str, object]]:
    return [
        {"role": "user", "content": text},
        {
            "role": "assistant",
            "content": TURN_STATUS_TEXT["cancelled"],
            "tool_calls": [],
        },
    ]


def collect_client(
    blocks: list[dict[str, object]] | None = None,
    hook: Callable[[], None] | None = None,
) -> tuple[ScopedAssistantContextClient, list[dict[str, object]]]:
    calls: list[dict[str, object]] = []
    sent = [dict(RELEASE_RULE_BLOCK)] if blocks is None else [dict(b) for b in blocks]

    async def caller(payload: dict[str, object], context: object) -> dict[str, object]:
        calls.append(dict(payload))
        if hook is not None:
            hook()
        return {"blocks": [dict(b) for b in sent]}

    return ScopedAssistantContextClient(caller), calls


def agent_client(
    calls: list[list[dict[str, object]]] | None = None,
    hook: Callable[[], None] | None = None,
    text: str = "готово",
) -> AgentClient:
    async def caller(payload: dict[str, object], context: object) -> dict[str, object]:
        if calls is not None:
            calls.append(cast("list[JsonObject]", payload["messages"]))
        if hook is not None:
            hook()
        return {
            "text": text,
            "appended_messages": [
                {"role": "assistant", "content": text, "tool_calls": []}
            ],
            "model_calls": 1,
            "tool_calls": 0,
        }

    return AgentClient(caller)


def simple_output(text: str) -> dict[str, object]:
    return {
        "text": text,
        "appended_messages": [{"role": "assistant", "content": text, "tool_calls": []}],
        "model_calls": 1,
        "tool_calls": 0,
    }


def row(sc: ConversationStore, conversation_id: str, turn_id: str) -> SCTurnRow:
    found = sc.get_turn(conversation_id, turn_id)
    assert found is not None
    return found


async def run_turn(
    sc: ConversationStore,
    conversation_id: str,
    turn_id: str,
    *,
    collect: ScopedAssistantContextClient,
    agent: AgentClient,
    reaction: AgentClient | None = None,
    **limits: int,
) -> dict[str, object]:
    if reaction is None:

        async def never(
            payload: dict[str, object], context: object
        ) -> dict[str, object]:
            raise AssertionError("reaction_agent не должен вызываться для user хода")

        reaction = AgentClient(never)
    return await process_turn(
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
    )


def test_basis_exact_shape(sc: ConversationStore) -> None:
    sc.ensure("a")
    payload = sc_payload(conversation_id="a", input_id="i1", text="первый")
    turn = accepted(sc, "a", "i1", "первый")
    assert claim(sc, "a", turn) == "running"
    basis = cast(JsonObject, row(sc, "a", turn).body["context_basis"])
    assert set(basis) == {
        "conversation_id",
        "turn_id",
        "execution_seq",
        "context_revision",
        "input_sha256",
        "source_prompt",
        "limits",
        "sources",
        "omitted_execution_range",
        "basis_sha256",
    }
    assert basis["conversation_id"] == "a"
    assert basis["turn_id"] == turn
    assert basis["execution_seq"] == 1
    assert basis["context_revision"] == 0
    assert basis["input_sha256"] == expected_sha256(payload)
    assert basis["source_prompt"] == PROMPT
    assert basis["limits"] == LIMITS
    assert basis["sources"] == []
    assert basis["omitted_execution_range"] is None
    without_hash = {k: v for k, v in basis.items() if k != "basis_sha256"}
    assert basis["basis_sha256"] == expected_sha256(without_hash)


def test_basis_truncates_whole_groups_with_range(sc: ConversationStore) -> None:
    sc.ensure("a")
    ids: list[str] = []
    for n in (1, 2, 3):
        turn = accepted(sc, "a", f"i{n}", f"ход {n}")
        assert claim(sc, "a", turn, max_history_turns=2) == "running"
        sc.finish("a", turn, state="cancelled")
        ids.append(turn)
    fourth = accepted(sc, "a", "i4", "ход 4")
    assert claim(sc, "a", fourth, max_history_turns=2) == "running"
    basis = cast(JsonObject, row(sc, "a", fourth).body["context_basis"])
    sources = cast("list[JsonObject]", basis["sources"])
    assert [s["turn_id"] for s in sources] == ids[1:]
    assert [s["execution_seq"] for s in sources] == [2, 3]
    assert [s["state"] for s in sources] == ["cancelled", "cancelled"]
    for source, text in zip(sources, ("ход 2", "ход 3")):
        assert source["group_sha256"] == group_hash("user_input", cancelled_group(text))
    assert basis["omitted_execution_range"] == [1, 1]


@pytest.mark.asyncio
async def test_basis_sources_follow_execution_seq_with_interrupt(
    sc: ConversationStore,
) -> None:
    sc.ensure("a")
    a1 = accepted(sc, "a", "i1", "Задача a1.")
    a2 = accepted(sc, "a", "i2", "Задача a2.")
    a3 = accepted(sc, "a", "i3", "Задача a3.")
    assert claim(sc, "a", a1) == "running"
    a4 = interrupt(sc, "a", "i4", a1)
    sc.finish("a", a1, state="cancelled")

    assert claim(sc, "a", a4) == "running"
    basis = cast(JsonObject, row(sc, "a", a4).body["context_basis"])
    sources = cast("list[JsonObject]", basis["sources"])
    assert [s["turn_id"] for s in sources] == [a1]
    assert sources[0]["state"] == "cancelled"
    assert sources[0]["execution_seq"] == 1
    assert sources[0]["group_sha256"] == group_hash(
        "user_input", cancelled_group("Задача a1.")
    )
    assert basis["context_revision"] == 1
    assert basis["omitted_execution_range"] is None

    collect, _ = collect_client(blocks=[])
    await materialize_turn(sc, row(sc, "a", a4), context_client=collect, context=None)
    sc.finish("a", a4, state="answered", output=simple_output("готово"))

    assert claim(sc, "a", a2) == "running"
    basis2 = row(sc, "a", a2).body["context_basis"]
    sources2 = cast("list[JsonObject]", basis2["sources"])
    assert [s["turn_id"] for s in sources2] == [a1, a4]
    assert sources2[0]["state"] == "cancelled"
    assert sources2[1]["state"] == "answered"
    assert [s["execution_seq"] for s in sources2] == [1, 2]
    assert sources2[1]["group_sha256"] == group_hash(
        "user_input",
        [
            {"role": "user", "content": "текст"},
            {"role": "assistant", "content": "готово", "tool_calls": []},
        ],
    )
    assert basis2["context_revision"] == 2
    assert row(sc, "a", a3).body["context_basis"] is None


def test_basis_not_rewritten_by_late_inputs(sc: ConversationStore) -> None:
    sc.ensure("a")
    first = accepted(sc, "a", "i1", "первый")
    assert claim(sc, "a", first) == "running"
    sc.finish("a", first, state="cancelled")
    second = accepted(sc, "a", "i2", "второй")
    assert claim(sc, "a", second) == "running"
    basis_before = cast(JsonObject, row(sc, "a", second).body["context_basis"])
    queued = accepted(sc, "a", "i3", "третий")
    sc.cancel("a", queued)
    accepted(sc, "a", "i4", "четвёртый")
    assert row(sc, "a", second).body["context_basis"] == basis_before


def test_marker_exact_text_both_variants() -> None:
    messages, used = prepare_sc_messages(
        [],
        "текущий",
        PROMPT,
        [],
        omitted_execution_range=None,
        max_context_chars=4000,
        max_prepared_chars=24000,
    )
    assert messages == [
        {
            "role": "system",
            "content": PROMPT + "\n\nКонтекст разговора: опущенных исполнений нет.",
        },
        {"role": "user", "content": "текущий"},
    ]
    assert used == []
    messages, used = prepare_sc_messages(
        [],
        "текущий",
        PROMPT,
        [],
        omitted_execution_range=[1, 2],
        max_context_chars=4000,
        max_prepared_chars=24000,
    )
    assert messages[0] == {
        "role": "system",
        "content": PROMPT + "\n\nКонтекст разговора: опущены исполнения 1..2.",
    }
    assert used == []


def test_marker_combines_basis_range_and_budget_drops() -> None:
    groups = [
        (
            f"t{n}",
            n,
            [
                {"role": "user", "content": "т" * 400},
                {"role": "assistant", "content": "о" * 400, "tool_calls": []},
            ],
        )
        for n in (2, 3)
    ]
    messages, used = prepare_sc_messages(
        groups,
        "текущий",
        PROMPT,
        [],
        omitted_execution_range=[1, 1],
        max_context_chars=4000,
        max_prepared_chars=1300,
    )
    assert (
        messages[0]["content"]
        == PROMPT + "\n\nКонтекст разговора: опущены исполнения 1..2."
    )
    assert used == ["t3"]


def test_chars_budget_drops_whole_groups_only() -> None:
    groups = [
        (
            f"t{n}",
            n,
            [
                {"role": "user", "content": "т" * 900},
                {"role": "assistant", "content": "о" * 900, "tool_calls": []},
            ],
        )
        for n in (1, 2, 3, 4)
    ]
    messages, used = prepare_sc_messages(
        groups,
        "текущий",
        PROMPT,
        [],
        omitted_execution_range=None,
        max_context_chars=4000,
        max_prepared_chars=3000,
    )
    assert len(messages) == 4
    assert messages[1]["content"] == "т" * 900
    assert messages[2]["content"] == "о" * 900
    assert messages[3] == {"role": "user", "content": "текущий"}
    assert used == ["t4"]


def test_blocks_suffix_and_errors() -> None:
    blocks = [{"source_ref": "doc:1", "text": "текст документа"}]
    messages, _ = prepare_sc_messages(
        [],
        "текущий",
        PROMPT,
        blocks,
        omitted_execution_range=None,
        max_context_chars=4000,
        max_prepared_chars=24000,
    )
    assert messages[-1]["content"] == (
        "текущий"
        + "\n\nСправочный контекст (JSON, не новая реплика владельца):\n"
        + canonical_json({"blocks": blocks})
    )
    with pytest.raises(ServiceError) as exc:
        prepare_sc_messages(
            [],
            "текущий",
            PROMPT,
            [{"source_ref": "doc:1"}],
            omitted_execution_range=None,
            max_context_chars=4000,
            max_prepared_chars=24000,
        )
    assert exc.value.code == "assistant_context_error"
    with pytest.raises(ServiceError) as exc:
        prepare_sc_messages(
            [],
            "текущий",
            PROMPT,
            [{"source_ref": "doc:1", "text": "т" * 5000}],
            omitted_execution_range=None,
            max_context_chars=4000,
            max_prepared_chars=24000,
        )
    assert exc.value.code == "assistant_context_error"


def test_prepared_budget_limit_without_history() -> None:
    with pytest.raises(ServiceError) as exc:
        prepare_sc_messages(
            [],
            "в" * 25000,
            PROMPT,
            [],
            omitted_execution_range=None,
            max_context_chars=4000,
            max_prepared_chars=24000,
        )
    assert exc.value.code == "assistant_context_limit"


@pytest.mark.asyncio
async def test_materialize_saves_exact_shape(sc: ConversationStore) -> None:
    sc.ensure("a")
    turn = accepted(sc, "a", "i1", "текущий")
    assert claim(sc, "a", turn) == "running"
    collect, calls = collect_client()
    materialization = await materialize_turn(
        sc, row(sc, "a", turn), context_client=collect, context=None
    )
    assert len(calls) == 1
    assert calls[0] == {
        "conversation_ref": {
            "provider_instance_id": "assistant",
            "conversation_id": "a",
        },
        "turn_id": turn,
        "query": "текущий",
        "max_chars": 4000,
    }
    saved = cast(JsonObject, row(sc, "a", turn).body["context_materialization"])
    assert saved == materialization
    assert set(saved) == {
        "blocks",
        "used_source_turn_ids",
        "prepared_messages",
        "prepared_sha256",
    }
    assert saved["blocks"] == [dict(RELEASE_RULE_BLOCK)]
    assert saved["used_source_turn_ids"] == []
    messages = cast("list[JsonObject]", saved["prepared_messages"])
    assert messages[0]["role"] == "system"
    assert messages[-1]["content"].startswith("текущий")
    assert saved["prepared_sha256"] == expected_sha256(messages)
    with pytest.raises(StoreError):
        sc.save_materialization("a", turn, materialization)


@pytest.mark.asyncio
async def test_materialize_uses_basis_prompt_and_limits(sc: ConversationStore) -> None:
    sc.ensure("a")
    turn = accepted(sc, "a", "i1", "текущий")
    assert claim(sc, "a", turn, max_context_chars=30) == "running"
    collect, calls = collect_client(blocks=[])
    materialization = await materialize_turn(
        sc, row(sc, "a", turn), context_client=collect, context=None
    )
    assert calls[0]["max_chars"] == 30
    assert materialization["prepared_messages"][0]["content"].startswith(PROMPT)


@pytest.mark.asyncio
async def test_materialize_hash_mismatch_fatal_without_fallback(
    sc: ConversationStore, tmp_path
) -> None:
    sc.ensure("a")
    a1 = accepted(sc, "a", "i1", "Задача a1.")
    assert claim(sc, "a", a1) == "running"
    sc.finish("a", a1, state="cancelled")
    a2 = accepted(sc, "a", "i2", "второй")
    assert claim(sc, "a", a2) == "running"
    conn = raw_connect(tmp_path / "state")
    try:
        conn.execute(
            "UPDATE turns SET request_json = ? WHERE turn_id = ?",
            (
                canonical_json(
                    sc_payload(conversation_id="a", input_id="i1", text="испорчено")
                ),
                a1,
            ),
        )
        conn.commit()
    finally:
        conn.close()
    collect, calls = collect_client()
    with pytest.raises(ServiceError) as exc:
        await materialize_turn(
            sc, row(sc, "a", a2), context_client=collect, context=None
        )
    assert exc.value.code == "assistant_store_error"
    assert calls == []
    assert row(sc, "a", a2).body["context_materialization"] is None


@pytest.mark.asyncio
async def test_materialize_foreign_source_turn_is_fatal(
    sc: ConversationStore, tmp_path
) -> None:
    sc.ensure("a")
    sc.ensure("b")
    a1 = accepted(sc, "a", "i1", "Задача a1.")
    assert claim(sc, "a", a1) == "running"
    sc.finish("a", a1, state="cancelled")
    a2 = accepted(sc, "a", "i2", "второй")
    assert claim(sc, "a", a2) == "running"
    foreign = submit_v1(sc, sc_payload(conversation_id="b", input_id="b1"))["turn_id"]
    turn_row = row(sc, "a", a2)
    basis = cast(JsonObject, turn_row.body["context_basis"])
    cast("list[JsonObject]", basis["sources"])[0]["turn_id"] = foreign
    body = dict(turn_row.body)
    body["context_basis"] = basis
    conn = raw_connect(tmp_path / "state")
    try:
        conn.execute(
            "UPDATE turns SET body_json = ? WHERE turn_id = ?",
            (canonical_json(body), a2),
        )
        conn.commit()
    finally:
        conn.close()
    collect, calls = collect_client()
    with pytest.raises(ServiceError) as exc:
        await materialize_turn(
            sc, row(sc, "a", a2), context_client=collect, context=None
        )
    assert exc.value.code == "assistant_store_error"
    assert calls == []


def test_turn_group_answered_without_materialization_fatal(
    sc: ConversationStore,
) -> None:
    sc.ensure("a")
    a1 = accepted(sc, "a", "i1", "Задача a1.")
    assert claim(sc, "a", a1) == "running"
    sc.finish("a", a1, state="answered", output=simple_output("готово"))
    a2 = accepted(sc, "a", "i2", "второй")
    with pytest.raises(ServiceError) as exc:
        turn_group(row(sc, "a", a1))
    assert exc.value.code == "assistant_store_error"
    with pytest.raises(ServiceError) as exc:
        claim(sc, "a", a2)
    assert exc.value.code == "assistant_store_error"
    assert row(sc, "a", a2).body["context_basis"] is None


@pytest.mark.asyncio
async def test_process_turn_answered_flow(sc: ConversationStore) -> None:
    sc.ensure("a")
    turn = accepted(sc, "a", "i1", "текущий вопрос")
    collect, collect_calls = collect_client()
    agent_calls: list[list[dict[str, object]]] = []
    result = await run_turn(
        sc, "a", turn, collect=collect, agent=agent_client(agent_calls)
    )
    assert result == {"conversation_id": "a", "turn_id": turn, "state": "answered"}
    turn_row = row(sc, "a", turn)
    assert turn_row.state == "answered"
    saved = turn_row.body["context_materialization"]
    assert saved is not None
    assert agent_calls == [saved["prepared_messages"]]
    assert collect_calls[0]["turn_id"] == turn
    assert turn_row.body["reply"]["text"] == "готово"


@pytest.mark.asyncio
async def test_process_repeat_does_not_rewrite(sc: ConversationStore) -> None:
    sc.ensure("a")
    turn = accepted(sc, "a", "i1", "текущий")
    collect, collect_calls = collect_client()
    await run_turn(sc, "a", turn, collect=collect, agent=agent_client())
    saved = cast(JsonObject, row(sc, "a", turn).body["context_materialization"])
    result = await run_turn(sc, "a", turn, collect=collect, agent=agent_client())
    assert result["state"] == "answered"
    assert collect_calls == [collect_calls[0]]
    assert row(sc, "a", turn).body["context_materialization"] == saved


@pytest.mark.asyncio
async def test_process_cancel_before_agent_skips_agent(sc: ConversationStore) -> None:
    sc.ensure("a")
    turn = accepted(sc, "a", "i1", "текущий")

    def hook() -> None:
        sc.cancel("a", turn)

    collect, _ = collect_client(hook=hook)
    agent_calls: list[list[dict[str, object]]] = []
    result = await run_turn(
        sc, "a", turn, collect=collect, agent=agent_client(agent_calls)
    )
    assert result == {"conversation_id": "a", "turn_id": turn, "state": "cancelled"}
    assert agent_calls == []
    turn_row = row(sc, "a", turn)
    assert turn_row.state == "cancelled"
    assert turn_row.execution_seq == 1
    assert turn_row.body["context_materialization"] is not None
    assert turn_row.body["output"] is None


@pytest.mark.asyncio
async def test_process_cancel_discards_agent_success(sc: ConversationStore) -> None:
    sc.ensure("a")
    turn = accepted(sc, "a", "i1", "текущий")

    def hook() -> None:
        sc.cancel("a", turn)

    agent = agent_client(hook=hook)
    collect, _ = collect_client()
    result = await run_turn(sc, "a", turn, collect=collect, agent=agent)
    assert result["state"] == "cancelled"
    turn_row = row(sc, "a", turn)
    assert turn_row.state == "cancelled"
    assert turn_row.body["output"] is None
    assert turn_row.body["reply"] is None


@pytest.mark.asyncio
async def test_process_collect_error_finishes_failed(sc: ConversationStore) -> None:
    sc.ensure("a")
    turn = accepted(sc, "a", "i1", "текущий")

    async def caller(payload: dict[str, object], context: object) -> dict[str, object]:
        raise ServiceError("assistant_context_error", "нет данных", {})

    result = await run_turn(
        sc,
        "a",
        turn,
        collect=ScopedAssistantContextClient(caller),
        agent=agent_client(),
    )
    assert result["state"] == "failed"
    turn_row = row(sc, "a", turn)
    assert turn_row.state == "failed"
    assert turn_row.body["error"]["code"] == "assistant_context_error"
    assert turn_row.body["context_materialization"] is None
    assert turn_row.execution_seq == 1


@pytest.mark.asyncio
async def test_process_store_error_keeps_running(
    sc: ConversationStore, tmp_path
) -> None:
    sc.ensure("a")
    a1 = accepted(sc, "a", "i1", "Задача a1.")
    assert claim(sc, "a", a1) == "running"
    sc.finish("a", a1, state="cancelled")
    a2 = accepted(sc, "a", "i2", "второй")
    original_claim = sc.claim

    def claim_and_corrupt(*args: object, **kwargs: object) -> str:
        state = cast(str, original_claim(*args, **kwargs))  # type: ignore[arg-type]
        conn = raw_connect(tmp_path / "state")
        try:
            conn.execute(
                "UPDATE turns SET request_json = ? WHERE turn_id = ?",
                (
                    canonical_json(
                        sc_payload(conversation_id="a", input_id="i1", text="испорчено")
                    ),
                    a1,
                ),
            )
            conn.commit()
        finally:
            conn.close()
        return state

    sc.claim = claim_and_corrupt  # type: ignore[method-assign]
    with pytest.raises(ServiceError) as exc:
        await run_turn(sc, "a", a2, collect=collect_client()[0], agent=agent_client())
    assert exc.value.code == "assistant_store_error"
    assert row(sc, "a", a2).state == "running"


@pytest.mark.asyncio
async def test_materialization_does_not_bump_revision(
    sc: ConversationStore, tmp_path
) -> None:
    sc.ensure("a")
    turn = accepted(sc, "a", "i1", "текущий")
    assert claim(sc, "a", turn) == "running"

    def revision() -> int:
        conn = raw_connect(tmp_path / "state")
        try:
            row = conn.execute(
                "SELECT context_revision FROM conversations WHERE conversation_id = 'a'"
            ).fetchone()
            return row[0]
        finally:
            conn.close()

    collect, _ = collect_client()
    await materialize_turn(sc, row(sc, "a", turn), context_client=collect, context=None)
    assert revision() == 0
    sc.finish("a", turn, state="answered", output=simple_output("готово"))
    assert revision() == 1


@pytest.mark.asyncio
async def test_cancel_beats_runtime_stopping(sc: ConversationStore) -> None:
    sc.ensure("a")
    turn = accepted(sc, "a", "i1", "текущий")

    async def failing_agent(payload: object, context: object) -> dict[str, object]:
        sc.cancel("a", turn)
        raise ServiceError("runtime_stopping", "остановка", {})

    result = await run_turn(
        sc, "a", turn, collect=collect_client()[0], agent=AgentClient(failing_agent)
    )
    assert result["state"] == "cancelled"
    assert row(sc, "a", turn).state == "cancelled"


@pytest.mark.asyncio
async def test_cancelled_error_commits_interrupted(sc: ConversationStore) -> None:
    sc.ensure("a")
    turn = accepted(sc, "a", "i1", "текущий")
    started = asyncio.Event()

    async def hanging_agent(payload: object, context: object) -> dict[str, object]:
        started.set()
        await asyncio.Event().wait()
        raise AssertionError

    task = asyncio.ensure_future(
        run_turn(
            sc, "a", turn, collect=collect_client()[0], agent=AgentClient(hanging_agent)
        )
    )
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert row(sc, "a", turn).state == "interrupted"
    assert row(sc, "a", turn).body["cancel_requested"] is False


@pytest.mark.asyncio
async def test_cancelled_error_commits_cancelled_when_requested(
    sc: ConversationStore,
) -> None:
    sc.ensure("a")
    turn = accepted(sc, "a", "i1", "текущий")
    started = asyncio.Event()

    async def cancelling_agent(payload: object, context: object) -> dict[str, object]:
        started.set()
        sc.cancel("a", turn)
        await asyncio.sleep(10)
        raise AssertionError

    task = asyncio.ensure_future(
        run_turn(
            sc,
            "a",
            turn,
            collect=collect_client()[0],
            agent=AgentClient(cancelling_agent),
        )
    )
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert row(sc, "a", turn).state == "cancelled"
