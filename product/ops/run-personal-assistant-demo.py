#!/usr/bin/env python3
"""Local demo runner and smoke check for personal Serafima."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import shutil
import ssl
import sys
import tempfile
from pathlib import Path

from typing import Literal

from serafima_plugin_api import JsonObject
from serafima_plugin_sdk.fs_security import install_shutdown_handlers
from wsproto.events import Message

REPO_ROOT = Path(__file__).resolve().parents[2]
PRODUCT_DIR = REPO_ROOT / "product"
HOST_BACKEND = REPO_ROOT / "platform" / "host" / "src" / "backend"
KNOWLEDGE_DIR = PRODUCT_DIR / "data" / "personal-assistant-knowledge"
DEFAULT_TOKEN = "personal-assistant-local-demo-token"

for path_entry in (PRODUCT_DIR, HOST_BACKEND):
    text = str(path_entry)
    if text not in sys.path:
        sys.path.insert(0, text)

from composition._types import (  # noqa: E402
    Provider,
    build_ui_gateway_config,
    ensure_protected_dir,
)
from composition.personal_assistant import (  # noqa: E402
    build_personal_assistant_profile,
)
from infrastructure.container.runtime import Runtime  # noqa: E402
from infrastructure.runtime.profile import build_profile  # noqa: E402
from ops._demo_transport import (  # noqa: E402
    TEXT_PROTOCOL,
    TEXT_WS_PATH,
    UI_PROTOCOL,
    UI_WS_PATH,
    WsClient,
    create_ephemeral_tls_pair,
    ws_connect,
)


async def _start_local_model_stub() -> tuple[asyncio.AbstractServer, str]:
    async def handle(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            header_bytes = await reader.readuntil(b"\r\n\r\n")
            headers_text = header_bytes.decode("utf-8", errors="replace")
            content_length = 0
            for line in headers_text.splitlines()[1:]:
                if line.lower().startswith("content-length:"):
                    content_length = int(line.split(":", 1)[1].strip())
            body = await reader.readexactly(content_length) if content_length else b"{}"
            req = json.loads(body.decode("utf-8"))
            all_text = json.dumps(req.get("messages", []), ensure_ascii=False)
            has_rule = "Личные ответы Сима даёт коротко и по фактам" in all_text
            answer = (
                "Личные ответы Сима даёт коротко и по фактам. "
                "Сейчас горит sample-web !901 (риск ACCESS EXCLUSIVE при миграции users)."
                if has_rule
                else "Коротко по факту: срочных рисков не зафиксировано."
            )
            chunks = [
                json.dumps(
                    {
                        "id": "demo-chat-1",
                        "object": "chat.completion.chunk",
                        "choices": [
                            {
                                "index": 0,
                                "delta": {"role": "assistant", "content": answer},
                                "finish_reason": None,
                            }
                        ],
                    },
                    ensure_ascii=False,
                ),
                json.dumps(
                    {
                        "id": "demo-chat-1",
                        "object": "chat.completion.chunk",
                        "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                        "usage": {
                            "prompt_tokens": 32,
                            "completion_tokens": 24,
                            "total_tokens": 56,
                        },
                    },
                    ensure_ascii=False,
                ),
            ]
            sse_body = (
                "".join(f"data: {chunk}\n\n" for chunk in chunks) + "data: [DONE]\n\n"
            )
            payload = sse_body.encode("utf-8")
            resp = (
                b"HTTP/1.1 200 OK\r\n"
                b"Content-Type: text/event-stream; charset=utf-8\r\n"
                b"Cache-Control: no-cache\r\n"
                + f"Content-Length: {len(payload)}\r\n".encode("ascii")
                + b"Connection: close\r\n\r\n"
                + payload
            )
            writer.write(resp)
            await writer.drain()
        except Exception:
            pass
        finally:
            writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    return server, f"http://127.0.0.1:{port}/v1/chat/completions"


def _cert_fingerprint_hex(cert_path: Path) -> str:
    pem = cert_path.read_text(encoding="utf-8")
    der = ssl.PEM_cert_to_DER_cert(pem)
    return hashlib.sha256(der).hexdigest()


def _demo_gateway_config(port: int) -> JsonObject:
    return build_ui_gateway_config(
        server_id_env="SERAFIMA_DEMO_SERVER_ID",
        bind_host="127.0.0.1",
        port=port,
        bearer_env="SERAFIMA_DEMO_BEARER",
        cert_env="SERAFIMA_DEMO_CERT",
        key_env="SERAFIMA_DEMO_KEY",
    )


def _demo_suggestions() -> tuple[JsonObject, ...]:
    return (
        {
            "dedupe_key": "gitlab:17:901",
            "revision_key": "demo-rev-901",
            "source_kind": "gitlab",
            "project_key": "sample-web",
            "urgency": "urgent",
            "title": "sample-web !901: блокирующая миграция users",
            "summary": "ALTER TABLE может взять ACCESS EXCLUSIVE на таблице users. Стоит перевести в online-шаги.",
            "why_now": "Нужно внимание до мержа",
            "evidence_links": [
                {
                    "label": "MR !901",
                    "url": "https://git.example/team/sample-web/-/merge_requests/901",
                }
            ],
            "actions": [
                {
                    "kind": "open_url",
                    "label": "Открыть MR",
                    "url": "https://git.example/team/sample-web/-/merge_requests/901",
                }
            ],
        },
        {
            "dedupe_key": "gitlab:21:412",
            "revision_key": "demo-rev-412",
            "source_kind": "gitlab",
            "project_key": "billing-api",
            "urgency": "normal",
            "title": "billing-api !412: изменился контракт /v1/invoices",
            "summary": "Поменялось enum-значение status в ответе API. Проверь обратную совместимость с фронтом.",
            "why_now": "Новый MR к релизной ветке",
            "evidence_links": [
                {
                    "label": "MR !412",
                    "url": "https://git.example/team/billing-api/-/merge_requests/412",
                }
            ],
            "actions": [
                {
                    "kind": "open_url",
                    "label": "Открыть MR",
                    "url": "https://git.example/team/billing-api/-/merge_requests/412",
                }
            ],
        },
        {
            "dedupe_key": "gitlab:11:88",
            "revision_key": "demo-rev-88",
            "source_kind": "gitlab",
            "project_key": "docs-site",
            "urgency": "silent_status",
            "title": "docs-site !88: можно не отвлекаться",
            "summary": "Обновлены только markdown-файлы, рисков продакшена нет.",
            "why_now": "Критичных рисков не нашлось",
        },
    )


async def _ui_rpc(
    ws: WsClient, rpc_id: str, op: str, payload: JsonObject
) -> JsonObject:
    await ws.send_text(json.dumps({"rpc_id": rpc_id, "op": op, "input": payload}))
    deadline = asyncio.get_running_loop().time() + 5.0
    while True:
        remaining = deadline - asyncio.get_running_loop().time()
        if remaining <= 0:
            raise TimeoutError(f"UI RPC {op} timed out")
        event = await ws.receive(timeout=remaining)
        if not isinstance(event, Message):
            raise RuntimeError(f"Unexpected WebSocket frame for {op}: {event!r}")
        data = json.loads(event.data)
        if data.get("rpc_id") != rpc_id:
            continue
        if not data.get("ok"):
            raise RuntimeError(f"UI RPC {op} failed: {data}")
        return data


async def _run_demo(*, port: int, smoke: bool, runtime_dir: Path | None) -> JsonObject:
    cert_file, key_file = create_ephemeral_tls_pair()
    temp_dir: Path | None = None
    if runtime_dir is None:
        temp_dir = Path(tempfile.mkdtemp(prefix="serafima-demo-")).resolve()
        work_dir = temp_dir
    else:
        runtime_dir.mkdir(parents=True, exist_ok=True)
        work_dir = runtime_dir.resolve()

    conn_dir = ensure_protected_dir(str(work_dir / "gitlab-conn"))
    assert conn_dir is not None
    host_data_dir = work_dir / "host-data"
    tray_data_dir = work_dir / "tray-data"
    tray_data_dir.mkdir(exist_ok=True)
    token_file = work_dir / "tray-token"
    token_file.write_text(DEFAULT_TOKEN, encoding="utf-8")

    os.environ["SERAFIMA_DEMO_SERVER_ID"] = "personal-demo"
    os.environ["SERAFIMA_DEMO_BEARER"] = DEFAULT_TOKEN
    os.environ["SERAFIMA_DEMO_CERT"] = str(cert_file)
    os.environ["SERAFIMA_DEMO_KEY"] = str(key_file)
    os.environ["SERAFIMA_DEMO_GITLAB_CONN"] = str(conn_dir)

    stub_server: asyncio.AbstractServer | None = None
    external_url = (
        ""
        if smoke
        else (
            os.environ.get("SERAFIMA_MODEL_ENDPOINT_URL", "").strip()
            or os.environ.get("SERAFIMA_MODEL_BASE_URL", "").strip()
        )
    )
    if external_url:
        endpoint_url = external_url
        model_alias = (
            os.environ.get("SERAFIMA_MODEL_NAME", "").strip()
            or os.environ.get("SERAFIMA_MODEL_ALIAS", "").strip()
            or "local-model"
        )
        os.environ.setdefault(
            "SERAFIMA_DEMO_MODEL_KEY",
            os.environ.get("SERAFIMA_MODEL_API_KEY", "demo"),
        )
    else:
        stub_server, endpoint_url = await _start_local_model_stub()
        model_alias = "demo-local"
        os.environ["SERAFIMA_DEMO_MODEL_KEY"] = "local-demo-key"

    model_config: JsonObject = {
        "endpoint_url": endpoint_url,
        "model_alias": model_alias,
        "credential_env": "SERAFIMA_DEMO_MODEL_KEY",
        "ca_file": None,
        "connect_timeout_seconds": 5.0,
        "read_idle_timeout_seconds": 30.0,
        "request_deadline_seconds": 60.0,
        "max_concurrent_requests": 4,
        "max_request_bytes": 512000,
        "max_response_bytes": 512000,
    }

    raw_engine = (
        os.environ.get("SERAFIMA_AGENT_ENGINE", "langgraph").strip().lower()
        or "langgraph"
    )
    agent_engine: Literal["basic", "langgraph"]
    if raw_engine == "basic":
        agent_engine = "basic"
    elif raw_engine == "langgraph":
        agent_engine = "langgraph"
    else:
        raise ValueError(f"Unsupported SERAFIMA_AGENT_ENGINE: {raw_engine!r}")

    raw_profile = build_personal_assistant_profile(
        model=Provider(
            "serafima-model-openai-compat",
            "serafima_model_openai_compat.plugin:create",
            model_config,
        ),
        agent_engine=agent_engine,
        gitlab_config={"connection_dir_env": "SERAFIMA_DEMO_GITLAB_CONN"},
        gateway_config=_demo_gateway_config(port),
        company_context_config={"knowledge_dir": str(KNOWLEDGE_DIR)},
    )
    profile = build_profile(raw_profile)
    runtime = Runtime(profile=profile, data_dir=host_data_dir)
    await runtime.start()
    try:
        _, _, gw_status, gw_err = await runtime.invoke_root(
            "gateway", "ui.gateway.status.v0", {}
        )
        if gw_err is not None:
            raise RuntimeError(f"gateway status failed: {gw_err}")
        listen_port = int(gw_status["port"])

        _, _, _, rule_error = await runtime.invoke_root(
            "company_context",
            "context.rules.upsert.v1",
            {
                "request_id": "demo-rule-online-migrations-v1",
                "rule_id": "demo-online-migrations",
                "scope_kind": "project",
                "project_key": "sample-web",
                "text": "Для миграций sample-web проверяй риск блокировки ACCESS EXCLUSIVE.",
                "enabled": True,
            },
        )
        if rule_error is not None:
            raise RuntimeError(f"Could not seed demo rule: {rule_error}")

        for card in _demo_suggestions():
            _, _, _, err = await runtime.invoke_root(
                "suggestions", "suggestions.publish.v1", card
            )
            if err is not None:
                raise RuntimeError(f"seed card failed: {err}")

        tray_config_path = work_dir / "tray-config.json"
        tray_config = {
            "server_id": "personal-demo",
            "url": f"wss://127.0.0.1:{listen_port}{UI_WS_PATH}",
            "fingerprint": _cert_fingerprint_hex(cert_file),
            "token_file": str(token_file),
            "data_dir": str(tray_data_dir),
            "product_profile_id": "personal-assistant",
        }
        tray_config_path.write_text(
            json.dumps(tray_config, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        if not smoke:
            print("Personal Serafima demo Host is running.")
            print(f"Knowledge dir: {KNOWLEDGE_DIR}")
            print(f"Gateway URL:   wss://127.0.0.1:{listen_port}{UI_WS_PATH}")
            print(
                f"Tray launch:   cd {REPO_ROOT / 'desktop'} && cargo run --bin serafima-tray -- --config {tray_config_path}"
            )
            print("Press Ctrl+C to stop.")
            stop_event = asyncio.Event()
            install_shutdown_handlers(asyncio.get_running_loop(), stop_event.set)
            await stop_event.wait()
            return {"mode": "interactive", "port": listen_port}

        ui_ws = await ws_connect(
            listen_port,
            token=DEFAULT_TOKEN,
            subprotocols=(UI_PROTOCOL,),
            ca_file=str(cert_file),
            target=UI_WS_PATH,
        )
        if not ui_ws.accepted:
            raise RuntimeError(f"UI WS failed: {ui_ws.detail}")
        try:
            await ui_ws.receive(timeout=5.0)
            cat_resp = await _ui_rpc(ui_ws, "demo-cat", "catalog.get", {})
            catalog = cat_resp["result"]
            host_epoch = catalog["host_epoch"]
            catalog_rev = catalog["catalog_revision"]

            feed_resp = await _ui_rpc(
                ui_ws,
                "demo-feed",
                "catalog.query",
                {
                    "request_id": "q-demo-feed",
                    "host_epoch": host_epoch,
                    "catalog_revision": catalog_rev,
                    "instance_id": "suggestions",
                    "query_id": "feed",
                    "input": {},
                },
            )
            feed = feed_resp["result"]["result"]
            if feed["presence_state"] != "attention" or len(feed["cards"]) != 2:
                raise RuntimeError(f"Unexpected demo feed: {feed}")

            _, _, ctx_out, ctx_err = await runtime.invoke_root(
                "company_context",
                "context.resolve.v1",
                {
                    "scope": {
                        "project_key": "sample-web",
                        "task_kind": "mr_review",
                    },
                    "max_chars": 4000,
                },
            )
            if ctx_err is not None or not ctx_out["blocks"]:
                raise RuntimeError(
                    f"company_context resolve failed: {ctx_err} {ctx_out}"
                )
            ctx_blob = json.dumps(ctx_out["blocks"], ensure_ascii=False)
            if "ACCESS EXCLUSIVE" not in ctx_blob:
                raise RuntimeError(
                    f"Expected sample-web rule in context blocks: {ctx_out}"
                )
        finally:
            await ui_ws.close()

        text_ws = await ws_connect(
            listen_port,
            token=DEFAULT_TOKEN,
            subprotocols=(TEXT_PROTOCOL,),
            ca_file=str(cert_file),
            target=TEXT_WS_PATH,
        )
        if not text_ws.accepted:
            raise RuntimeError(f"Text WS failed: {text_ws.detail}")
        try:
            await text_ws.receive(timeout=5.0)
            await text_ws.send_text(
                json.dumps(
                    {
                        "request_id": "demo-submit-1",
                        "op": "submit",
                        "conversation_id": "default",
                        "input_id": "demo-in-1",
                        "text": "Что важно по sample-web?",
                        "mode": "queued",
                    }
                )
            )
            sub_ev = await text_ws.receive(timeout=5.0)
            assert isinstance(sub_ev, Message)
            sub_res = json.loads(sub_ev.data)
            if not sub_res.get("ok"):
                raise RuntimeError(f"text submit failed: {sub_res}")
            turn_id = sub_res["result"]["turn_id"]

            turn_state = None
            for step in range(100):
                await text_ws.send_text(
                    json.dumps(
                        {
                            "request_id": f"demo-get-{step}",
                            "op": "get",
                            "conversation_id": "default",
                            "turn_id": turn_id,
                        }
                    )
                )
                get_ev = await text_ws.receive(timeout=5.0)
                assert isinstance(get_ev, Message)
                get_res = json.loads(get_ev.data)
                turn_state = get_res["result"]
                if turn_state["state"] in {"answered", "failed", "cancelled"}:
                    break
                await asyncio.sleep(0.05)

            if not turn_state or turn_state["state"] != "answered":
                raise RuntimeError(f"Unexpected turn state: {turn_state}")
            reply_text = (turn_state.get("reply") or {}).get("text") or ""
            if "Личные ответы Сима даёт коротко и по фактам" not in reply_text:
                raise RuntimeError(
                    f"Knowledge rule not propagated to assistant reply: {reply_text!r}"
                )
        finally:
            await text_ws.close()

        return {
            "ok": True,
            "port": listen_port,
            "presence_state": feed["presence_state"],
            "visible_cards": len(feed["cards"]),
            "context_blocks": len(ctx_out["blocks"]),
            "reply_verified": True,
        }
    finally:
        await runtime.stop()
        if stub_server is not None:
            stub_server.close()
            await stub_server.wait_closed()
        if temp_dir is not None:
            shutil.rmtree(temp_dir, ignore_errors=True)


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Personal Serafima demo runner")
    parser.add_argument(
        "--port", type=int, default=0, help="WSS gateway port (0 = random)"
    )
    parser.add_argument(
        "--runtime-dir",
        type=Path,
        default=None,
        help="Persistent directory for demo config/data (default: temporary dir)",
    )
    parser.add_argument(
        "--smoke",
        action="store_true",
        help="Run automated end-to-end verification and exit cleanly",
    )
    args = parser.parse_args()
    summary = asyncio.run(
        _run_demo(port=args.port, smoke=args.smoke, runtime_dir=args.runtime_dir)
    )
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
