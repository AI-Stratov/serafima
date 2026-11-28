from __future__ import annotations

from typing import cast

import pytest
from serafima_plugin_api import ServiceError
from serafima_plugin_api.context import JsonObject

from conftest import sc_payload
from serafima_assistant.context import materialize_turn
from serafima_assistant.history import entry_view, get_v2, history_v2
from serafima_assistant.inbox import submit_v1
from serafima_assistant.store import ConversationStore, SCTurnRow

INSTANCE = "assistant"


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


def claim(sc: ConversationStore, conversation_id: str, turn_id: str) -> str:
    return sc.claim(
        conversation_id,
        turn_id,
        None,
        2,
        source_prompt="Ты Сима, тестовый ассистент.",
        max_history_turns=8,
        max_context_chars=4000,
        max_prepared_chars=24000,
    )


def row(sc: ConversationStore, conversation_id: str, turn_id: str) -> SCTurnRow:
    found = sc.get_turn(conversation_id, turn_id)
    assert found is not None
    return found


def output(text: str) -> dict[str, object]:
    return {
        "text": text,
        "appended_messages": [{"role": "assistant", "content": text, "tool_calls": []}],
        "model_calls": 1,
        "tool_calls": 0,
    }


def test_entry_view_null_fields_before_stages(sc: ConversationStore) -> None:
    sc.ensure("a")
    first = accepted(sc, "a", "i1", "первый")
    assert claim(sc, "a", first) == "running"
    sc.finish("a", first, state="answered", output=output("готово"))
    second = accepted(sc, "a", "i2", "второй")
    view = entry_view(row(sc, "a", second))
    assert view["context_revision"] is None
    assert view["context_basis_sha256"] is None
    assert view["prepared_sha256"] is None
    assert view["execution_seq"] is None
    assert view["conversation_id"] == "a"
    assert view["accepted_seq"] == 2
    assert view["trigger"] == {
        "source_kind": "user_input",
        "input_id": "i2",
        "text": "второй",
        "source_ref": "fixture:a:i2",
        "reply_to": {"route": "fixture", "destination": "owner"},
    }


def test_entry_view_reads_own_basis_and_materialization(
    sc: ConversationStore,
) -> None:
    sc.ensure("a")
    turn = accepted(sc, "a", "i1", "текущий")
    assert claim(sc, "a", turn) == "running"
    view = entry_view(row(sc, "a", turn))
    basis = cast(JsonObject, row(sc, "a", turn).body["context_basis"])
    assert view["context_revision"] == 0
    assert view["context_basis_sha256"] == basis["basis_sha256"]
    assert view["prepared_sha256"] is None
    materialization = {
        "blocks": [],
        "used_source_turn_ids": [],
        "prepared_messages": [
            {"role": "system", "content": "промпт"},
            {"role": "user", "content": "текущий"},
        ],
        "prepared_sha256": "a" * 64,
    }
    sc.save_materialization("a", turn, materialization)
    view = entry_view(row(sc, "a", turn))
    assert view["prepared_sha256"] == "a" * 64
    assert view["execution_seq"] == 1
    assert view["requested_mode"] == "queued"
    assert view["effective_mode"] == "queued"
    assert view["target_turn_id"] is None


def test_entry_view_interrupt_fields(sc: ConversationStore) -> None:
    sc.ensure("a")
    target = accepted(sc, "a", "i1", "первый")
    assert claim(sc, "a", target) == "running"
    followup = interrupt(sc, "a", "i2", target)
    view = entry_view(row(sc, "a", followup))
    assert view["requested_mode"] == "interrupt"
    assert view["effective_mode"] == "interrupt"
    assert view["target_turn_id"] == target


