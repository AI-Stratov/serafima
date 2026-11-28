from copy import deepcopy

import pytest

from serafima_plugin_api import ServiceError
from serafima_plugin_sdk import directory_scope_sha256

from serafima_assistant.change_store import ChangeConversationStore
from serafima_assistant.directory import prepare_directory_state
from serafima_assistant.model_store import ModelConversationStore

from conftest import sc_payload


def authority():
    scope = {
        "scope_version": 1,
        "server_id": "server-a",
        "issuer_instance_id": "workspace",
        "reader_instance_id": "ui_gateway",
        "assistant_provider_instance_id": "assistant",
        "default_conversation_id": "a",
    }
    return {
        "scope": scope,
        "scope_sha256": directory_scope_sha256(scope),
        "assistant_generation": "22222222-2222-4222-8222-222222222222",
        "workspace_generation": "11111111-1111-4111-8111-111111111111",
    }


def opened(root, cls=ModelConversationStore):
    full = authority()
    if not (root / "conversation.sqlite3").exists():
        prepare_directory_state(
            root,
            "assistant",
            {
                name: full[name]
                for name in ("scope", "scope_sha256", "assistant_generation")
            },
            fresh=True,
        )
    return cls(
        root,
        "assistant",
        authority=full,
        work_provider="work",
        workspace_provider="workspace",
    )


def choice(model):
    return {"model_id": model, "catalog_revision": "catalog-1"}


def route(ref):
    return {
        "model_id": ref["model_id"],
        "agent_binding": "agent_" + ref["model_id"],
        "route_revision": "route-1",
        "route_instance_ids": ["agent", "model"],
        "components": [{"artifact": "code-1", "bindings": {}}],
    }


def state(store, conversation):
    revision, current, last = store.preferences(conversation)
    return {
        "provider_instance_id": "assistant",
        "resource_revision": revision,
        "catalog_revision": "catalog-1",
        "models": [
            {
                "model_id": model,
                "label": model.upper(),
                "available": True,
                "unavailable_reason": None,
            }
            for model in ("x", "y")
        ],
        "default_model_id": "x",
        "conversation_model_id": current,
        "last_model_id": last,
    }


def select(store, conversation, model, key):
    request = {
        "request_id": key,
        "expected_resource_revision": state(store, conversation)["resource_revision"],
        "conversation_id": conversation,
        "model_ref": choice(model),
    }
    return store.select_model(request, lambda ref: state(store, ref), route), request


def test_model_selection_and_admission_survive_cold_retry_without_changing_other_chats(
    tmp_path,
):
    root = tmp_path / "assistant"
    store = opened(root)
    for conversation in ("b", "c"):
        store.ensure(conversation)
    first_select, request = select(store, "a", "x", "choose-a")
    accepted_request = {**sc_payload("a", "input-a"), "model_ref": choice("x")}
    receipt = store.admit_model(accepted_request, route)
    select(store, "b", "y", "choose-b")
    assert state(store, "a")["conversation_model_id"] == "x"
    assert state(store, None)["last_model_id"] == "y"
    assert (
        store.select_model(request, lambda ref: state(store, ref), route)
        == first_select
    )
    assert state(store, None)["last_model_id"] == "y"
    draft_request = {**sc_payload("c", "input-c"), "model_ref": choice("x")}
    store.admit_model(draft_request, route)
    assert state(store, "c")["conversation_model_id"] == "x"
    assert state(store, None)["last_model_id"] == "y"
    select(store, "a", "y", "choose-new-a")
    assert store.model_route(receipt["turn_id"])["model_id"] == "x"
    store.close()
    store = opened(root)
    assert state(store, "a")["conversation_model_id"] == "y"
    assert state(store, None)["last_model_id"] == "y"

    def unavailable(ref):
        raise ServiceError("model_unavailable", "offline", {})

    assert store.admit_model(accepted_request, unavailable) == receipt
    assert store.model_route(receipt["turn_id"])["model_id"] == "x"
    before = store._conn.execute("SELECT COUNT(*) FROM turns").fetchone()[0]
    with pytest.raises(ServiceError, match="другими параметрами"):
        store.admit_model({**accepted_request, "model_ref": choice("y")}, route)
    assert store._conn.execute("SELECT COUNT(*) FROM turns").fetchone()[0] == before
    store.close()


