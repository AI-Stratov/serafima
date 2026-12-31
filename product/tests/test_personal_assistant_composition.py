"""End-to-end Host integration test for personal_assistant composition."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from composition._types import Provider
from composition.personal_assistant import (
    FORBIDDEN_PERSONAL_DISTRIBUTIONS,
    build_personal_assistant_profile,
)
from pa_ws_helpers import pa_gateway_config
from sc_common import SC_DISTRIBUTION


def _gateway_config() -> dict:
    return pa_gateway_config("SERAFIMA_PERSONAL_SERVER_ID")


def test_profile_excludes_coding_and_workspace_packages(tmp_path: Path) -> None:
    profile = build_personal_assistant_profile(
        model=Provider(
            "serafima-model-openai-compat",
            "serafima_model_openai_compat.plugin:create",
            {},
        ),
        gitlab_config={"connection_dir_env": "SERAFIMA_GITLAB_CONN_DIR"},
        gateway_config=_gateway_config(),
        company_context_config={"knowledge_dir": str(tmp_path / "knowledge")},
        voice_bridge_config={"ws_enabled": False},
    )
    distributions = {row["distribution"] for row in profile["plugins"]}
    assert not (distributions & FORBIDDEN_PERSONAL_DISTRIBUTIONS)
    assert {
        "serafima-memory-ledger",
        "serafima-memory-engine-fts",
        "serafima-company-context",
        "serafima-suggestions",
        "serafima-integration-gitlab",
        "serafima-bridge-stackchan",
        "serafima-assistant",
        "serafima-client-gateway",
        "serafima-ui-catalog",
    } <= distributions


def test_profile_validates_failure_areas_and_isolates_integrations(
    tmp_path: Path, host_env
) -> None:
    raw_profile = build_personal_assistant_profile(
        model=Provider(
            "serafima-model-openai-compat",
            "serafima_model_openai_compat.plugin:create",
            {},
        ),
        gitlab_config={"connection_dir_env": "SERAFIMA_GITLAB_CONN_DIR"},
        jira_config={"connection_dir_env": "SERAFIMA_JIRA_CONN_DIR"},
        confluence_config={"connection_dir_env": "SERAFIMA_CONFLUENCE_CONN_DIR"},
        voice_bridge_config={
            "ws_enabled": False,
            "connection_dir_env": "SERAFIMA_VOICE_CONN_DIR",
        },
        sentry_config={"connection_dir_env": "SERAFIMA_SENTRY_CONN_DIR"},
        mail_calendar_config={"connection_dir_env": "SERAFIMA_MAIL_CALENDAR_CONN_DIR"},
        telegram_config={"connection_dir_env": "SERAFIMA_TELEGRAM_CONN_DIR"},
        gateway_config=_gateway_config(),
        company_context_config={"knowledge_dir": str(tmp_path / "knowledge")},
    )
    profile = host_env.profile_module.build_profile(raw_profile)
    assert profile.failure_areas is not None
    assert profile.failure_areas.primary_area_id == "core"
    areas = {area.area_id: area for area in profile.failure_areas.areas}
    assert set(areas) == {
        "core",
        "gitlab",
        "jira",
        "confluence",
        "voice_bridge",
        "sentry",
        "mail_calendar",
        "telegram",
    }
    for isolated_id in (
        "gitlab",
        "jira",
        "confluence",
        "voice_bridge",
        "sentry",
        "mail_calendar",
        "telegram",
    ):
        assert isolated_id not in areas["core"].instance_ids
        assert areas[isolated_id].instance_ids == (isolated_id,)

    router_spec = next(
        row for row in raw_profile["plugins"] if row["id"] == "tools_router"
    )
    gl_router = next(
        row for row in router_spec["config"]["providers"] if row["alias"] == "gitlab"
    )
    assert gl_router["optional"] is True

    static_gl = build_personal_assistant_profile(
        model=Provider(
            "serafima-model-openai-compat",
            "serafima_model_openai_compat.plugin:create",
            {},
        ),
        gitlab_config={
            "base_url": "https://gitlab.example.com",
            "credential_env": "SERAFIMA_GITLAB_TOKEN",
        },
        gateway_config=_gateway_config(),
        company_context_config={"knowledge_dir": str(tmp_path / "knowledge")},
    )
    gl_spec = next(row for row in static_gl["plugins"] if row["id"] == "gitlab")
    assert gl_spec["factory"] == "serafima_gitlab.plugin:create"
    cat_spec = next(row for row in static_gl["plugins"] if row["id"] == "ui_catalog")
    assert "gitlab" not in cat_spec["config"]["instance_ids"]


def test_profile_rejects_forbidden_distribution_in_non_model_slot(
    tmp_path: Path,
) -> None:
    from serafima_plugin_api import ConfigError

    for forbidden in sorted(FORBIDDEN_PERSONAL_DISTRIBUTIONS):
        with pytest.raises(ConfigError):
            build_personal_assistant_profile(
                model=Provider(forbidden, "example.plugin:create", {}),
                gateway_config=_gateway_config(),
            )

    profile = build_personal_assistant_profile(
        model=Provider(
            "serafima-model-openai-compat",
            "serafima_model_openai_compat.plugin:create",
            {},
        ),
        gateway_config=_gateway_config(),
        company_context_config={"knowledge_dir": str(tmp_path / "knowledge")},
    )
    # No silent degradation to legacy gateway when connection_dir_env is omitted.
    gateway_row = next(row for row in profile["plugins"] if row["id"] == "gateway")
    assert (
        gateway_row["factory"]
        == "serafima_client_gateway.plugin:create_ui_text_personal_assistant"
    )
    sugg_row = next(row for row in profile["plugins"] if row["id"] == "suggestions")
    assert sugg_row["factory"] == "serafima_suggestions.plugin:create"
    assert sugg_row["bindings"]["memory_append"] == "memory_ledger"
    assert "gitlab" not in {row["id"] for row in profile["plugins"]}

    no_mem_profile = build_personal_assistant_profile(
        model=Provider(
            "serafima-model-openai-compat",
            "serafima_model_openai_compat.plugin:create",
            {},
        ),
        gateway_config=_gateway_config(),
        company_context_config={"knowledge_dir": str(tmp_path / "knowledge")},
        include_memory=False,
    )
    no_mem_sugg = next(
        row for row in no_mem_profile["plugins"] if row["id"] == "suggestions"
    )
    assert no_mem_sugg["factory"] == "serafima_suggestions.plugin:create"
    assert "memory_append" not in no_mem_sugg["bindings"]


def test_profile_checks_all_plugin_entries_against_forbidden_distributions(
    tmp_path: Path, monkeypatch
) -> None:
    from serafima_plugin_api import ConfigError
    import composition.personal_assistant as pa_mod

    monkeypatch.setattr(
        pa_mod,
        "FORBIDDEN_PERSONAL_DISTRIBUTIONS",
        frozenset({"serafima-suggestions"}),
    )
    with pytest.raises(ConfigError, match="serafima-suggestions"):
        pa_mod.build_personal_assistant_profile(
            model=Provider(
                "serafima-model-openai-compat",
                "serafima_model_openai_compat.plugin:create",
                {},
            ),
            gateway_config=_gateway_config(),
            company_context_config={"knowledge_dir": str(tmp_path / "knowledge")},
        )


@pytest.mark.asyncio
async def test_serve_personal_assistant_separates_bearer_and_fails_fast(
    tmp_path: Path, monkeypatch
) -> None:
    import serve_personal_assistant as spa
    from serafima_plugin_api import ConfigError

    monkeypatch.setenv("SERAFIMA_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("SERAFIMA_KNOWLEDGE_DIR", str(tmp_path / "knowledge"))
    monkeypatch.setenv(
        "SERAFIMA_MODEL_ENDPOINT_URL", "https://llm.example.org/v1/chat/completions"
    )
    monkeypatch.delenv("SERAFIMA_OVERLAY_MODULE", raising=False)
    monkeypatch.setenv("SERAFIMA_NEXT_BEARER", "gateway-secret")
    monkeypatch.delenv("SERAFIMA_STACKCHAN_BEARER", raising=False)
    monkeypatch.setenv("SERAFIMA_STACKCHAN_PORT", "8788")
    monkeypatch.delenv("SERAFIMA_GITLAB_CONNECTION_DIR", raising=False)
    monkeypatch.delenv("SERAFIMA_JIRA_CONNECTION_DIR", raising=False)
    monkeypatch.delenv("SERAFIMA_CONFLUENCE_CONNECTION_DIR", raising=False)
    monkeypatch.delenv("SERAFIMA_VOICE_CONNECTION_DIR", raising=False)
    monkeypatch.delenv("SERAFIMA_SENTRY_CONNECTION_DIR", raising=False)
    monkeypatch.delenv("SERAFIMA_MAIL_CALENDAR_CONNECTION_DIR", raising=False)
    monkeypatch.delenv("SERAFIMA_TELEGRAM_CONNECTION_DIR", raising=False)
    monkeypatch.delenv("SERAFIMA_HOST_TRACE_PAYLOADS", raising=False)

    captured: dict = {}

    class FakeRuntime:
        def __init__(self, *, profile, data_dir, trace_db_path=None):
            captured["profile"] = profile
            captured["trace_db_path"] = trace_db_path
            self.fatal_cause = "simulated core crash"

        async def start(self):
            return None

        async def invoke_root(self, instance, contract, payload):
            return ("r1", "c1", {"port": 8787}, None)

        async def wait_failure(self):
            await asyncio.sleep(0)
            return self.fatal_cause

        async def stop(self):
            captured["stopped"] = True

    monkeypatch.setattr(spa, "Runtime", FakeRuntime)
    with pytest.raises(RuntimeError, match="simulated core crash"):
        await spa._serve()

    assert spa.os.environ.get("SERAFIMA_HOST_TRACE_PAYLOADS") == "0"
    assert captured.get("stopped") is True
    specs = {spec.id: spec for spec in captured["profile"].plugins}
    assert specs["voice_bridge"].config["bearer_env"] == "SERAFIMA_STACKCHAN_BEARER"
    assert specs["voice_bridge"].config["ws_enabled"] is False
    assert "gitlab" not in specs
    assert "jira" not in specs
    with pytest.raises(ConfigError):
        build_personal_assistant_profile(
            model=Provider(
                "serafima-model-openai-compat",
                "serafima_model_openai_compat.plugin:create",
                {},
            ),
            gitlab_config={"connection_dir_env": "SERAFIMA_GITLAB_CONN_DIR"},
            gateway_config=_gateway_config(),
            use_personal_gateway=False,
        )


@pytest.mark.asyncio
async def test_personal_assistant_host_end_to_end_and_persistence(
    tmp_path: Path, host_env, gateway_secrets, monkeypatch
) -> None:
    conn_dir = tmp_path / "gitlab-conn"
    conn_dir.mkdir()
    knowledge_dir = tmp_path / "knowledge"
    (knowledge_dir / "company").mkdir(parents=True)
    (knowledge_dir / "company" / "standards.md").write_text(
        "Все внешние вызовы ограничиваются таймаутом.", encoding="utf-8"
    )
    data_dir = tmp_path / "host-data"

    monkeypatch.setenv("SERAFIMA_PERSONAL_SERVER_ID", "personal-test-1")
    monkeypatch.setenv("SERAFIMA_GITLAB_CONN_DIR", str(conn_dir))

    raw_profile = build_personal_assistant_profile(
        model=Provider(SC_DISTRIBUTION, "sc_echo_model:create", {}),
        gitlab_config={"connection_dir_env": "SERAFIMA_GITLAB_CONN_DIR"},
        gateway_config=_gateway_config(),
        company_context_config={"knowledge_dir": str(knowledge_dir)},
        voice_bridge_config={"ws_enabled": False},
    )
    profile = host_env.profile_module.build_profile(raw_profile)

    async def invoke(runtime, instance: str, contract: str, payload: dict) -> dict:
        _, _, result, error = await runtime.invoke_root(instance, contract, payload)
        assert error is None, error
        return result

    runtime = host_env.runtime_module.Runtime(profile=profile, data_dir=data_dir)
    await runtime.start()
    try:
        upserted = await invoke(
            runtime,
            "company_context",
            "context.rules.upsert.v1",
            {
                "request_id": "ctx-1",
                "rule_id": "owner-pref-1",
                "scope_kind": "project",
                "project_key": "sample-web",
                "text": "В sample-web ретраи заморожены.",
            },
        )
        assert upserted["rule"]["enabled"] is True

        resolved = await invoke(
            runtime,
            "company_context",
            "context.resolve.v1",
            {"scope": {"task_kind": "mr_review", "project_key": "sample-web"}},
        )
        assert resolved["applied_rule_ids"] == ["owner-pref-1"]
        assert len(resolved["blocks"]) == 2

        collected = await invoke(
            runtime,
            "company_context",
            "assistant.context.collect.v1",
            {
                "conversation_ref": {
                    "provider_instance_id": "assistant",
                    "conversation_id": "default",
                },
                "turn_id": "t-1",
                "query": "таймауты",
                "max_chars": 4000,
            },
        )
        collected_refs = [item["source_ref"] for item in collected["blocks"]]
        assert collected_refs[0] == "company/standards.md"
        assert "procedure:short-brief" in collected_refs

        catalog = await invoke(runtime, "ui_catalog", "ui.catalog.read.v1", {})
        host_epoch = catalog["host_epoch"]
        catalog_rev = catalog["catalog_revision"]

        settings_schema = await invoke(
            runtime, "ui_catalog", "ui.settings.schema.v1", {}
        )
        assert settings_schema["schema_version"] == 1
        assert any(s["instance_id"] == "agent" for s in settings_schema["sources"])

        graph_resp = await invoke(
            runtime,
            "ui_catalog",
            "ui.catalog.query.v1",
            {
                "request_id": "q-agent-graph",
                "host_epoch": host_epoch,
                "catalog_revision": catalog_rev,
                "instance_id": "agent",
                "query_id": "graph",
                "input": {},
            },
        )
        assert graph_resp["result"]["engine"] == "langgraph"
        assert "call_model" in graph_resp["result"]["mermaid"]

        await invoke(
            runtime,
            "assistant",
            "assistant.conversation.ensure.v1",
            {"conversation_id": "default"},
        )
        submitted = await invoke(
            runtime,
            "assistant",
            "assistant.submit.v1",
            {
                "conversation_id": "default",
                "input_id": "in-1",
                "text": "Проверь таймауты",
                "source_ref": "popover:1",
                "reply_to": {"route": "text", "destination": "default"},
                "mode": "queued",
            },
        )
        turn_id = submitted["turn_id"]
        turn_view = None
        for _ in range(100):
            turn_view = await invoke(
                runtime,
                "assistant",
                "assistant.get.v2",
                {"conversation_id": "default", "turn_id": turn_id},
            )
            if turn_view["state"] in {"answered", "failed", "cancelled", "interrupted"}:
                break
            await asyncio.sleep(0.05)
        assert turn_view is not None and turn_view["state"] == "answered", turn_view
        assert "Все внешние вызовы ограничиваются таймаутом." in (
            turn_view["text"] or ""
        )

        working = await invoke(
            runtime,
            "suggestions",
            "suggestions.task.v1",
            {
                "action": "start",
                "task_id": "task-mr-758",
                "source_kind": "gitlab",
                "label": "Разбираю !758 в sample-web",
            },
        )
        assert working["presence_state"] == "working"

        await invoke(
            runtime,
            "suggestions",
            "suggestions.publish.v1",
            {
                "dedupe_key": "gitlab:17:758",
                "revision_key": "rev-1",
                "source_kind": "gitlab",
                "project_key": "sample-web",
                "urgency": "silent_status",
                "title": "sample-web !758: чисто",
                "summary": "Тихо: замечаний по !758 нет.",
                "why_now": "Авторевью завершено",
            },
        )
        await invoke(
            runtime,
            "suggestions",
            "suggestions.task.v1",
            {"action": "finish", "task_id": "task-mr-758"},
        )

        feed_idle = await invoke(
            runtime,
            "ui_catalog",
            "ui.catalog.query.v1",
            {
                "request_id": "q-idle",
                "host_epoch": host_epoch,
                "catalog_revision": catalog_rev,
                "instance_id": "suggestions",
                "query_id": "feed",
                "input": {},
            },
        )
        assert feed_idle["result"]["presence_state"] == "idle"
        assert feed_idle["result"]["quiet_summary"] == "Тихо: замечаний по !758 нет."

        first = await invoke(
            runtime,
            "suggestions",
            "suggestions.publish.v1",
            {
                "dedupe_key": "gitlab:17:759",
                "revision_key": "rev-1",
                "source_kind": "gitlab",
                "project_key": "sample-web",
                "urgency": "urgent",
                "title": "sample-web !759: риск в миграции",
                "summary": "Подтверждён риск блокировки таблицы.",
                "why_now": "Новый MR !759",
            },
        )
        second = await invoke(
            runtime,
            "suggestions",
            "suggestions.publish.v1",
            {
                "dedupe_key": "gitlab:17:759",
                "revision_key": "rev-2",
                "source_kind": "gitlab",
                "project_key": "sample-web",
                "urgency": "urgent",
                "title": "sample-web !759: обновлён пушем",
                "summary": "Новый риск по индексу.",
                "why_now": "Новый коммит в !759",
            },
        )
        assert first["card"]["suggestion_id"] != second["card"]["suggestion_id"]

        feed_attn = await invoke(
            runtime,
            "ui_catalog",
            "ui.catalog.query.v1",
            {
                "request_id": "q-attn",
                "host_epoch": host_epoch,
                "catalog_revision": catalog_rev,
                "instance_id": "suggestions",
                "query_id": "feed",
                "input": {},
            },
        )
        assert feed_attn["result"]["presence_state"] == "attention"
        assert len(feed_attn["result"]["cards"]) == 1
        active_id = feed_attn["result"]["cards"][0]["suggestion_id"]
        assert active_id == second["card"]["suggestion_id"]

        fb_cmd = await invoke(
            runtime,
            "ui_catalog",
            "ui.catalog.command.v1",
            {
                "request_id": "cmd-fb-1",
                "host_epoch": host_epoch,
                "catalog_revision": catalog_rev,
                "instance_id": "suggestions",
                "command_id": "feedback",
                "expected_resource_revision": "none",
                "input": {
                    "suggestion_id": active_id,
                    "verdict": "noise",
                    "note": "Не проверяй форматирование в миграциях",
                },
            },
        )
        assert "result" in fb_cmd, fb_cmd
        rule_candidate_id = fb_cmd["result"]["feedback"]["rule_candidate_id"]
        assert isinstance(rule_candidate_id, str) and rule_candidate_id
    finally:
        await runtime.stop()

    restarted = host_env.runtime_module.Runtime(profile=profile, data_dir=data_dir)
    await restarted.start()
    try:
        rules = await invoke(
            restarted,
            "company_context",
            "context.rules.list.v1",
            {"include_disabled": True},
        )
        by_id = {row["rule_id"]: row for row in rules["rules"]}
        assert by_id[rule_candidate_id]["enabled"] is False
        assert by_id[rule_candidate_id]["project_key"] == "sample-web"
        assert "форматирование" in by_id[rule_candidate_id]["text"]

        feed_after = await invoke(
            restarted,
            "suggestions",
            "suggestions.feed.v1",
            {},
        )
        assert feed_after["presence_state"] == "attention"
        assert len(feed_after["cards"]) == 1
        journal = await invoke(
            restarted,
            "suggestions",
            "suggestions.feedback.list.v1",
            {"limit": 10},
        )
        assert len(journal["items"]) == 1

        restarted_catalog = await invoke(
            restarted, "ui_catalog", "ui.catalog.read.v1", {}
        )
        vb_status = await invoke(
            restarted,
            "ui_catalog",
            "ui.catalog.query.v1",
            {
                "request_id": "q-vb-status",
                "host_epoch": restarted_catalog["host_epoch"],
                "catalog_revision": restarted_catalog["catalog_revision"],
                "instance_id": "voice_bridge",
                "query_id": "status",
                "input": {},
            },
        )
        assert "result" in vb_status, vb_status
        assert vb_status["result"]["ws_enabled"] is False, vb_status
    finally:
        await restarted.stop()


def test_profile_extra_plugins_isolation_and_guards(tmp_path: Path, host_env) -> None:
    from serafima_plugin_api import ConfigError

    formatter_provider = Provider(
        "serafima-example-formatter",
        "serafima_example_formatter.plugin:create",
        {},
    )
    raw_profile = build_personal_assistant_profile(
        model=Provider(
            "serafima-model-openai-compat",
            "serafima_model_openai_compat.plugin:create",
            {},
        ),
        gateway_config=_gateway_config(),
        company_context_config={"knowledge_dir": str(tmp_path / "knowledge")},
        extra_plugins=[("overlay_formatter", formatter_provider)],
    )
    profile = host_env.profile_module.build_profile(raw_profile)
    ids = [spec.id for spec in profile.plugins]
    assert "overlay_formatter" in ids
    assert profile.failure_areas is not None
    areas = {area.area_id: area for area in profile.failure_areas.areas}
    assert "overlay_formatter" in areas
    assert "overlay_formatter" not in areas["core"].instance_ids
    assert areas["overlay_formatter"].instance_ids == ("overlay_formatter",)

    with pytest.raises(ConfigError, match="Дублирующийся id"):
        build_personal_assistant_profile(
            model=Provider(
                "serafima-model-openai-compat",
                "serafima_model_openai_compat.plugin:create",
                {},
            ),
            gateway_config=_gateway_config(),
            extra_plugins=[("suggestions", formatter_provider)],
        )

    with pytest.raises(ConfigError, match="непустой строкой"):
        build_personal_assistant_profile(
            model=Provider(
                "serafima-model-openai-compat",
                "serafima_model_openai_compat.plugin:create",
                {},
            ),
            gateway_config=_gateway_config(),
            extra_plugins=[("  ", formatter_provider)],
        )

    for forbidden in sorted(FORBIDDEN_PERSONAL_DISTRIBUTIONS):
        with pytest.raises(ConfigError, match=forbidden):
            build_personal_assistant_profile(
                model=Provider(
                    "serafima-model-openai-compat",
                    "serafima_model_openai_compat.plugin:create",
                    {},
                ),
                gateway_config=_gateway_config(),
                extra_plugins=[
                    (
                        "bad_overlay",
                        Provider(forbidden, "example.plugin:create", {}),
                    )
                ],
            )


@pytest.mark.asyncio
async def test_serve_personal_assistant_overlay_extension_point(
    tmp_path: Path, monkeypatch
) -> None:
    import sys
    import types

    import serve_personal_assistant as spa
    from serafima_plugin_api import ConfigError

    monkeypatch.delenv("SERAFIMA_MODEL_ENDPOINT_URL", raising=False)
    monkeypatch.delenv("SERAFIMA_MODEL_BASE_URL", raising=False)
    monkeypatch.delenv("SERAFIMA_OVERLAY_MODULE", raising=False)
    with pytest.raises(ConfigError, match="SERAFIMA_MODEL_ENDPOINT_URL"):
        spa._model_provider()

    overlay_knowledge = tmp_path / "overlay-knowledge"
    (overlay_knowledge / "projects" / "demo-app").mkdir(parents=True)
    (overlay_knowledge / "projects" / "demo-app" / "rules.md").write_text(
        "Overlay rule for demo-app.", encoding="utf-8"
    )
    (overlay_knowledge / "company").mkdir(parents=True)
    (overlay_knowledge / "company" / "existing.md").write_text(
        "Overlay copy must not overwrite.", encoding="utf-8"
    )

    target_knowledge = tmp_path / "knowledge"
    (target_knowledge / "company").mkdir(parents=True)
    (target_knowledge / "company" / "existing.md").write_text(
        "User-customized file.", encoding="utf-8"
    )

    fake_overlay = types.ModuleType("serafima_test_overlay_mod")
    fake_overlay.get_overlay_defaults = lambda: {  # type: ignore[attr-defined]
        "SERAFIMA_MODEL_ENDPOINT_URL": "https://overlay.example.org/v1/chat/completions",
        "SERAFIMA_MODEL_ALIAS": "overlay-model",
    }
    fake_overlay.get_overlay_knowledge_dir = lambda: overlay_knowledge  # type: ignore[attr-defined]
    fake_overlay.get_overlay_plugins = lambda: [  # type: ignore[attr-defined]
        (
            "overlay_formatter",
            Provider(
                "serafima-example-formatter",
                "serafima_example_formatter.plugin:create",
                {},
            ),
        )
    ]
    monkeypatch.setitem(sys.modules, "serafima_test_overlay_mod", fake_overlay)
    monkeypatch.setenv("SERAFIMA_OVERLAY_MODULE", "serafima_test_overlay_mod")
    monkeypatch.setenv("SERAFIMA_MODEL_ALIAS", "explicit-alias")
    monkeypatch.setenv("SERAFIMA_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("SERAFIMA_KNOWLEDGE_DIR", str(target_knowledge))
    monkeypatch.setenv("SERAFIMA_NEXT_BEARER", "overlay-secret")
    monkeypatch.delenv("SERAFIMA_GITLAB_CONNECTION_DIR", raising=False)
    monkeypatch.delenv("SERAFIMA_JIRA_CONNECTION_DIR", raising=False)
    monkeypatch.delenv("SERAFIMA_CONFLUENCE_CONNECTION_DIR", raising=False)
    monkeypatch.delenv("SERAFIMA_VOICE_CONNECTION_DIR", raising=False)
    monkeypatch.delenv("SERAFIMA_SENTRY_CONNECTION_DIR", raising=False)
    monkeypatch.delenv("SERAFIMA_MAIL_CALENDAR_CONNECTION_DIR", raising=False)
    monkeypatch.delenv("SERAFIMA_TELEGRAM_CONNECTION_DIR", raising=False)

    captured: dict = {}

    class FakeRuntime:
        def __init__(self, *, profile, data_dir, trace_db_path=None):
            captured["profile"] = profile
            captured["trace_db_path"] = trace_db_path
            self.fatal_cause = "stop-after-start"

        async def start(self):
            return None

        async def invoke_root(self, instance, contract, payload):
            return ("r1", "c1", {"port": 8787}, None)

        async def wait_failure(self):
            await asyncio.sleep(0)
            return self.fatal_cause

        async def stop(self):
            captured["stopped"] = True

    monkeypatch.setattr(spa, "Runtime", FakeRuntime)
    with pytest.raises(RuntimeError, match="stop-after-start"):
        await spa._serve()

    specs = {spec.id: spec for spec in captured["profile"].plugins}
    assert (
        specs["model"].config["endpoint_url"]
        == "https://overlay.example.org/v1/chat/completions"
    )
    assert specs["model"].config["model_alias"] == "explicit-alias"
    assert "overlay_formatter" in specs
    assert (target_knowledge / "projects" / "demo-app" / "rules.md").is_file()
    assert (target_knowledge / "company" / "existing.md").read_text(
        encoding="utf-8"
    ) == "User-customized file."


def test_profile_forwards_mcp_servers_to_tools_router(tmp_path: Path) -> None:
    from serafima_tools_router.mcp_adapter import parse_mcp_servers

    mcp_cfg = [
        {
            "alias": "demo_mcp",
            "transport": "stdio",
            "command": "python",
            "args": ["-m", "demo_mcp"],
        }
    ]
    profile = build_personal_assistant_profile(
        model=Provider(
            "serafima-model-openai-compat",
            "serafima_model_openai_compat.plugin:create",
            {},
        ),
        gateway_config=_gateway_config(),
        company_context_config={"knowledge_dir": str(tmp_path / "knowledge")},
        mcp_servers=mcp_cfg,
    )
    router = next(row for row in profile["plugins"] if row["id"] == "tools_router")
    assert router["config"]["mcp_servers"] == mcp_cfg
    parsed = parse_mcp_servers(router["config"]["mcp_servers"])
    assert len(parsed) == 1
    assert parsed[0].alias == "demo_mcp"
    assert parsed[0].args == ("-m", "demo_mcp")

    with pytest.raises(Exception, match="alias"):
        parse_mcp_servers(
            [{"alias": "bad-alias", "transport": "http", "url": "http://127.0.0.1:9"}]
        )


def test_profile_swaps_pluggable_memory_engine_layer(tmp_path: Path) -> None:
    from serafima_plugin_sdk.contracts.memory import discover_memory_engines

    engines = discover_memory_engines()
    assert engines["fts"] == (
        "serafima-memory-engine-fts",
        "serafima_memory_engine_fts.plugin:create",
    )

    custom_engine = Provider(
        "serafima-memory-engine-custom",
        "custom_mem.plugin:create",
        {"mode": "neural"},
    )
    profile = build_personal_assistant_profile(
        model=Provider(
            "serafima-model-openai-compat",
            "serafima_model_openai_compat.plugin:create",
            {},
        ),
        gateway_config=_gateway_config(),
        company_context_config={"knowledge_dir": str(tmp_path / "knowledge")},
        memory_engine_provider=custom_engine,
    )
    by_id = {row["id"]: row for row in profile["plugins"]}
    assert "procedures" not in by_id
    assert by_id["memory_engine"]["distribution"] == "serafima-memory-engine-custom"
    assert by_id["memory_engine"]["bindings"]["ledger_read_batch"] == "memory_ledger"