def test_get_v2_ok_not_found_and_mismatch(sc: ConversationStore) -> None:
    sc.ensure("a")
    sc.ensure("b")
    turn = accepted(sc, "a", "i1", "первый")
    view = get_v2(sc, {"conversation_id": "a", "turn_id": turn})
    assert view["turn_id"] == turn
    assert view["conversation_id"] == "a"
    with pytest.raises(ServiceError) as exc:
        get_v2(sc, {"conversation_id": "a", "turn_id": "missing"})
    assert exc.value.code == "not_found"
    with pytest.raises(ServiceError) as exc:
        get_v2(sc, {"conversation_id": "b", "turn_id": turn})
    assert exc.value.code == "turn_mismatch"
    with pytest.raises(ServiceError) as exc:
        get_v2(sc, {"conversation_id": "a"})
    assert exc.value.code == "bad_request"
    with pytest.raises(ServiceError) as exc:
        get_v2(sc, {"conversation_id": "missing", "turn_id": turn})
    assert exc.value.code == "conversation_not_found"


@pytest.mark.asyncio
async def test_history_order_by_accepted_seq_not_execution(
    sc: ConversationStore,
) -> None:
    from serafima_plugin_sdk import ScopedAssistantContextClient

    async def caller(payload: dict[str, object], context: object) -> dict[str, object]:
        return {"blocks": []}

    sc.ensure("a")
    a1 = accepted(sc, "a", "i1", "Задача a1.")
    a2 = accepted(sc, "a", "i2", "Задача a2.")
    accepted(sc, "a", "i3", "Задача a3.")
    assert claim(sc, "a", a1) == "running"
    a4 = interrupt(sc, "a", "i4", a1)
    sc.finish("a", a1, state="cancelled")
    assert claim(sc, "a", a4) == "running"
    await materialize_turn(
        sc,
        row(sc, "a", a4),
        context_client=ScopedAssistantContextClient(caller),
        context=None,
    )
    sc.finish("a", a4, state="answered", output=output("готово"))
    assert claim(sc, "a", a2) == "running"
    sc.finish("a", a2, state="answered", output=output("готово"))

    page = history_v2(
        sc, {"conversation_id": "a", "before_entry_seq": None, "limit": 10}
    )
    assert page["conversation_id"] == "a"
    assert [entry["accepted_seq"] for entry in page["entries"]] == [1, 2, 3, 4]
    assert [
        cast(JsonObject, entry["trigger"])["input_id"] for entry in page["entries"]
    ] == ["i1", "i2", "i3", "i4"]
    assert [entry["execution_seq"] for entry in page["entries"]] == [1, 3, None, 2]
    assert page["next_before_entry_seq"] is None


def test_history_pagination_by_accepted_seq(sc: ConversationStore) -> None:
    sc.ensure("a")
    for n in (1, 2, 3, 4):
        accepted(sc, "a", f"i{n}", f"ход {n}")
    page = history_v2(
        sc, {"conversation_id": "a", "before_entry_seq": None, "limit": 2}
    )
    assert [entry["accepted_seq"] for entry in page["entries"]] == [3, 4]
    assert page["next_before_entry_seq"] == 3
    earlier = history_v2(
        sc, {"conversation_id": "a", "before_entry_seq": 3, "limit": 2}
    )
    assert [entry["accepted_seq"] for entry in earlier["entries"]] == [1, 2]
    assert earlier["next_before_entry_seq"] is None


def test_history_v2_errors(sc: ConversationStore) -> None:
    with pytest.raises(ServiceError) as exc:
        history_v2(
            sc, {"conversation_id": "missing", "before_entry_seq": None, "limit": 5}
        )
    assert exc.value.code == "conversation_not_found"
    with pytest.raises(ServiceError) as exc:
        history_v2(sc, {"conversation_id": "a"})
    assert exc.value.code == "bad_request"
    sc.ensure("a")
    with pytest.raises(ServiceError) as exc:
        history_v2(sc, {"conversation_id": "a", "before_entry_seq": None, "limit": 0})
    assert exc.value.code == "bad_request"
    with pytest.raises(ServiceError) as exc:
        history_v2(sc, {"conversation_id": "a", "before_entry_seq": 0, "limit": 5})
    assert exc.value.code == "bad_request"