def test_model_failures_and_rebased_command_keep_preferences_and_admission_unchanged(
    tmp_path,
):
    store = opened(tmp_path / "assistant")
    _, request = select(store, "a", "x", "select")
    before = state(store, "a")
    with pytest.raises(ServiceError, match="другими параметрами"):
        store.select_model(
            {**request, "model_ref": choice("y")}, lambda ref: state(store, ref), route
        )
    assert state(store, "a") == before
    with pytest.raises(ServiceError, match="уже изменился"):
        store.select_model(
            {**request, "request_id": "stale", "expected_resource_revision": "model-0"},
            lambda ref: state(store, ref),
            route,
        )

    def unavailable(ref):
        raise ServiceError("model_unavailable", "offline", {})

    with pytest.raises(ServiceError):
        store.admit_model({**sc_payload("a"), "model_ref": choice("x")}, unavailable)
    assert store._conn.execute("SELECT COUNT(*) FROM turns").fetchone()[0] == 0
    assert state(store, "a") == before
    assert store.model_request("select")["status"] == "done"
    store.close()


def test_model_upgrade_preserves_legacy_queued_request_hash(tmp_path):
    root = tmp_path / "assistant"
    legacy = opened(root, ChangeConversationStore)
    receipt = legacy.admit(sc_payload("a"))
    before = tuple(
        legacy._conn.execute(
            "SELECT request_json,request_sha256 FROM turns WHERE turn_id=?",
            (receipt["turn_id"],),
        ).fetchone()
    )
    legacy.close()
    current = opened(root)
    assert (
        tuple(
            current._conn.execute(
                "SELECT request_json,request_sha256 FROM turns WHERE turn_id=?",
                (receipt["turn_id"],),
            ).fetchone()
        )
        == before
    )
    assert current.model_route(receipt["turn_id"]) is None
    assert current.get_turn("a", receipt["turn_id"]).state == "queued"
    current.close()


@pytest.mark.asyncio
async def test_accepted_route_is_executed_after_preference_change_and_refuses_replaced_provider(
    tmp_path,
):
    from types import SimpleNamespace
    from serafima_assistant.model_plugin import SelectedAgent

    store = opened(tmp_path / "assistant")
    request = {**sc_payload("a"), "model_ref": choice("x")}
    receipt = store.admit_model(request, route)
    select(store, "a", "y", "changed")
    calls = []

    async def call(alias, payload, context):
        calls.append(alias)
        return {
            "text": alias,
            "appended_messages": [
                {"role": "assistant", "content": alias, "tool_calls": []}
            ],
            "model_calls": 1,
            "tool_calls": 0,
        }

    plugin = SimpleNamespace(
        _env=SimpleNamespace(call=call),
        _models=lambda: store,
        _route=lambda model_id: route(choice(model_id)),
    )
    agent = SelectedAgent(plugin)
    origin = {
        "kind": "conversation",
        "conversation_ref": {
            "provider_instance_id": "assistant",
            "conversation_id": "a",
        },
        "turn_id": receipt["turn_id"],
        "reply_to": request["reply_to"],
    }
    messages = [
        {"role": "system", "content": "system"},
        {"role": "user", "content": "question"},
    ]
    await agent.execute_v1(messages, origin)
    assert calls == ["agent_x"]
    changed = deepcopy(route(choice("x")))
    changed["components"][0]["artifact"] = "replaced"
    plugin._route = lambda model_id: changed
    with pytest.raises(ServiceError, match="изменилась"):
        await agent.execute_v1(messages, origin)
    assert calls == ["agent_x"]
    store.close()


@pytest.mark.asyncio
async def test_legacy_queued_turn_keeps_fixed_agent_after_upgrade_choice_and_restart(
    tmp_path,
):
    from types import SimpleNamespace
    from serafima_assistant.model_plugin import SelectedAgent

    root = tmp_path / "assistant"
    legacy = opened(root, ChangeConversationStore)
    request = sc_payload("a", "legacy-input")
    receipt = legacy.admit(request)
    legacy.close()
    current = opened(root)
    select(current, "a", "y", "choose-y")
    current.close()
    current = opened(root)
    calls = []

    async def call(alias, payload, context):
        calls.append(alias)
        text = "MODEL_X" if alias == "agent" else "MODEL_Y"
        return {
            "text": text,
            "appended_messages": [
                {"role": "assistant", "content": text, "tool_calls": []}
            ],
            "model_calls": 1,
            "tool_calls": 0,
        }

    plugin = SimpleNamespace(
        _env=SimpleNamespace(call=call),
        _models=lambda: current,
        _route=lambda model_id: route(choice(model_id)),
    )
    origin = {
        "kind": "conversation",
        "conversation_ref": {
            "provider_instance_id": "assistant",
            "conversation_id": "a",
        },
        "turn_id": receipt["turn_id"],
        "reply_to": request["reply_to"],
    }
    output = await SelectedAgent(plugin).execute_v1(
        [
            {"role": "system", "content": "system"},
            {"role": "user", "content": "question"},
        ],
        origin,
    )
    assert output["text"] == "MODEL_X"
    assert calls == ["agent"]
    assert state(current, "a")["conversation_model_id"] == "y"
    current.close()
