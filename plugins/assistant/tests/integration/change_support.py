from __future__ import annotations

import json
from copy import deepcopy
from importlib.resources import files
from types import SimpleNamespace

from serafima_plugin_api import CallContext
from serafima_plugin_sdk.contracts import change_execution as e
from serafima_plugin_sdk.contracts import change_ingress as i
from serafima_plugin_sdk.contracts import change_outcome as o

from serafima_assistant.change_plugin import create
from serafima_assistant.directory import prepare_directory_state

CONTEXT = CallContext("host", "return-call", "work-return")
BASE = json.loads(
    files("serafima_plugin_sdk")
    .joinpath("resources/change_ingress/vectors.json")
    .read_text()
)["positive"]
OLD = json.loads(
    files("serafima_plugin_sdk")
    .joinpath("resources/code_change/vectors.json")
    .read_text()
)


def source(kind="cancelled", *, goal=None, serial=None):
    ingress = deepcopy(BASE["ingress_read_output"])
    route = deepcopy(BASE["route"])
    key = ingress["ingress"]["execution_input"]["key"]
    key["issuer_instance_id"] = "workspace"
    if serial is not None:
        key["launch_id"] = format(serial, "064x")
        ingress["ingress"]["execution_input"]["snapshot"]["launch_id"] = key[
            "launch_id"
        ]
        ingress["receipt"]["admission"]["work_ref"]["work_id"] = "work" + str(serial)
    if goal is not None:
        ingress["ingress"]["execution_input"]["snapshot"]["goal"] = goal
    route["key"] = deepcopy(key)
    route["execution_input_sha256"] = e.change_sha256(
        ingress["ingress"]["execution_input"]
    )
    route_ref = {
        "provider_instance_id": "workspace",
        "route_id": route["route_id"],
        "sha256": e.change_sha256(route),
    }
    ingress["ingress"]["route_ref"] = deepcopy(route_ref)
    receipt = ingress["receipt"]
    receipt.update(
        key=deepcopy(key),
        ingress_sha256=e.change_sha256(ingress["ingress"]),
        route_ref=deepcopy(route_ref),
    )
    receipt["admission"].update(
        key=deepcopy(key), intent_sha256=route["execution_input_sha256"]
    )
    body = deepcopy(BASE["outcome"])
    body["work_ref"] = deepcopy(receipt["admission"]["work_ref"])
    body.update(
        kind=kind,
        route_ref=deepcopy(route_ref),
        ingress_sha256=receipt["ingress_sha256"],
        execution_input_sha256=route["execution_input_sha256"],
    )
    if kind == "accepted":
        body["payload"] = deepcopy(
            next(
                row["value"]
                for row in OLD
                if row["valid"] and row["contract"] == "result_read_output"
            )
        )
    else:
        body["payload"]["summary"]["work_ref"] = deepcopy(body["work_ref"])
        body["payload"]["summary"]["phase"] = (
            "blocked" if kind == "blocked_unknown" else kind
        )
        body["payload"]["summary"]["reason"] = (
            "outcome_unknown" if kind == "blocked_unknown" else None
        )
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
    ref = {
        "work_ref": body["work_ref"],
        "outcome_id": body["outcome_id"],
        "sha256": e.change_sha256(body),
    }
    event = {
        "event_id": o.change_event_id(
            ref, route_ref, BASE["authority"]["scope_sha256"]
        ),
        "conversation_ref": route["assistant_return"]["conversation_ref"],
        "reply_to": route["assistant_return"]["reply_to"],
        "outcome_ref": ref,
        "route_ref": route_ref,
    }
    captured = {
        "route": {
            "route_ref": route_ref,
            "route_json": e.canonical_change_bytes(route).decode(),
        },
        "ingress": ingress,
        "outcome": {
            "outcome_ref": ref,
            "outcome_json": e.canonical_change_bytes(body).decode(),
        },
    }
    i.validate_change_ingress_read_output(ingress)
    o.correlate_change_outcome_ingress(ingress, captured["outcome"])
    return deepcopy(event), deepcopy(captured)


class Rig:
    def __init__(self, path, monkeypatch, *, kind="cancelled"):
        self.path = path
        self.authority = deepcopy(BASE["authority"])
        self.event, self.captured = source(kind)
        self.calls = []
        self.model_calls = 0
        self.before = None
        self.before_model = None
        self.error = None
        self.rows = [
            {
                "instance_id": "assistant",
                "bindings": {
                    "context_enrichment": "workspace",
                    "change_route": "workspace",
                    "change_source": "change_work",
                    "change_ingress": "change_work",
                },
            }
        ]
        monkeypatch.setenv("SERAFIMA_CHANGE_TEST_DIRECTORY", json.dumps(self.authority))
        env = SimpleNamespace(
            instance_id="assistant",
            state_dir=path,
            composition=lambda: SimpleNamespace(
                to_json=lambda: {"instances": deepcopy(self.rows)}
            ),
            call=self.call,
        )
        self.plugin = create(
            {
                "directory_authority_env": "SERAFIMA_CHANGE_TEST_DIRECTORY",
                "max_history_turns": 8,
                "max_context_chars": 4000,
                "max_prepared_chars": 24000,
                "max_active_conversations": 2,
            },
            env,
        )

    async def open(self, *, fresh=True):
        if fresh:
            narrow = {
                name: self.authority[name]
                for name in ("scope", "scope_sha256", "assistant_generation")
            }
            prepare_directory_state(self.path, "assistant", narrow, fresh=True)
        await self.plugin.open()
        return self

    async def close(self):
        await self.plugin.close()

    async def call(self, alias, payload, context):
        self.calls.append((alias, deepcopy(payload)))
        assert not self.plugin._require_store()._conn.in_transaction
        if self.before is not None:
            await self.before(alias)
        if self.error is not None:
            raise self.error
        if alias in ("change_source", "change_ingress", "change_route"):
            return deepcopy(
                self.captured[
                    {
                        "change_source": "outcome",
                        "change_ingress": "ingress",
                        "change_route": "route",
                    }[alias]
                ]
            )
        if alias in ("agent", "reaction_agent"):
            self.model_calls += 1
            if self.before_model is not None:
                await self.before_model()
            return {
                "text": "Результат сохранён.",
                "appended_messages": [
                    {
                        "role": "assistant",
                        "content": "Результат сохранён.",
                        "tool_calls": [],
                    }
                ],
                "model_calls": 1,
                "tool_calls": 0,
            }
        if alias == "context":
            return {"blocks": []}
        if alias == "context_enrichment":
            return {"status": "not_applicable", "blocks": [], "error": None}
        raise AssertionError(alias)

    async def invoke(self, service, payload):
        return await self.plugin.provides[service](deepcopy(payload), CONTEXT)
