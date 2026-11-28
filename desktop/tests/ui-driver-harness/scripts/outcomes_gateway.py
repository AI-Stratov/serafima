from __future__ import annotations

import asyncio
import hashlib
import json
import os
import ssl
import sys
from pathlib import Path

import pytest

WORK = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(WORK / "plugins/client-gateway/tests"))

from harness_env import TOKEN, build_ui
from serafima_plugin_api import ServiceError
from serafima_plugin_sdk import (
    compile_ui_catalog,
    failure_event_id_from_ref,
    work_failure_id,
)


async def main() -> None:
    root = Path(sys.argv[1])
    root.mkdir(parents=True, exist_ok=True)
    patch = pytest.MonkeyPatch()
    plugin, env, assistant = build_ui(root, patch, text=True, outcomes=True)
    work = {"provider_instance_id": "work", "work_id": "work1"}
    failure = {
        "work_ref": work,
        "failure_id": work_failure_id(work),
        "sha256": "f" * 64,
    }
    result = {"work_ref": work, "result_id": "result1", "sha256": "a" * 64}
    target = {"route": "text:gateway-test", "destination": "c1"}
    turns = {
        "result-turn": assistant.turn_view(
            "c1",
            "result-turn",
            state="answered",
            reply_id="result-reply",
            text="Проверенный результат",
            accepted_seq=2,
            execution_seq=2,
            trigger={
                "source_kind": "work_result",
                "event_id": "work:work1:result1",
                "accepted_result_ref": result,
                "goal": "Проверить результат",
                "reply_to": target,
                "text_sha256": "a" * 64,
                "omitted_chars": 0,
            },
        ),
        "failure-turn": assistant.turn_view(
            "c1",
            "failure-turn",
            state="answered",
            reply_id="failure-reply",
            text="Не удалось подготовить проверенный отчёт.",
            accepted_seq=3,
            execution_seq=3,
            trigger={
                "source_kind": "work_failure",
                "event_id": failure_event_id_from_ref(failure),
                "failure_ref": failure,
                "goal": "Подготовить отчёт",
                "reply_to": target,
            },
        ),
    }

    async def get(payload, context):
        assistant.calls.append(("get", payload))
        turn = turns.get(payload["turn_id"])
        if turn is not None:
            return turn
        if payload["turn_id"] == "turn-1":
            return assistant.turn_view(payload["conversation_id"])
        raise ServiceError("not_found", "turn not found", {})

    async def history(payload, context):
        assistant.calls.append(("history", payload))
        return {
            "conversation_id": payload["conversation_id"],
            "entries": list(turns.values()),
            "next_before_entry_seq": None,
        }

    env._services["assistant_get"] = get
    env._services["assistant_history"] = history

    async def catalog_read(payload, context):
        return compile_ui_catalog(env.composition(), []).to_json()

    env._services["catalog_read"] = catalog_read
    await plugin.open()
    hello_gate = asyncio.Event()
    wire = []
    app = plugin._server._app

    async def observed_app(scope, receive, send):
        async def observed_send(message):
            if message["type"] == "websocket.accept":
                wire.append(
                    {
                        "event": "accept",
                        "offered": scope.get("subprotocols"),
                        "selected": message.get("subprotocol"),
                    }
                )
            if message["type"] == "websocket.send" and message.get("text"):
                value = json.loads(message["text"])
                if value.get("type") == "hello":
                    await hello_gate.wait()
                    await send(message)
                    wire.append({"event": "hello_sent", "hello": value})
                    return
            await send(message)

        await app(scope, receive, observed_send)

    plugin._server._app = observed_app
    task = asyncio.create_task(plugin.run())
    resources = {
        "pid": os.getpid(),
        "state": "running",
        "root": str(root),
        "factory": "create_ui_text_outcomes",
    }
    ledger = root / "resources.json"
    try:
        async with asyncio.timeout(5):
            while not plugin._server.transport_listening:
                await asyncio.sleep(0.005)
        certificate = (
            WORK / "plugins/client-gateway/tests/fixtures/text_preflight.crt"
        ).read_text()
        token = root / "token"
        token.write_text(TOKEN)
        token.chmod(0o600)
        ready = {
            "server_id": "ui-gw-test",
            "url": f"wss://127.0.0.1:{plugin._server.port}/ui/v1/ws",
            "fingerprint": hashlib.sha256(
                ssl.PEM_cert_to_DER_cert(certificate)
            ).hexdigest(),
            "token_file": str(token),
            "data_dir": str(root / "native"),
            "product_profile_id": "product-profile",
            "text_protocol": "serafima.text.v2",
        }
        ledger.write_text(json.dumps(resources) + "\n")
        print(json.dumps(ready), flush=True)
        while True:
            line = await asyncio.to_thread(sys.stdin.readline)
            if not line or line.strip() == "stop":
                break
            if line.strip() == "stats":
                print(
                    json.dumps(
                        {
                            "submits": [
                                payload
                                for op, payload in assistant.calls
                                if op == "submit"
                            ],
                            "calls": assistant.calls,
                            "wire": wire,
                        }
                    ),
                    flush=True,
                )
            elif line.strip() == "release":
                hello_gate.set()
                print(json.dumps({"released": True}), flush=True)
    finally:
        await plugin.close()
        await asyncio.gather(task, return_exceptions=True)
        await env.cancel_spawned()
        patch.undo()
        resources["state"] = "closed"
        ledger.write_text(json.dumps(resources) + "\n")


asyncio.run(main())
