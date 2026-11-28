"""End-to-end TLS WSS test for beta.2: server-push events, Confluence, managed voice, and confirmed writes."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from composition._types import Provider
from composition.personal_assistant import build_personal_assistant_profile
from pa_ws_helpers import (
    pa_gateway_config,
    recv_until as _recv_until,
    ui_rpc as _ui_rpc,
)
from sc_common import SC_DISTRIBUTION
from text_common import (
    BEARER_TOKEN,
    CERT_FILE,
    ws_connect,
)
from ws_client import UI_PROTOCOL, UI_WS_PATH


def _gateway_config() -> dict:
    return pa_gateway_config("SERAFIMA_E2E2_SERVER_ID")


@pytest.mark.asyncio
async def test_personal_assistant_beta2_push_confluence_voice_and_confirmed_writes(
    tmp_path: Path, host_env, gateway_secrets, monkeypatch
) -> None:
    gitlab_dir = tmp_path / "gitlab-conn"
    jira_dir = tmp_path / "jira-conn"
    conf_dir = tmp_path / "conf-conn"
    voice_dir = tmp_path / "voice-conn"
    for d in (gitlab_dir, jira_dir, conf_dir, voice_dir):
        d.mkdir(mode=0o700)
    knowledge_dir = tmp_path / "knowledge"
    (knowledge_dir / "company").mkdir(parents=True)
    (knowledge_dir / "company" / "rules.md").write_text(
        "Всегда подтверждай внешние действия.", encoding="utf-8"
    )

    monkeypatch.setenv("SERAFIMA_E2E2_SERVER_ID", "personal-e2e-v2")
    monkeypatch.setenv("SERAFIMA_GITLAB_CONN_DIR", str(gitlab_dir))
    monkeypatch.setenv("SERAFIMA_JIRA_CONN_DIR", str(jira_dir))
    monkeypatch.setenv("SERAFIMA_CONFLUENCE_CONN_DIR", str(conf_dir))
    monkeypatch.setenv("SERAFIMA_VOICE_CONN_DIR", str(voice_dir))

    raw_profile = build_personal_assistant_profile(
        model=Provider(SC_DISTRIBUTION, "sc_echo_model:create", {}),
        gitlab_config={"connection_dir_env": "SERAFIMA_GITLAB_CONN_DIR"},
        jira_config={"connection_dir_env": "SERAFIMA_JIRA_CONN_DIR"},
        confluence_config={"connection_dir_env": "SERAFIMA_CONFLUENCE_CONN_DIR"},
        voice_bridge_config={
            "ws_enabled": False,
            "connection_dir_env": "SERAFIMA_VOICE_CONN_DIR",
        },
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
            hello = json.loads(hello_ev.data)
            assert "events.push.v1" in hello["features"]
            cred_features = [
                f for f in hello["features"] if f.startswith("credential.v2.")
            ]
            assert len(cred_features) == 3  # jira, confluence, voice_bridge

            cat_resp = await _ui_rpc(ui_ws, "r-cat", "catalog.get", {})
            assert cat_resp["ok"] is True
            catalog = cat_resp["result"]
            assert {
                "confluence",
                "voice_bridge",
                "jira",
                "gitlab",
                "suggestions",
            } <= set(catalog["instance_ids"])
            host_epoch = catalog["host_epoch"]
            catalog_rev = catalog["catalog_revision"]

            sub_resp = await _ui_rpc(
                ui_ws,
                "r-sub",
                "events.subscribe",
                {"topics": ["suggestions.feed"]},
            )
            assert sub_resp["ok"] is True
            assert sub_resp["result"]["subscribed"] == ["suggestions.feed"]

            # Publishing a suggestion triggers server-push event frame on /ui/v1/ws
            _, _, pub, pub_err = await runtime.invoke_root(
                "suggestions",
                "suggestions.publish.v1",
                {
                    "dedupe_key": "jira:SIG-700",
                    "revision_key": "rev-1",
                    "source_kind": "jira",
                    "urgency": "urgent",
                    "title": "SIG-700: блокер",
                    "summary": "Проверка push-доставки",
                    "why_now": "Блокер",
                },
            )
            assert pub_err is None, pub_err
            pushed = await _recv_until(
                ui_ws,
                lambda f: f.get("type") == "event"
                and f.get("topic") == "suggestions.feed",
            )
            assert pushed["payload"]["presence_state"] == "attention"
            assert pushed["payload"]["cards"][0]["title"] == "SIG-700: блокер"

            # Reconciling closed Jira card triggers another live push -> back to idle
            _, _, rec, rec_err = await runtime.invoke_root(
                "suggestions",
                "suggestions.reconcile_source.v1",
                {"source_kind": "jira", "active_dedupe_keys": []},
            )
            assert rec_err is None, rec_err
            assert rec["closed"] == 1
            pushed_idle = await _recv_until(
                ui_ws,
                lambda f: (
                    f.get("type") == "event"
                    and f.get("topic") == "suggestions.feed"
                    and f["payload"]["presence_state"] == "idle"
                ),
            )
            assert pushed_idle["payload"]["total_open"] == 0

            # Managed Confluence & Voice status + settings updates work over WSS catalog
            conf_upd = await _ui_rpc(
                ui_ws,
                "r-conf",
                "catalog.command",
                {
                    "request_id": "cmd-conf-1",
                    "host_epoch": host_epoch,
                    "catalog_revision": catalog_rev,
                    "instance_id": "confluence",
                    "command_id": "update_settings",
                    "expected_resource_revision": "s1",
                    "input": {
                        "base_url": "https://confluence.example.local",
                        "default_space": "DEV",
                    },
                },
            )
            assert conf_upd["ok"] is True
            assert conf_upd["result"]["result"]["resource_revision"] == "s2"

            voice_upd = await _ui_rpc(
                ui_ws,
                "r-voice",
                "catalog.command",
                {
                    "request_id": "cmd-voice-1",
                    "host_epoch": host_epoch,
                    "catalog_revision": catalog_rev,
                    "instance_id": "voice_bridge",
                    "command_id": "update_settings",
                    "expected_resource_revision": "s1",
                    "input": {
                        "stt_url": "http://127.0.0.1:8791/v1/audio/transcriptions",
                        "ws_enabled": False,
                        "port": 0,
                        "persona_name": "Сима",
                    },
                },
            )
            assert voice_upd["ok"] is True
            assert (
                voice_upd["result"]["result"]["stt_url"]
                == "http://127.0.0.1:8791/v1/audio/transcriptions"
            )

            # Controlled Jira comment command MUST reject confirmed=False
            unconfirmed_cmd = await _ui_rpc(
                ui_ws,
                "r-jira-deny",
                "catalog.command",
                {
                    "request_id": "cmd-jira-deny",
                    "host_epoch": host_epoch,
                    "catalog_revision": catalog_rev,
                    "instance_id": "jira",
                    "command_id": "add_comment",
                    "expected_resource_revision": "none",
                    "input": {
                        "issue_key": "SIG-700",
                        "body": "Тест без подтверждения",
                        "confirmed": False,
                    },
                },
            )
            assert unconfirmed_cmd["ok"] is True
            assert unconfirmed_cmd["result"]["error"]["code"] == "confirmation_required"
        finally:
            await ui_ws.close()
    finally:
        await runtime.stop()
