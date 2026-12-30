"""End-to-end TLS WSS test for personal_assistant (/ui/v1/ws and /text/v1/ws)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from wsproto.events import Message

from composition._types import Provider
from composition.personal_assistant import build_personal_assistant_profile
from pa_ws_helpers import pa_gateway_config, ui_rpc as _ui_rpc
from sc_common import SC_DISTRIBUTION
from text_common import (
    BEARER_TOKEN,
    CERT_FILE,
    ws_connect,
)
from ws_client import TEXT_PROTOCOL, TEXT_WS_PATH, UI_PROTOCOL, UI_WS_PATH


def _gateway_config() -> dict:
    return pa_gateway_config("SERAFIMA_PERSONAL_WSS_SERVER_ID")


@pytest.mark.asyncio
async def test_personal_assistant_wss_ui_and_text_channels(
    tmp_path: Path, host_env, gateway_secrets, monkeypatch
) -> None:
    conn_dir = tmp_path / "gitlab-conn"
    conn_dir.mkdir()
    knowledge_dir = tmp_path / "knowledge"
    (knowledge_dir / "company").mkdir(parents=True)
    (knowledge_dir / "company" / "standards.md").write_text(
        "Личные ответы Сима даёт коротко и по фактам.", encoding="utf-8"
    )

    monkeypatch.setenv("SERAFIMA_PERSONAL_WSS_SERVER_ID", "personal-wss-1")
    monkeypatch.setenv("SERAFIMA_GITLAB_CONN_DIR", str(conn_dir))

    raw_profile = build_personal_assistant_profile(
        model=Provider(SC_DISTRIBUTION, "sc_echo_model:create", {}),
        gitlab_config={"connection_dir_env": "SERAFIMA_GITLAB_CONN_DIR"},
        gateway_config=_gateway_config(),
        company_context_config={"knowledge_dir": str(knowledge_dir)},
    )
    profile = host_env.profile_module.build_profile(raw_profile)
    runtime = host_env.runtime_module.Runtime(
        profile=profile, data_dir=tmp_path / "host-data"
    )
    await runtime.start()
    try:
        _, _, gw_status, gw_err = await runtime.invoke_root(
            "gateway", "ui.gateway.status.v0", {}
        )
        assert gw_err is None, gw_err
        port = gw_status["port"]
        assert isinstance(port, int) and port > 0

        ui_ws = await ws_connect(
            port,
            token=BEARER_TOKEN,
            subprotocols=(UI_PROTOCOL,),
            ca_file=str(CERT_FILE),
            target=UI_WS_PATH,
        )
        assert ui_ws.accepted, ui_ws.detail
        try:
            hello_ev = await ui_ws.receive(timeout=5.0)
            assert isinstance(hello_ev, Message)
            hello = json.loads(hello_ev.data)
            assert hello["server_id"] == "personal-wss-1"
            assert "catalog.v1" in hello["features"]

            cat_resp = await _ui_rpc(ui_ws, "r-cat", "catalog.get", {})
            assert cat_resp["ok"] is True
            catalog = cat_resp["result"]
            assert set(catalog["instance_ids"]) == {
                "agent",
                "suggestions",
                "company_context",
                "gitlab",
                "memory_ledger",
                "memory_engine",
            }
            host_epoch = catalog["host_epoch"]
            catalog_rev = catalog["catalog_revision"]

            idle_resp = await _ui_rpc(
                ui_ws,
                "r-idle",
                "catalog.query",
                {
                    "request_id": "q-idle",
                    "host_epoch": host_epoch,
                    "catalog_revision": catalog_rev,
                    "instance_id": "suggestions",
                    "query_id": "feed",
                    "input": {},
                },
            )
            assert idle_resp["ok"] is True
            assert idle_resp["result"]["result"]["presence_state"] == "idle"

            _, _, pub, pub_err = await runtime.invoke_root(
                "suggestions",
                "suggestions.publish.v1",
                {
                    "dedupe_key": "gitlab:17:901",
                    "revision_key": "rev-1",
                    "source_kind": "gitlab",
                    "project_key": "sample-web",
                    "urgency": "urgent",
                    "title": "sample-web !901: проверь миграцию",
                    "summary": "Подтверждён риск блокировки таблицы.",
                    "why_now": "Новый MR !901",
                },
            )
            assert pub_err is None, pub_err
            card_id = pub["card"]["suggestion_id"]

            attn_resp = await _ui_rpc(
                ui_ws,
                "r-attn",
                "catalog.query",
                {
                    "request_id": "q-attn",
                    "host_epoch": host_epoch,
                    "catalog_revision": catalog_rev,
                    "instance_id": "suggestions",
                    "query_id": "feed",
                    "input": {},
                },
            )
            assert attn_resp["result"]["result"]["presence_state"] == "attention"
            assert attn_resp["result"]["result"]["cards"][0]["suggestion_id"] == card_id

            fb_resp = await _ui_rpc(
                ui_ws,
                "r-fb",
                "catalog.command",
                {
                    "request_id": "cmd-fb",
                    "host_epoch": host_epoch,
                    "catalog_revision": catalog_rev,
                    "instance_id": "suggestions",
                    "command_id": "feedback",
                    "expected_resource_revision": "none",
                    "input": {
                        "suggestion_id": card_id,
                        "verdict": "noise",
                        "note": "Игнорируй стиль импортов в тестах.",
                    },
                },
            )
            assert fb_resp["ok"] is True
            rule_id = fb_resp["result"]["result"]["feedback"]["rule_candidate_id"]

            rules_resp = await _ui_rpc(
                ui_ws,
                "r-rules",
                "catalog.query",
                {
                    "request_id": "q-rules",
                    "host_epoch": host_epoch,
                    "catalog_revision": catalog_rev,
                    "instance_id": "company_context",
                    "query_id": "rules_list",
                    "input": {"include_disabled": True},
                },
            )
            rules_by_id = {
                row["rule_id"]: row for row in rules_resp["result"]["result"]["rules"]
            }
            assert rules_by_id[rule_id]["enabled"] is False

            toggle_resp = await _ui_rpc(
                ui_ws,
                "r-tog",
                "catalog.command",
                {
                    "request_id": "cmd-tog",
                    "host_epoch": host_epoch,
                    "catalog_revision": catalog_rev,
                    "instance_id": "company_context",
                    "command_id": "rule_toggle",
                    "expected_resource_revision": "none",
                    "input": {"rule_id": rule_id, "enabled": True},
                },
            )
            assert toggle_resp["result"]["result"]["rule"]["enabled"] is True
        finally:
            await ui_ws.close()

        text_ws = await ws_connect(
            port,
            token=BEARER_TOKEN,
            subprotocols=(TEXT_PROTOCOL,),
            ca_file=str(CERT_FILE),
            target=TEXT_WS_PATH,
        )
        assert text_ws.accepted, text_ws.detail
        try:
            text_hello_ev = await text_ws.receive(timeout=5.0)
            assert isinstance(text_hello_ev, Message)
            text_hello = json.loads(text_hello_ev.data)
            assert text_hello["default_conversation_id"] == "default"

            await text_ws.send_text(
                json.dumps(
                    {
                        "request_id": "txt-sub-1",
                        "op": "submit",
                        "conversation_id": "default",
                        "input_id": "wss-in-1",
                        "text": "Дай коротко статус по фактам",
                        "mode": "queued",
                    }
                )
            )
            sub_ev = await text_ws.receive(timeout=5.0)
            assert isinstance(sub_ev, Message)
            sub_res = json.loads(sub_ev.data)
            assert sub_res["ok"] is True, sub_res
            turn_id = sub_res["result"]["turn_id"]

            turn_state = None
            for step in range(100):
                await text_ws.send_text(
                    json.dumps(
                        {
                            "request_id": f"txt-get-{step}",
                            "op": "get",
                            "conversation_id": "default",
                            "turn_id": turn_id,
                        }
                    )
                )
                get_ev = await text_ws.receive(timeout=5.0)
                assert isinstance(get_ev, Message)
                get_res = json.loads(get_ev.data)
                assert get_res["ok"] is True, get_res
                turn_state = get_res["result"]
                if turn_state["state"] in {"answered", "failed", "cancelled"}:
                    break
                await asyncio.sleep(0.05)
            assert (
                turn_state is not None and turn_state["state"] == "answered"
            ), turn_state
            assert "Личные ответы Сима даёт коротко и по фактам." in (
                (turn_state.get("reply") or {}).get("text") or ""
            )
        finally:
            await text_ws.close()
    finally:
        await runtime.stop()
