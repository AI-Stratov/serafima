"""End-to-end Host/WSS tests for Sentry, Mail/Calendar, and Telegram work sources."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest
from serafima_plugin_sdk.credential_v2 import CredentialDescriptor
from wsproto.events import Message

from composition._types import Provider
from composition.personal_assistant import build_personal_assistant_profile
from pa_ws_helpers import pa_gateway_config, ui_rpc as _ui_rpc
from sc_common import SC_DISTRIBUTION
from text_common import BEARER_TOKEN, CERT_FILE, ws_connect
from ws_client import UI_PROTOCOL, UI_WS_PATH


def _gateway_config() -> dict[str, Any]:
    return pa_gateway_config("SERAFIMA_PERSONAL_WORK_SOURCES_WSS_ID")


async def _start_sentry_stub() -> (
    tuple[asyncio.AbstractServer, str, list[dict[str, Any]]]
):
    put_calls: list[dict[str, Any]] = []
    issue_doc: dict[str, Any] = {
        "id": "101",
        "shortId": "API-101",
        "title": "ZeroDivisionError: division by zero",
        "culprit": "api.views.checkout",
        "permalink": "https://sentry.example.invalid/organizations/acme/issues/101/",
        "level": "fatal",
        "status": "unresolved",
        "substatus": "new",
        "isUnhandled": True,
        "count": "42",
        "userCount": 12,
        "firstSeen": "2026-11-28T09:00:00Z",
        "lastSeen": "2026-11-28T10:00:00Z",
        "project": {"id": "1", "slug": "api", "name": "API"},
        "metadata": {"type": "ZeroDivisionError", "value": "division by zero"},
    }

    async def handle(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            header_bytes = await reader.readuntil(b"\r\n\r\n")
            lines = header_bytes.decode("utf-8", errors="replace").splitlines()
            method, target, _ = lines[0].split(" ", 2)
            content_len = 0
            for line in lines[1:]:
                if ":" in line:
                    k, v = line.split(":", 1)
                    if k.strip().lower() == "content-length":
                        content_len = int(v.strip())
            raw_body = await reader.readexactly(content_len) if content_len > 0 else b""
            path = urlsplit(target).path

            if method == "GET" and path == "/api/0/":
                body = json.dumps(
                    {
                        "version": "24.1.0",
                        "user": {"name": "Dev User", "email": "dev@example.invalid"},
                        "auth": {
                            "scopes": ["event:read", "event:write", "project:read"]
                        },
                    },
                    ensure_ascii=False,
                ).encode("utf-8")
            elif method == "GET" and path == "/api/0/organizations/acme/issues/":
                body = json.dumps([issue_doc], ensure_ascii=False).encode("utf-8")
            elif method == "GET" and path == "/api/0/issues/101/":
                body = json.dumps(issue_doc, ensure_ascii=False).encode("utf-8")
            elif method == "PUT" and path == "/api/0/issues/101/":
                parsed_req = json.loads(raw_body.decode("utf-8"))
                put_calls.append(parsed_req)
                updated = {**issue_doc, **parsed_req}
                body = json.dumps(updated, ensure_ascii=False).encode("utf-8")
            else:
                writer.write(
                    b"HTTP/1.1 404 Not Found\r\n"
                    b"Content-Length: 2\r\n"
                    b"Connection: close\r\n\r\n{}"
                )
                await writer.drain()
                return

            writer.write(
                b"HTTP/1.1 200 OK\r\n"
                b"Content-Type: application/json; charset=utf-8\r\n"
                + f"Content-Length: {len(body)}\r\n".encode("ascii")
                + b"Connection: close\r\n\r\n"
                + body
            )
            await writer.drain()
        except Exception:
            pass
        finally:
            writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    return server, f"http://127.0.0.1:{port}", put_calls


@pytest.mark.asyncio
async def test_personal_assistant_work_sources_over_wss(
    tmp_path: Path, host_env, gateway_secrets, monkeypatch
) -> None:
    sentry_conn = tmp_path / "sentry-conn"
    sentry_conn.mkdir(mode=0o700)
    mail_cal_conn = tmp_path / "mail-calendar-conn"
    mail_cal_conn.mkdir(mode=0o700)
    telegram_conn = tmp_path / "telegram-conn"
    telegram_conn.mkdir(mode=0o700)
    knowledge_dir = tmp_path / "knowledge"
    (knowledge_dir / "company").mkdir(parents=True)
    (knowledge_dir / "company" / "rules.md").write_text(
        "Всегда проверяй права токена перед изменением issue.", encoding="utf-8"
    )

    sentry_server, sentry_url, sentry_puts = await _start_sentry_stub()
    try:
        monkeypatch.setenv("SERAFIMA_PERSONAL_WORK_SOURCES_WSS_ID", "pa-work-sources")
        monkeypatch.setenv("SERAFIMA_SENTRY_CONN_DIR", str(sentry_conn))
        monkeypatch.setenv("SERAFIMA_MAIL_CALENDAR_CONN_DIR", str(mail_cal_conn))
        monkeypatch.setenv("SERAFIMA_TELEGRAM_CONN_DIR", str(telegram_conn))

        raw_profile = build_personal_assistant_profile(
            model=Provider(SC_DISTRIBUTION, "sc_echo_model:create", {}),
            gateway_config=_gateway_config(),
            company_context_config={"knowledge_dir": str(knowledge_dir)},
            sentry_config={"connection_dir_env": "SERAFIMA_SENTRY_CONN_DIR"},
            mail_calendar_config={
                "connection_dir_env": "SERAFIMA_MAIL_CALENDAR_CONN_DIR"
            },
            telegram_config={"connection_dir_env": "SERAFIMA_TELEGRAM_CONN_DIR"},
        )
        profile = host_env.profile_module.build_profile(raw_profile)
        assert profile.failure_areas is not None
        assert profile.failure_areas.primary_area_id == "core"
        areas = {area.area_id: area for area in profile.failure_areas.areas}
        assert set(areas) == {"core", "sentry", "mail_calendar", "telegram"}
        for isolated_id in ("sentry", "mail_calendar", "telegram"):
            assert isolated_id not in areas["core"].instance_ids
            assert areas[isolated_id].instance_ids == (isolated_id,)

        runtime = host_env.runtime_module.Runtime(
            profile=profile, data_dir=tmp_path / "host-data"
        )
        await runtime.start()
        try:
            _, _, tools_list, list_err = await runtime.invoke_root(
                "tools_router", "tools.list.v2", {"invocation_context": {}}
            )
            assert list_err is None, list_err
            tool_names = {row["name"] for row in tools_list["tools"]}
            expected_read_tools = {
                "sentry_issues_list",
                "sentry_issue_get",
                "sentry_event_latest",
                "calendar_events_list",
                "mail_search",
                "mail_read",
                "telegram_chat_digest",
                "telegram_search",
            }
            assert expected_read_tools <= tool_names
            assert "sentry.issue.update.v1" not in tool_names
            assert "sentry_issue_update" not in tool_names
            assert "update_issue" not in tool_names
            for name in tool_names:
                lowered = name.lower()
                assert not any(
                    verb in lowered
                    for verb in ("update", "write", "send", "delete", "edit", "post")
                ), f"Unexpected mutating tool in assistant tool list: {name}"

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
                assert isinstance(hello_ev, Message), hello_ev
                hello = json.loads(hello_ev.data)
                features = set(hello["features"])

                sentry_sha = CredentialDescriptor(
                    "sentry", "sentry.token", 16_384, ("replace", "remove")
                ).sha256
                mail_cal_sha = CredentialDescriptor(
                    "mail_calendar",
                    "mail_calendar.secret",
                    16_384,
                    ("replace", "remove"),
                ).sha256
                telegram_sha = CredentialDescriptor(
                    "telegram", "telegram.session", 16_384, ("replace", "remove")
                ).sha256

                assert f"credential.v2.{sentry_sha}" in features
                assert f"credential.v2.{mail_cal_sha}" in features
                assert f"credential.v2.{telegram_sha}" in features

                cat_resp = await _ui_rpc(ui_ws, "ws-cat", "catalog.get", {})
                assert cat_resp["ok"] is True
                catalog = cat_resp["result"]
                for inst in ("sentry", "mail_calendar", "telegram"):
                    assert inst in catalog["instance_ids"]
                host_epoch = catalog["host_epoch"]
                catalog_rev = catalog["catalog_revision"]

                # --- Sentry: settings, credential.v2 replace, connection_check, Action Gate update_issue ---
                s_conn0 = await _ui_rpc(
                    ui_ws,
                    "s-conn0",
                    "catalog.query",
                    {
                        "request_id": "q-s-conn0",
                        "host_epoch": host_epoch,
                        "catalog_revision": catalog_rev,
                        "instance_id": "sentry",
                        "query_id": "connection",
                        "input": {},
                    },
                )
                assert s_conn0["ok"] is True
                assert s_conn0["result"]["result"]["configured"] is False
                assert s_conn0["result"]["result"]["write_enabled"] is False

                s_set1 = await _ui_rpc(
                    ui_ws,
                    "s-set1",
                    "catalog.command",
                    {
                        "request_id": "cmd-s-set1",
                        "host_epoch": host_epoch,
                        "catalog_revision": catalog_rev,
                        "instance_id": "sentry",
                        "command_id": "update_settings",
                        "expected_resource_revision": "s1",
                        "input": {
                            "base_url": sentry_url,
                            "organization": "acme",
                            "projects": ["api"],
                            "poll_interval_seconds": 0,
                            "write_enabled": False,
                        },
                    },
                )
                assert s_set1["ok"] is True
                assert s_set1["result"]["result"]["resource_revision"] == "s2"

                s_tok = await _ui_rpc(
                    ui_ws,
                    "s-tok-rep",
                    "credentials.mutate.v2",
                    {
                        "instance_id": "sentry",
                        "capability_sha256": sentry_sha,
                        "request_id": "11111111-1111-4111-8111-111111111101",
                        "expected_revision": "n1",
                        "operation": "replace",
                        "secret": "sntryu_test_token_123",
                    },
                )
                assert s_tok["ok"] is True
                assert s_tok["result"]["configured"] is True
                assert s_tok["result"]["resource_revision"] == "n2"

                s_chk = await _ui_rpc(
                    ui_ws,
                    "s-chk",
                    "catalog.query",
                    {
                        "request_id": "q-s-chk",
                        "host_epoch": host_epoch,
                        "catalog_revision": catalog_rev,
                        "instance_id": "sentry",
                        "query_id": "connection_check",
                        "input": {},
                    },
                )
                assert s_chk["ok"] is True
                chk_data = s_chk["result"]["result"]
                assert chk_data["ok"] is True
                assert chk_data["scopes_known"] is True
                assert chk_data["has_event_write"] is True
                assert chk_data["write_enabled"] is False
                assert chk_data["write_ready"] is False

                s_status = await _ui_rpc(
                    ui_ws,
                    "s-stat",
                    "catalog.query",
                    {
                        "request_id": "q-s-stat",
                        "host_epoch": host_epoch,
                        "catalog_revision": catalog_rev,
                        "instance_id": "sentry",
                        "query_id": "status",
                        "input": {},
                    },
                )
                assert s_status["ok"] is True
                assert s_status["result"]["result"]["organization"] == "acme"

                # update_issue must fail while write_enabled is False
                s_upd_blocked = await _ui_rpc(
                    ui_ws,
                    "s-upd-blocked",
                    "catalog.command",
                    {
                        "request_id": "cmd-s-upd-blocked",
                        "host_epoch": host_epoch,
                        "catalog_revision": catalog_rev,
                        "instance_id": "sentry",
                        "command_id": "update_issue",
                        "expected_resource_revision": "none",
                        "input": {
                            "operation": "preview",
                            "issue_id": "101",
                            "status": "resolved",
                        },
                    },
                )
                assert s_upd_blocked["ok"] is True
                assert (
                    s_upd_blocked["result"]["error"]["code"] == "sentry_write_disabled"
                ), s_upd_blocked

                # Enable write_enabled and run Action Gate preview -> confirm via ui_catalog
                s_set2 = await _ui_rpc(
                    ui_ws,
                    "s-set2",
                    "catalog.command",
                    {
                        "request_id": "cmd-s-set2",
                        "host_epoch": host_epoch,
                        "catalog_revision": catalog_rev,
                        "instance_id": "sentry",
                        "command_id": "update_settings",
                        "expected_resource_revision": "s2",
                        "input": {
                            "base_url": sentry_url,
                            "organization": "acme",
                            "projects": ["api"],
                            "poll_interval_seconds": 0,
                            "write_enabled": True,
                        },
                    },
                )
                assert s_set2["ok"] is True
                assert s_set2["result"]["result"]["resource_revision"] == "s3"

                s_prev = await _ui_rpc(
                    ui_ws,
                    "s-upd-prev",
                    "catalog.command",
                    {
                        "request_id": "cmd-s-upd-prev",
                        "host_epoch": host_epoch,
                        "catalog_revision": catalog_rev,
                        "instance_id": "sentry",
                        "command_id": "update_issue",
                        "expected_resource_revision": "none",
                        "input": {
                            "operation": "preview",
                            "issue_id": "101",
                            "status": "resolved",
                        },
                    },
                )
                assert s_prev["ok"] is True, s_prev
                prev_res = s_prev["result"]["result"]
                assert prev_res["executed"] is False
                assert prev_res["status"] in {"preview", "escalated"}
                preview_token = prev_res["draft"]["preview_token"]
                content_hash = prev_res["draft"]["content_hash"]
                assert isinstance(preview_token, str) and preview_token
                assert isinstance(content_hash, str) and len(content_hash) == 64
                assert sentry_puts == []

                s_conf = await _ui_rpc(
                    ui_ws,
                    "s-upd-conf",
                    "catalog.command",
                    {
                        "request_id": "cmd-s-upd-conf",
                        "host_epoch": host_epoch,
                        "catalog_revision": catalog_rev,
                        "instance_id": "sentry",
                        "command_id": "update_issue",
                        "expected_resource_revision": "none",
                        "input": {
                            "operation": "confirm",
                            "issue_id": "101",
                            "preview_token": preview_token,
                            "content_hash": content_hash,
                        },
                    },
                )
                assert s_conf["ok"] is True, s_conf
                conf_res = s_conf["result"]["result"]
                assert conf_res["executed"] is True
                assert conf_res["status"] == "executed"
                assert sentry_puts == [{"status": "resolved"}]

                s_tok_rm = await _ui_rpc(
                    ui_ws,
                    "s-tok-rm",
                    "credentials.mutate.v2",
                    {
                        "instance_id": "sentry",
                        "capability_sha256": sentry_sha,
                        "request_id": "11111111-1111-4111-8111-111111111102",
                        "expected_revision": "n2",
                        "operation": "remove",
                        "secret": None,
                    },
                )
                assert s_tok_rm["ok"] is True
                assert s_tok_rm["result"]["configured"] is False

                # --- Mail & Calendar: connection, update_settings, status, credential.v2 replace/remove ---
                mc_conn0 = await _ui_rpc(
                    ui_ws,
                    "mc-conn0",
                    "catalog.query",
                    {
                        "request_id": "q-mc-conn0",
                        "host_epoch": host_epoch,
                        "catalog_revision": catalog_rev,
                        "instance_id": "mail_calendar",
                        "query_id": "connection",
                        "input": {},
                    },
                )
                assert mc_conn0["ok"] is True
                assert mc_conn0["result"]["result"]["caldav_enabled"] is True
                assert mc_conn0["result"]["result"]["imap_enabled"] is False

                mc_set = await _ui_rpc(
                    ui_ws,
                    "mc-set",
                    "catalog.command",
                    {
                        "request_id": "cmd-mc-set1",
                        "host_epoch": host_epoch,
                        "catalog_revision": catalog_rev,
                        "instance_id": "mail_calendar",
                        "command_id": "update_settings",
                        "expected_resource_revision": "s1",
                        "input": {
                            "caldav_enabled": True,
                            "caldav_url": "https://cal.example.invalid/dav",
                            "caldav_username": "alice",
                            "imap_enabled": False,
                            "meeting_lead_minutes": 20,
                            "poll_interval_seconds": 0,
                        },
                    },
                )
                assert mc_set["ok"] is True
                assert mc_set["result"]["result"]["resource_revision"] == "s2"

                mc_sec = await _ui_rpc(
                    ui_ws,
                    "mc-sec-rep",
                    "credentials.mutate.v2",
                    {
                        "instance_id": "mail_calendar",
                        "capability_sha256": mail_cal_sha,
                        "request_id": "22222222-2222-4222-8222-222222222201",
                        "expected_revision": "m1",
                        "operation": "replace",
                        "secret": "caldav-app-password",
                    },
                )
                assert mc_sec["ok"] is True
                assert mc_sec["result"]["configured"] is True
                assert mc_sec["result"]["resource_revision"] == "m2"

                mc_stat = await _ui_rpc(
                    ui_ws,
                    "mc-stat",
                    "catalog.query",
                    {
                        "request_id": "q-mc-stat",
                        "host_epoch": host_epoch,
                        "catalog_revision": catalog_rev,
                        "instance_id": "mail_calendar",
                        "query_id": "status",
                        "input": {},
                    },
                )
                assert mc_stat["ok"] is True
                assert mc_stat["result"]["result"]["caldav_enabled"] is True
                assert mc_stat["result"]["result"]["imap_enabled"] is False

                mc_sec_rm = await _ui_rpc(
                    ui_ws,
                    "mc-sec-rm",
                    "credentials.mutate.v2",
                    {
                        "instance_id": "mail_calendar",
                        "capability_sha256": mail_cal_sha,
                        "request_id": "22222222-2222-4222-8222-222222222202",
                        "expected_revision": "m2",
                        "operation": "remove",
                        "secret": None,
                    },
                )
                assert mc_sec_rm["ok"] is True
                assert mc_sec_rm["result"]["configured"] is False

                # --- Telegram: connection, update_settings, status, credential.v2 replace/remove ---
                tg_conn0 = await _ui_rpc(
                    ui_ws,
                    "tg-conn0",
                    "catalog.query",
                    {
                        "request_id": "q-tg-conn0",
                        "host_epoch": host_epoch,
                        "catalog_revision": catalog_rev,
                        "instance_id": "telegram",
                        "query_id": "connection",
                        "input": {},
                    },
                )
                assert tg_conn0["ok"] is True
                assert tg_conn0["result"]["result"]["read_only"] is True
                assert tg_conn0["result"]["result"]["allowed_chats"] == []

                tg_set = await _ui_rpc(
                    ui_ws,
                    "tg-set",
                    "catalog.command",
                    {
                        "request_id": "cmd-tg-set1",
                        "host_epoch": host_epoch,
                        "catalog_revision": catalog_rev,
                        "instance_id": "telegram",
                        "command_id": "update_settings",
                        "expected_resource_revision": "s1",
                        "input": {
                            "api_id": 123456,
                            "session_backend": "sqlite",
                            "session_name": "serafima_readonly",
                            "poll_interval_seconds": 0,
                            "mention_handles": ["@alice"],
                            "allowed_chats": [
                                {
                                    "chat_id": "-1001234567890",
                                    "title": "Team Ops",
                                    "mode": "urgent",
                                },
                                {
                                    "chat_id": "@devnews",
                                    "mode": "digest",
                                },
                            ],
                        },
                    },
                )
                assert tg_set["ok"] is True
                assert tg_set["result"]["result"]["resource_revision"] == "s2"
                assert len(tg_set["result"]["result"]["allowed_chats"]) == 2

                tg_sec = await _ui_rpc(
                    ui_ws,
                    "tg-sec-rep",
                    "credentials.mutate.v2",
                    {
                        "instance_id": "telegram",
                        "capability_sha256": telegram_sha,
                        "request_id": "33333333-3333-4333-8333-333333333301",
                        "expected_revision": "t1",
                        "operation": "replace",
                        "secret": json.dumps(
                            {
                                "api_hash": "0123456789abcdef0123456789abcdef",
                                "session_string": "1BVtsOHwfakeSessionString",
                            }
                        ),
                    },
                )
                assert tg_sec["ok"] is True
                assert tg_sec["result"]["configured"] is True
                assert tg_sec["result"]["resource_revision"] == "t2"

                tg_stat = await _ui_rpc(
                    ui_ws,
                    "tg-stat",
                    "catalog.query",
                    {
                        "request_id": "q-tg-stat",
                        "host_epoch": host_epoch,
                        "catalog_revision": catalog_rev,
                        "instance_id": "telegram",
                        "query_id": "status",
                        "input": {},
                    },
                )
                assert tg_stat["ok"] is True
                assert tg_stat["result"]["result"]["read_only"] is True
                assert tg_stat["result"]["result"]["allowed_chat_count"] == 2

                tg_sec_rm = await _ui_rpc(
                    ui_ws,
                    "tg-sec-rm",
                    "credentials.mutate.v2",
                    {
                        "instance_id": "telegram",
                        "capability_sha256": telegram_sha,
                        "request_id": "33333333-3333-4333-8333-333333333302",
                        "expected_revision": "t2",
                        "operation": "remove",
                        "secret": None,
                    },
                )
                assert tg_sec_rm["ok"] is True
                assert tg_sec_rm["result"]["configured"] is False
            finally:
                await ui_ws.close()
        finally:
            await runtime.stop()
    finally:
        sentry_server.close()
        await sentry_server.wait_closed()
