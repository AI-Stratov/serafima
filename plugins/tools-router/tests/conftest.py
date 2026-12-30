from __future__ import annotations

from dataclasses import dataclass, field
from types import SimpleNamespace

import pytest
from serafima_plugin_api import CallContext, PackageIdentity

from serafima_tools_router.plugin import create

CONTEXT = CallContext("run-1", "router-call", "parent-1")
ORIGIN = {"owner": "a", "nested": {"unchanged": True}}


def spec(name):
    return {"name": name, "description": name, "input_schema": {"type": "object"}}


@dataclass
class Provider:
    name: str
    tools: list = field(default_factory=list)
    calls: list = field(default_factory=list)
    lists: list = field(default_factory=list)
    list_hook: object = None
    call_hook: object = None

    async def list(self, payload, context):
        self.lists.append((payload, context))
        if self.list_hook:
            return await self.list_hook(payload, context)
        return {"tools": self.tools}

    async def call(self, payload, context):
        self.calls.append((payload, context))
        if self.call_hook:
            return await self.call_hook(payload, context)
        return {"status": "ok", "content": self.name}


class Env:
    instance_id = "router"
    artifact = PackageIdentity(
        "serafima-tools-router",
        "0.1.0",
        "serafima_tools_router",
        "editable",
        "1" * 64,
        None,
    )

    def __init__(self, state_dir, providers, bindings=None, unavailable=()):
        self.state_dir = state_dir
        self.providers = providers
        self.unavailable = set(unavailable)
        self.bindings = (
            bindings
            if bindings is not None
            else {
                f"{name}_{operation}": provider.name
                for name, provider in providers.items()
                for operation in ("list", "call")
            }
        )

    async def call(self, alias, payload, context=None):
        name, operation = alias.rsplit("_", 1)
        return await getattr(self.providers[name], operation)(payload, context)

    def composition(self):
        return SimpleNamespace(
            to_json=lambda: {
                "instances": [
                    {"instance_id": self.instance_id, "bindings": self.bindings}
                ]
            }
        )

    def availability(self):
        return SimpleNamespace(
            to_json=lambda: {
                "areas": [
                    {
                        "area_id": row.name,
                        "status": (
                            "unavailable"
                            if row.name in self.unavailable
                            else "available"
                        ),
                    }
                    for row in self.providers.values()
                ],
                "instances": [
                    {
                        "instance_id": row.name,
                        "area_id": row.name,
                        "status": (
                            "unavailable"
                            if row.name in self.unavailable
                            else "available"
                        ),
                    }
                    for row in self.providers.values()
                ],
            }
        )


def provider_config(providers, *, optional=False):
    return {
        "providers": [
            {
                "alias": alias,
                "optional": optional,
                "tool_names": [row.tools[0]["name"]] if row.tools else ["tool_a"],
            }
            for alias, row in providers.items()
        ]
    }


@pytest.fixture
def rig(tmp_path):
    a = Provider("report", [spec("work_report_start")])
    b = Provider("gitlab", [spec("gitlab_mr_analyze")])
    env = Env(tmp_path, {"report": a, "gitlab": b})
    return SimpleNamespace(
        plugin=create(provider_config({"report": a, "gitlab": b}), env),
        env=env,
        a=a,
        b=b,
    )


def call_payload(name="gitlab_mr_analyze", envelope=None):
    return {
        "name": name,
        "arguments": {"url": "https://example.test/group/repo/-/merge_requests/1"},
        "tool_call_id": "tool-1",
        "invocation_context": ORIGIN if envelope is None else envelope,
    }
