"""Discover a connector from an installed package through the personal UI gateway."""

from __future__ import annotations

from pathlib import Path
from types import ModuleType

import pytest

from composition._types import Provider
from composition.personal_assistant import build_personal_assistant_profile
from pa_ws_helpers import pa_gateway_config, ui_rpc
from sc_common import SC_DISTRIBUTION
from text_common import BEARER_TOKEN, CERT_FILE, ws_connect
from ws_client import UI_PROTOCOL, UI_WS_PATH


@pytest.mark.asyncio
async def test_overlay_connector_is_published_and_saved(
    tmp_path: Path, host_env, gateway_secrets, monkeypatch
) -> None:
    from serve_personal_assistant import collect_overlay_plugins

    instance = "release_reviews"
    server_env = "SERAFIMA_CONNECTOR_TEST_SERVER"
    connection_env = "SERAFIMA_CONNECTOR_TEST_DIRECTORY"
    connection_dir = tmp_path / "connection"
    connection_dir.mkdir(mode=0o700)
    monkeypatch.setenv(server_env, "local-test")
    monkeypatch.setenv(connection_env, str(connection_dir))
    overlay = ModuleType("sample_overlay")
    connector = Provider(
        "serafima-integration-gitlab",
        "serafima_gitlab.managed:create_managed",
        {"connection_dir_env": connection_env},
    )
    formatter = Provider(
        "serafima-example-formatter", "serafima_example_formatter.plugin:create", {}
    )
    overlay.get_overlay_plugins = lambda: [  # type: ignore[attr-defined]
        (instance, connector, {"analysis_model": "model", "review_model": "model"}),
        ("other_extension", formatter),
    ]
    raw = build_personal_assistant_profile(
        model=Provider(SC_DISTRIBUTION, "sc_echo_model:create", {}),
        gateway_config=pa_gateway_config(server_env),
        company_context_config={"knowledge_dir": str(tmp_path / "knowledge")},
        include_memory=False,
        include_procedures=False,
        extra_plugins=collect_overlay_plugins(overlay),
    )
    profile = host_env.profile_module.build_profile(raw)
    for restarted in (False, True):
        runtime = host_env.runtime_module.Runtime(
            profile=profile, data_dir=tmp_path / "host"
        )
        await runtime.start()
        try:
            _, _, status, error = await runtime.invoke_root(
                "gateway", "ui.gateway.status.v0", {}
            )
            assert error is None, error
            ws = await ws_connect(
                status["port"],
                token=BEARER_TOKEN,
                subprotocols=(UI_PROTOCOL,),
                target=UI_WS_PATH,
                ca_file=str(CERT_FILE),
            )
            assert ws.accepted, ws.detail
            try:
                await ws.receive(timeout=5.0)
                catalog = (await ui_rpc(ws, "catalog", "catalog.get", {}))["result"]
                assert instance in catalog["instance_ids"]
                assert "other_extension" not in catalog["instance_ids"]
                views = [
                    row["payload"]
                    for row in catalog["k_catalog"]["views"]
                    if row["instance_id"] == instance
                ]
                assert len(views) == 1
                view = views[0]
                assert (view["group"], view["renderer"]) == ("connections", "form.v0")
                address = {
                    "request_id": "read",
                    "host_epoch": catalog["host_epoch"],
                    "catalog_revision": catalog["catalog_revision"],
                    "instance_id": instance,
                }
                read = {**address, "query_id": view["query"]["id"], "input": {}}
                reply = await ui_rpc(ws, "settings", "catalog.query", read)
                assert reply["ok"] and "result" in reply["result"], reply
                settings = reply["result"]["result"]
                if restarted:
                    assert settings["review_deadline_seconds"] == "60"
                    continue
                action = view["actions"][0]
                command_id = action["command_ref"]["local_id"]
                declared = [
                    row
                    for row in catalog["k_catalog"]["commands"]
                    if row["instance_id"] == instance
                ]
                assert [row["local_id"] for row in declared] == [command_id]
                update = {
                    **address,
                    "request_id": "save",
                    "command_id": command_id,
                    "input": {action["input_fields"][0]: "60"},
                    "expected_resource_revision": settings[view["revision_field"]],
                }
                receipt = (await ui_rpc(ws, "save", "catalog.command", update))[
                    "result"
                ]["result"]
                assert receipt["result"] == update["input"]
                lookup = {
                    **address,
                    "query_id": declared[0]["payload"]["request_query"]["id"],
                    "input": {"request_id": "save"},
                }
                assert (await ui_rpc(ws, "receipt", "catalog.query", lookup))["result"][
                    "result"
                ]["receipt"] == receipt
                for query in (
                    "connection",
                    "connection_check",
                    "settings_history",
                    "watch_status",
                ):
                    response = await ui_rpc(
                        ws, query, "catalog.query", {**read, "query_id": query}
                    )
                    assert response["result"]["error"]["code"] == "unsupported"
                response = await ui_rpc(
                    ws,
                    "hidden-command",
                    "catalog.command",
                    {**update, "command_id": "watch_configure"},
                )
                assert response["result"]["error"]["code"] == "unsupported"
                response = await ui_rpc(
                    ws,
                    "hidden-instance",
                    "catalog.query",
                    {**read, "instance_id": "other_extension"},
                )
                assert response["result"]["error"]["code"] == "unavailable"
            finally:
                await ws.close()
        finally:
            await runtime.stop()
