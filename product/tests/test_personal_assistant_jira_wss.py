"""End-to-end Host test for personal_assistant with Jira Server source."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from urllib.parse import urlsplit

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
from ws_client import UI_PROTOCOL, UI_WS_PATH


def _gateway_config() -> dict:
    return pa_gateway_config("SERAFIMA_PERSONAL_JIRA_WSS_ID")


async def _start_jira_stub() -> tuple[asyncio.AbstractServer, str]:
    issue_doc = {
        "key": "SIG-1692",
        "fields": {
            "project": {"key": "SIG"},
            "summary": "Проверить блокировки миграции таблицы users",
            "status": {"name": "In Progress"},
            "priority": {"name": "Blocker"},
            "issuetype": {"name": "Task"},
            "assignee": {"displayName": "Андрей"},
            "reporter": {"displayName": "Тимлид"},
            "labels": ["blocker"],
            "components": [{"name": "backend"}],
            "updated": "2026-11-27T10:00:00Z",
            "description": "ALTER TABLE нужно делать без длительной блокировки.",
            "comment": {"comments": []},
        },
    }

    async def handle(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            header_bytes = await reader.readuntil(b"\r\n\r\n")
            first_line = header_bytes.decode("utf-8", errors="replace").splitlines()[0]
            target = first_line.split(" ")[1]
            path = urlsplit(target).path
            if path == "/rest/api/2/myself":
                body = json.dumps({"displayName": "Андрей"}, ensure_ascii=False).encode(
                    "utf-8"
                )
            elif path == "/rest/api/2/search":
                body = json.dumps(
                    {"total": 1, "startAt": 0, "issues": [issue_doc]},
                    ensure_ascii=False,
                ).encode("utf-8")
            elif path == "/rest/api/2/issue/SIG-1692":
                body = json.dumps(issue_doc, ensure_ascii=False).encode("utf-8")
            else:
                body = b"{}"
                writer.write(
                    b"HTTP/1.1 404 Not Found\r\nContent-Length: 2\r\nConnection: close\r\n\r\n{}"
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
    return server, f"http://127.0.0.1:{port}"


@pytest.mark.asyncio
async def test_personal_assistant_with_jira_poll_context_and_tools(
    tmp_path: Path, host_env, gateway_secrets, monkeypatch
) -> None:
    conn_dir = tmp_path / "gitlab-conn"
    conn_dir.mkdir()
    knowledge_dir = tmp_path / "knowledge"
    (knowledge_dir / "company").mkdir(parents=True)
    (knowledge_dir / "company" / "rules.md").write_text(
        "Сима связывает MR с задачами Jira.", encoding="utf-8"
    )

    jira_server, jira_url = await _start_jira_stub()
    try:
        monkeypatch.setenv("SERAFIMA_PERSONAL_JIRA_WSS_ID", "personal-jira-wss")
        monkeypatch.setenv("SERAFIMA_GITLAB_CONN_DIR", str(conn_dir))
        monkeypatch.setenv("SERAFIMA_TEST_JIRA_TOKEN", "jira-stub-pat")

        raw_profile = build_personal_assistant_profile(
            model=Provider(SC_DISTRIBUTION, "sc_echo_model:create", {}),
            gitlab_config={"connection_dir_env": "SERAFIMA_GITLAB_CONN_DIR"},
            gateway_config=_gateway_config(),
            company_context_config={"knowledge_dir": str(knowledge_dir)},
            jira_config={
                "base_url": jira_url,
                "token_env": "SERAFIMA_TEST_JIRA_TOKEN",
                "poll_jql": "project = SIG",
            },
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
                await ui_ws.receive(timeout=5.0)
                cat_resp = await _ui_rpc(ui_ws, "r-cat", "catalog.get", {})
                assert cat_resp["ok"] is True
                catalog = cat_resp["result"]
                assert "jira" in catalog["instance_ids"]
                host_epoch = catalog["host_epoch"]
                catalog_rev = catalog["catalog_revision"]

                poll_resp = await _ui_rpc(
                    ui_ws,
                    "r-poll",
                    "catalog.command",
                    {
                        "request_id": "cmd-jira-poll",
                        "host_epoch": host_epoch,
                        "catalog_revision": catalog_rev,
                        "instance_id": "jira",
                        "command_id": "poll_now",
                        "expected_resource_revision": "none",
                        "input": {},
                    },
                )
                assert poll_resp["ok"] is True
                assert poll_resp["result"]["result"] == {
                    "polled": 1,
                    "published": 1,
                    "skipped_done": 0,
                    "reconciled": 0,
                }

                feed_resp = await _ui_rpc(
                    ui_ws,
                    "r-feed",
                    "catalog.query",
                    {
                        "request_id": "q-feed",
                        "host_epoch": host_epoch,
                        "catalog_revision": catalog_rev,
                        "instance_id": "suggestions",
                        "query_id": "feed",
                        "input": {},
                    },
                )
                feed = feed_resp["result"]["result"]
                assert feed["presence_state"] == "attention"
                assert feed["cards"][0]["source_kind"] == "jira"
                assert feed["cards"][0]["dedupe_key"] == "jira:SIG-1692"
            finally:
                await ui_ws.close()

            _, _, ctx_out, ctx_err = await runtime.invoke_root(
                "jira",
                "jira.issue.context.v1",
                {"text": "SIG-1692: миграция users", "max_chars": 4000},
            )
            assert ctx_err is None, ctx_err
            assert ctx_out["issue_keys"] == ["SIG-1692"]
            assert ctx_out["issues"][0]["priority"] == "Blocker"

            _, _, tools_list, list_err = await runtime.invoke_root(
                "tools_router", "tools.list.v2", {"invocation_context": {}}
            )
            assert list_err is None, list_err
            names = {row["name"] for row in tools_list["tools"]}
            assert {
                "gitlab_mr_analyze",
                "jira_issue_get",
                "jira_search",
                "suggestions_feed_read",
            } <= names

            _, _, ctx_collect, col_err = await runtime.invoke_root(
                "company_context",
                "assistant.context.collect.v1",
                {
                    "conversation_ref": {
                        "provider_instance_id": "assistant",
                        "conversation_id": "default",
                    },
                    "turn_id": "t-proc-1",
                    "query": "Дай сводку по MR и Jira",
                    "max_chars": 4000,
                },
            )
            assert col_err is None, col_err
            proc_refs = [
                block["source_ref"]
                for block in ctx_collect["blocks"]
                if block["source_ref"].startswith("procedure:")
            ]
            assert "procedure:mr-jira-triage" in proc_refs
            assert "procedure:executive-pulse" in proc_refs

            _, _, tool_call, call_err = await runtime.invoke_root(
                "tools_router",
                "tools.call.v1",
                {
                    "name": "jira_issue_get",
                    "arguments": {"issue_key": "SIG-1692"},
                    "tool_call_id": "tc-jira-1",
                    "invocation_context": {},
                },
            )
            assert call_err is None, call_err
            assert tool_call["status"] == "ok"
            assert "SIG-1692" in tool_call["content"]
        finally:
            await runtime.stop()
    finally:
        jira_server.close()
        await jira_server.wait_closed()


@pytest.mark.asyncio
async def test_personal_assistant_managed_sources_over_wss(
    tmp_path: Path, host_env, gateway_secrets, monkeypatch
) -> None:
    gitlab_conn = tmp_path / "gitlab-conn"
    gitlab_conn.mkdir(mode=0o700)
    jira_conn = tmp_path / "jira-conn"
    jira_conn.mkdir(mode=0o700)
    knowledge_dir = tmp_path / "knowledge"
    (knowledge_dir / "company").mkdir(parents=True)
    (knowledge_dir / "company" / "rules.md").write_text(
        "Сима связывает MR с задачами Jira.", encoding="utf-8"
    )

    jira_server, jira_url = await _start_jira_stub()
    try:
        monkeypatch.setenv("SERAFIMA_PERSONAL_JIRA_WSS_ID", "personal-managed-wss")
        monkeypatch.setenv("SERAFIMA_GITLAB_CONN_DIR", str(gitlab_conn))
        monkeypatch.setenv("SERAFIMA_JIRA_CONN_DIR", str(jira_conn))

        raw_profile = build_personal_assistant_profile(
            model=Provider(SC_DISTRIBUTION, "sc_echo_model:create", {}),
            gitlab_config={"connection_dir_env": "SERAFIMA_GITLAB_CONN_DIR"},
            gateway_config=_gateway_config(),
            company_context_config={"knowledge_dir": str(knowledge_dir)},
            jira_config={"connection_dir_env": "SERAFIMA_JIRA_CONN_DIR"},
        )
        profile = host_env.profile_module.build_profile(raw_profile)
        runtime = host_env.runtime_module.Runtime(
            profile=profile, data_dir=tmp_path / "host-managed"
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
                assert isinstance(hello_ev, Message), hello_ev
                hello = json.loads(hello_ev.data)
                assert "gitlab.credentials.v1" in hello["features"]
                v2_features = [
                    f for f in hello["features"] if f.startswith("credential.v2.")
                ]
                assert len(v2_features) == 1
                cap_sha = v2_features[0].removeprefix("credential.v2.")

                cat_resp = await _ui_rpc(ui_ws, "m-cat", "catalog.get", {})
                assert cat_resp["ok"] is True
                catalog = cat_resp["result"]
                host_epoch = catalog["host_epoch"]
                catalog_rev = catalog["catalog_revision"]

                init_conn = await _ui_rpc(
                    ui_ws,
                    "m-jconn-0",
                    "catalog.query",
                    {
                        "request_id": "q-jconn-0",
                        "host_epoch": host_epoch,
                        "catalog_revision": catalog_rev,
                        "instance_id": "jira",
                        "query_id": "connection",
                        "input": {},
                    },
                )
                assert init_conn["result"]["result"]["configured"] is False

                upd_resp = await _ui_rpc(
                    ui_ws,
                    "m-jset",
                    "catalog.command",
                    {
                        "request_id": "cmd-jset-1",
                        "host_epoch": host_epoch,
                        "catalog_revision": catalog_rev,
                        "instance_id": "jira",
                        "command_id": "update_settings",
                        "expected_resource_revision": "s1",
                        "input": {
                            "base_url": jira_url,
                            "poll_jql": "project = SIG",
                            "poll_interval_seconds": 0,
                            "ca_file": "",
                        },
                    },
                )
                assert upd_resp["ok"] is True
                assert upd_resp["result"]["result"]["resource_revision"] == "s2"

                j_tok = await _ui_rpc(
                    ui_ws,
                    "m-jtok",
                    "credentials.mutate.v2",
                    {
                        "instance_id": "jira",
                        "capability_sha256": cap_sha,
                        "request_id": "11111111-1111-4111-8111-111111111111",
                        "expected_revision": "j1",
                        "operation": "replace",
                        "secret": "jira-live-pat",
                    },
                )
                assert j_tok["ok"] is True
                assert j_tok["result"]["configured"] is True
                assert j_tok["result"]["resource_revision"] == "j2"

                gl_tok = await _ui_rpc(
                    ui_ws,
                    "m-gltok",
                    "gitlab.credentials.replace",
                    {
                        "instance_id": "gitlab",
                        "input": {
                            "request_id": "gl-op-1",
                            "expected_resource_revision": "g1",
                            "base_url": "https://gitlab.example",
                            "token": "gl-live-pat",
                        },
                    },
                )
                assert gl_tok["ok"] is True
                assert gl_tok["result"]["configured"] is True
                assert gl_tok["result"]["resource_revision"] == "g2"

                chk = await _ui_rpc(
                    ui_ws,
                    "m-jchk",
                    "catalog.query",
                    {
                        "request_id": "q-jchk",
                        "host_epoch": host_epoch,
                        "catalog_revision": catalog_rev,
                        "instance_id": "jira",
                        "query_id": "connection_check",
                        "input": {},
                    },
                )
                assert chk["ok"] is True
                assert chk["result"]["result"]["account"] == "Андрей"

                poll_resp = await _ui_rpc(
                    ui_ws,
                    "m-jpoll",
                    "catalog.command",
                    {
                        "request_id": "cmd-jpoll-1",
                        "host_epoch": host_epoch,
                        "catalog_revision": catalog_rev,
                        "instance_id": "jira",
                        "command_id": "poll_now",
                        "expected_resource_revision": "none",
                        "input": {},
                    },
                )
                assert poll_resp["ok"] is True
                assert poll_resp["result"]["result"]["published"] == 1

                feed_resp = await _ui_rpc(
                    ui_ws,
                    "m-feed",
                    "catalog.query",
                    {
                        "request_id": "q-mfeed",
                        "host_epoch": host_epoch,
                        "catalog_revision": catalog_rev,
                        "instance_id": "suggestions",
                        "query_id": "feed",
                        "input": {},
                    },
                )
                cards = feed_resp["result"]["result"]["cards"]
                assert cards[0]["dedupe_key"] == "jira:SIG-1692"

                j_rm = await _ui_rpc(
                    ui_ws,
                    "m-jrm",
                    "credentials.mutate.v2",
                    {
                        "instance_id": "jira",
                        "capability_sha256": cap_sha,
                        "request_id": "22222222-2222-4222-8222-222222222222",
                        "expected_revision": "j2",
                        "operation": "remove",
                        "secret": None,
                    },
                )
                assert j_rm["ok"] is True
                assert j_rm["result"]["configured"] is False
            finally:
                await ui_ws.close()
        finally:
            await runtime.stop()
    finally:
        jira_server.close()
        await jira_server.wait_closed()
