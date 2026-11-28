"""Materialization preserves base context and bounded optional evidence."""

from __future__ import annotations

import asyncio
import json

import pytest
from serafima_plugin_api import ServiceError
from serafima_plugin_sdk import AssistantEnrichmentClient, ScopedAssistantContextClient

from conftest import sc_payload
from serafima_assistant.context import materialize_turn
from serafima_assistant.directory import prepare_directory_state
from serafima_assistant.inbox import submit_v1
from serafima_assistant.store import ConversationStore
from test_directory_state import authority


@pytest.fixture
def prepared(tmp_path):
    expected = authority()
    prepare_directory_state(tmp_path, "assistant", expected, fresh=True)
    store = ConversationStore(tmp_path, "assistant", directory_authority=expected)
    turn = submit_v1(store, sc_payload(conversation_id="main", text="Hello"))["turn_id"]
    assert store.claim("main", turn, None, 2, max_context_chars=1000) == "running"
    try:
        yield store, turn
    finally:
        store.close()


def clients(base, optional):
    async def collect(payload, context):
        return await base(payload)

    async def enrich(payload, context):
        return await optional(payload)

    return ScopedAssistantContextClient(collect), AssistantEnrichmentClient(enrich)


async def materialize(prepared, base, optional):
    store, turn = prepared
    left, right = clients(base, optional)
    return await materialize_turn(
        store,
        store.get_turn("main", turn),
        context_client=left,
        enrichment_client=right,
        enrichment_provider="workspace",
        context=None,
    )


@pytest.mark.asyncio
async def test_base_first_remaining_budget_and_saved_materialization_never_recollects(
    prepared,
):
    events = []

    async def base(payload):
        events.append("base")
        assert payload["max_chars"] == 1000
        return {"blocks": [{"source_ref": "base", "text": "Owner context"}]}

    async def optional(payload):
        events.append("optional")
        assert payload["max_chars"] == 983
        return {
            "status": "available",
            "blocks": [{"source_ref": "task", "text": "Pinned fact"}],
            "error": None,
        }

    result = await materialize(prepared, base, optional)
    store, turn = prepared
    assert [row["source_ref"] for row in result["blocks"]] == ["base", "task"]
    saved = store._conn.execute(
        "SELECT observation_json FROM context_enrichment WHERE turn_id=?", (turn,)
    ).fetchone()[0]
    assert json.loads(saved) == {
        "provider_instance_id": "workspace",
        "status": "available",
        "error": None,
    }
    assert await materialize(prepared, base, optional) == result
    assert events == ["base", "optional"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error",
    [
        TimeoutError("owner timeout"),
        RuntimeError("owner bug"),
        ServiceError("assistant_context_error", "corrupt", {}),
    ],
)
async def test_owner_error_not_relabelled_unavailable(prepared, error):
    async def base(payload):
        return {"blocks": []}

    async def optional(payload):
        raise error

    with pytest.raises(type(error)) as caught:
        await materialize(prepared, base, optional)
    assert caught.value is error
    store, turn = prepared
    assert store.get_turn("main", turn).body["context_materialization"] is None
    assert (
        store._conn.execute("SELECT COUNT(*) FROM context_enrichment").fetchone()[0]
        == 0
    )


@pytest.mark.asyncio
async def test_base_failure_does_not_invoke_optional(prepared):
    error = ServiceError("base_unavailable", "Required", {})

    async def base(payload):
        raise error

    async def optional(payload):
        raise AssertionError("Optional invoked after base failure")

    with pytest.raises(ServiceError) as caught:
        await materialize(prepared, base, optional)
    assert caught.value is error


@pytest.mark.asyncio
@pytest.mark.parametrize("suppress", [False, True])
async def test_deadline_joins_optional_and_preserves_base_with_notice(
    prepared, monkeypatch, suppress
):
    from serafima_assistant import enrichment

    monkeypatch.setattr(enrichment, "SECONDS", 0.01)
    joined = asyncio.Event()

    async def base(payload):
        return {"blocks": [{"source_ref": "base", "text": "Owner context"}]}

    async def optional(payload):
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            if not suppress:
                raise
            return {
                "status": "available",
                "blocks": [{"source_ref": "late", "text": "Late"}],
                "error": None,
            }
        finally:
            joined.set()

    result = await materialize(prepared, base, optional)
    assert joined.is_set()
    assert [row["source_ref"] for row in result["blocks"]] == ["base"]
    assert enrichment.NOTICE in result["prepared_messages"][0]["content"]
    store, turn = prepared
    assert (
        json.loads(
            store._conn.execute(
                "SELECT observation_json FROM context_enrichment WHERE turn_id=?",
                (turn,),
            ).fetchone()[0]
        )["status"]
        == "unavailable"
    )


@pytest.mark.asyncio
async def test_caller_cancellation_joins_without_materialization(prepared):
    entered, joined = asyncio.Event(), asyncio.Event()

    async def base(payload):
        return {"blocks": []}

    async def optional(payload):
        entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            joined.set()

    task = asyncio.create_task(materialize(prepared, base, optional))
    await entered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert joined.is_set()
    store, turn = prepared
    assert store.get_turn("main", turn).body["context_materialization"] is None


@pytest.mark.asyncio
async def test_programmatic_failure_in_schema5_saves_observation_without_model_or_enrichment(
    tmp_path,
):
    from test_failures import source, reader, event, process
    from serafima_assistant.failures import accept_failure

    expected = authority()
    prepare_directory_state(tmp_path, "assistant", expected, fresh=True)
    store = ConversationStore(tmp_path, "assistant", directory_authority=expected)
    read = source(conversation_id="main")
    receipt = await accept_failure(store, reader(read), event(read))
    result = await process(store, receipt["turn_id"], "main")
    assert result["state"] == "answered"
    body = store.get_turn("main", receipt["turn_id"]).body
    store.close()
    reopened = ConversationStore(tmp_path, "assistant", directory_authority=expected)
    try:
        assert reopened.get_turn("main", receipt["turn_id"]).body == body
        observed = json.loads(
            reopened._conn.execute(
                "SELECT observation_json FROM context_enrichment WHERE turn_id=?",
                (receipt["turn_id"],),
            ).fetchone()[0]
        )
        assert observed == {
            "provider_instance_id": "workspace",
            "status": "not_applicable",
            "error": None,
        }
    finally:
        reopened.close()
