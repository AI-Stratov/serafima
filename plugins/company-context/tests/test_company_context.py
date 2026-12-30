"""Tests for serafima.company-context plugin."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from serafima_plugin_api import CallContext, PackageIdentity, ServiceError
from serafima_plugin_sdk import validate_sc_collect_output

from serafima_company_context.plugin import create

CTX = CallContext("run-ctx", "call-ctx", None)


def _env(state_dir: Path) -> SimpleNamespace:
    return SimpleNamespace(
        state_dir=state_dir,
        instance_id="company_context",
        artifact=PackageIdentity(
            "serafima-company-context",
            "0.1.0",
            "serafima_company_context",
            "editable",
            "a" * 64,
            None,
        ),
    )


@pytest.mark.asyncio
async def test_priority_budget_and_traversal_protection(tmp_path: Path) -> None:
    knowledge = tmp_path / "knowledge"
    (knowledge / "company").mkdir(parents=True)
    (knowledge / "projects" / "sample-web").mkdir(parents=True)
    (knowledge / "projects" / "other-service").mkdir(parents=True)
    (tmp_path / "secret.md").write_text("SECRET DATA", encoding="utf-8")

    (knowledge / "company" / "arch.md").write_text(
        "Все сервисы используют единый формат ошибок.", encoding="utf-8"
    )
    (knowledge / "projects" / "sample-web" / "gotchas.md").write_text(
        "В sample-web ретраи заморожены до релиза.", encoding="utf-8"
    )
    (knowledge / "projects" / "other-service" / "notes.md").write_text(
        "Чужой сервис.", encoding="utf-8"
    )

    plugin = create(
        {"knowledge_dir": str(knowledge), "default_max_chars": 8000},
        _env(tmp_path / "state"),
    )
    await plugin.open()
    try:
        assert len(plugin.contributions) == 3

        await plugin.provides["context.rules.upsert.v1"](
            {
                "request_id": "r1",
                "rule_id": "rule-global",
                "scope_kind": "global",
                "text": "Не пиши замечания к стилю форматирования.",
            },
            CTX,
        )
        await plugin.provides["context.rules.upsert.v1"](
            {
                "request_id": "r2",
                "rule_id": "rule-project",
                "scope_kind": "project",
                "project_key": "sample-web",
                "text": "Всегда проверяй идемпотентность consumer-а.",
            },
            CTX,
        )

        resolved = await plugin.provides["context.resolve.v1"](
            {
                "scope": {"task_kind": "mr_review", "project_key": "sample-web"},
                "query": "ретраи",
            },
            CTX,
        )
        kinds = [item["kind"] for item in resolved["blocks"]]
        refs = [item["source_ref"] for item in resolved["blocks"]]
        assert kinds == ["owner_rule", "owner_rule", "project_doc", "company_doc"]
        assert refs[0] == "rule:rule-project"
        assert "projects/other-service/notes.md" not in refs
        assert resolved["applied_rule_ids"] == ["rule-project", "rule-global"]
        assert resolved["truncated"] is False

        with pytest.raises(ServiceError) as bad_scope:
            await plugin.provides["context.resolve.v1"](
                {"scope": {"task_kind": "mr_review", "project_key": "../../secret"}},
                CTX,
            )
        assert bad_scope.value.code == "bad_request"

        tight = await plugin.provides["context.resolve.v1"](
            {
                "scope": {"task_kind": "mr_review", "project_key": "sample-web"},
                "max_chars": 90,
            },
            CTX,
        )
        assert tight["truncated"] is True
        assert len(tight["blocks"]) == 1
        assert tight["blocks"][0]["source_ref"] == "rule:rule-project"
    finally:
        await plugin.close()


@pytest.mark.asyncio
async def test_sqlite_persistence_toggle_and_assistant_collect_contract(
    tmp_path: Path,
) -> None:
    state_dir = tmp_path / "state"
    plugin = create({}, _env(state_dir))
    await plugin.open()
    await plugin.provides["context.rules.upsert.v1"](
        {
            "request_id": "req-up",
            "rule_id": "r-keep",
            "scope_kind": "global",
            "text": "Всегда отвечай коротко с опорой на факты.",
            "enabled": True,
        },
        CTX,
    )
    await plugin.provides["context.rules.upsert.v1"](
        {
            "request_id": "req-off",
            "rule_id": "r-off",
            "scope_kind": "global",
            "text": "Отключённое правило.",
            "enabled": True,
        },
        CTX,
    )
    toggled = await plugin.provides["context.rules.toggle.v1"](
        {"request_id": "req-tog", "rule_id": "r-off", "enabled": False},
        CTX,
    )
    assert toggled["rule"]["enabled"] is False
    # Same-payload idempotent replay returns cached response; conflicting payload fails.
    assert (
        await plugin.provides["context.rules.toggle.v1"](
            {"request_id": "req-tog", "rule_id": "r-off", "enabled": False},
            CTX,
        )
    )["rule"]["enabled"] is False
    with pytest.raises(ServiceError) as conflict:
        await plugin.provides["context.rules.toggle.v1"](
            {"request_id": "req-tog", "rule_id": "r-off", "enabled": True},
            CTX,
        )
    assert conflict.value.code == "request_id_conflict"
    await plugin.close()

    reopened = create({}, _env(state_dir))
    await reopened.open()
    try:
        listed = await reopened.provides["context.rules.list.v1"](
            {"include_disabled": False}, CTX
        )
        assert [item["rule_id"] for item in listed["rules"]] == ["r-keep"]

        collected = await reopened.provides["assistant.context.collect.v1"](
            {
                "conversation_ref": {
                    "provider_instance_id": "assistant",
                    "conversation_id": "default",
                },
                "turn_id": "t1",
                "query": "отвечай коротко",
                "max_chars": 4000,
            },
            CTX,
        )
        validate_sc_collect_output(collected, "output")
        refs = [item["source_ref"] for item in collected["blocks"]]
        assert refs[0] == "rule:r-keep"
        assert "rule:r-off" not in refs
    finally:
        await reopened.close()


@pytest.mark.asyncio
async def test_collect_ranks_bundled_skills_blocks_symlink_escape_and_oversized(
    tmp_path: Path,
) -> None:
    knowledge = tmp_path / "knowledge"
    skills = knowledge / "skills"
    (skills / "evil").mkdir(parents=True)
    outside = tmp_path / "outside-secret.md"
    outside.write_text("SECRET_TOKEN=leaked", encoding="utf-8")
    (skills / "evil" / "SKILL.md").symlink_to(outside)

    (skills / "big").mkdir(parents=True)
    (skills / "big" / "SKILL.md").write_text("x" * 200_000, encoding="utf-8")

    (skills / "crlf-skill").mkdir(parents=True)
    (skills / "crlf-skill" / "SKILL.md").write_bytes(
        b"---\r\nname: crlf-skill\r\ndescription: Windows CRLF test\r\n---\r\n\r\nBody ok.\r\n"
    )

    plugin = create({"knowledge_dir": str(knowledge)}, _env(tmp_path / "proc-state"))
    await plugin.open()
    try:
        assert "procedures_skills" not in plugin.optional_requires
        await plugin.provides["context.rules.upsert.v1"](
            {
                "request_id": "r-p1",
                "rule_id": "rule-top",
                "scope_kind": "global",
                "text": "Сверь MR с правилом.",
            },
            CTX,
        )
        out = await plugin.provides["assistant.context.collect.v1"](
            {
                "conversation_ref": {
                    "provider_instance_id": "assistant",
                    "conversation_id": "default",
                },
                "turn_id": "t2",
                "query": "Разбери MR и Jira crlf-skill",
                "max_chars": 8000,
            },
            CTX,
        )
        validate_sc_collect_output(out, "output")
        refs = [b["source_ref"] for b in out["blocks"]]
        joined = "\n".join(b["text"] for b in out["blocks"])
        assert refs[0] == "rule:rule-top"
        assert "procedure:evil" not in refs
        assert "SECRET_TOKEN=leaked" not in joined
        assert "procedure:big" not in refs
        assert "procedure:crlf-skill" in refs
        assert "---" not in next(
            b["text"]
            for b in out["blocks"]
            if b["source_ref"] == "procedure:crlf-skill"
        )
        assert "procedure:mr-jira-triage" in refs
        assert refs.index("procedure:mr-jira-triage") < refs.index(
            "procedure:short-brief"
        )
    finally:
        await plugin.close()


@pytest.mark.asyncio
async def test_collect_infers_project_from_gitlab_url_and_known_keys(
    tmp_path: Path,
) -> None:
    knowledge = tmp_path / "knowledge"
    (knowledge / "projects" / "sample-web").mkdir(parents=True)
    (knowledge / "projects" / "sample-web" / "notes.md").write_text(
        "В sample-web таблицы блокируются без lock_timeout.", encoding="utf-8"
    )
    plugin = create({"knowledge_dir": str(knowledge)}, _env(tmp_path / "state"))
    await plugin.open()
    try:
        await plugin.provides["context.rules.upsert.v1"](
            {
                "request_id": "r-proj",
                "rule_id": "rule-web",
                "scope_kind": "project",
                "project_key": "sample-web",
                "text": "Всегда проверяй lock_timeout.",
            },
            CTX,
        )
        collected = await plugin.provides["assistant.context.collect.v1"](
            {
                "conversation_ref": {
                    "provider_instance_id": "assistant",
                    "conversation_id": "default",
                },
                "turn_id": "t-url",
                "query": "Разбери https://git.example/team/sample-web/-/merge_requests/42",
                "max_chars": 4000,
            },
            CTX,
        )
        refs = [b["source_ref"] for b in collected["blocks"]]
        assert "rule:rule-web" in refs
        assert "projects/sample-web/notes.md" in refs

        k8s_proj = knowledge / "projects" / "k8s"
        k8s_proj.mkdir(parents=True)
        (k8s_proj / "infra.md").write_text("Кластер ingress-nginx.", encoding="utf-8")
        k8s_out = await plugin.provides["assistant.context.collect.v1"](
            {
                "conversation_ref": {
                    "provider_instance_id": "assistant",
                    "conversation_id": "default",
                },
                "turn_id": "t-k8s",
                "query": "Посмотри задачу K8S-12",
                "max_chars": 4000,
            },
            CTX,
        )
        assert "projects/k8s/infra.md" in [b["source_ref"] for b in k8s_out["blocks"]]
    finally:
        await plugin.close()


@pytest.mark.asyncio
async def test_collect_merges_memory_pack_and_degrades_gracefully(
    tmp_path: Path,
) -> None:
    fail_memory = False
    appended_rules: list[dict] = []

    async def call_stub(alias: str, payload: dict, context: object) -> dict:
        if alias == "memory_append":
            if fail_memory:
                raise ServiceError("unavailable", "ledger down", {})
            appended_rules.append(payload)
            return {
                "unit": {
                    "unit_id": f"u-sync-{len(appended_rules)}",
                    "seq": len(appended_rules),
                },
                "deduplicated": False,
            }
        assert alias == "memory_query"
        if fail_memory:
            raise ServiceError("unavailable", "memory down", {})
        return {
            "engine_id": "engine_a_fts5_v1",
            "as_of_seq": 3,
            "token_budget": payload["token_budget"],
            "tokens_used": 10,
            "items": [
                {
                    "priority": "P0_RULE",
                    "text": "Дубль правила из company-context",
                    "token_count": 4,
                    "unit_ids": ["u-sync-1"],
                    "source_uris": ["company-context://rule/r-sync-1"],
                    "occurred_at": 1_700_000_000_000,
                    "trust_tier": "user_explicit",
                    "score": 2.0,
                },
                {
                    "priority": "P0_RULE",
                    "text": "Всегда проверяй идемпотентность платежей",
                    "token_count": 6,
                    "unit_ids": ["u-mem-rule"],
                    "source_uris": ["ui://rule"],
                    "occurred_at": 1_700_000_000_000,
                    "trust_tier": "user_explicit",
                    "score": 2.0,
                },
                {
                    "priority": "P2_VERBATIM",
                    "text": "TICK-802 исправлен через redis lock",
                    "token_count": 4,
                    "unit_ids": ["u-mem-obs"],
                    "source_uris": ["https://git.example/mr/1"],
                    "occurred_at": 1_700_000_000_000,
                    "trust_tier": "system_of_record",
                    "score": 0.5,
                },
            ],
            "dropped_candidates": 0,
            "recall_tag": "serafima:recall:engine_a_fts5_v1:seq=3",
        }

    env = _env(tmp_path / "state")
    env.call = call_stub  # type: ignore[attr-defined]
    env.has_binding = lambda alias: alias in {"memory_query", "memory_append"}  # type: ignore[attr-defined]
    plugin = create({"default_max_chars": 4000}, env)
    await plugin.open()
    try:
        await plugin.provides["context.rules.upsert.v1"](
            {
                "request_id": "req-sync-1",
                "rule_id": "r-sync-1",
                "scope_kind": "global",
                "text": "Синхронизируемое правило",
                "enabled": True,
            },
            CTX,
        )
        assert len(appended_rules) == 1
        assert appended_rules[0]["unit_type"] == "rule"
        assert appended_rules[0]["source_uri"] == "company-context://rule/r-sync-1"

        await plugin.provides["context.rules.toggle.v1"](
            {
                "request_id": "req-sync-2",
                "rule_id": "r-sync-1",
                "enabled": False,
            },
            CTX,
        )
        assert len(appended_rules) == 2
        assert appended_rules[1]["unit_type"] == "tombstone"
        assert appended_rules[1]["target_unit_id"] == "u-sync-1"

        collected = await plugin.provides["assistant.context.collect.v1"](
            {
                "conversation_ref": {
                    "provider_instance_id": "assistant",
                    "conversation_id": "default",
                },
                "turn_id": "t-mem",
                "query": "TICK-802 платежи",
                "max_chars": 4000,
            },
            CTX,
        )
        validate_sc_collect_output(collected, "output")
        refs = [b["source_ref"] for b in collected["blocks"]]
        assert "memory:P0_RULE:u-sync-1" not in refs
        assert refs[0] == "memory:P0_RULE:u-mem-rule"
        assert "memory:P2_VERBATIM:u-mem-obs" in refs
        assert (
            "serafima:recall:engine_a_fts5_v1:seq=3" in collected["blocks"][0]["text"]
        )

        fail_memory = True
        await plugin.provides["context.rules.upsert.v1"](
            {
                "request_id": "req-sync-3",
                "rule_id": "r-sync-2",
                "scope_kind": "global",
                "text": "Работает при недоступной памяти",
                "enabled": True,
            },
            CTX,
        )
        degraded = await plugin.provides["assistant.context.collect.v1"](
            {
                "conversation_ref": {
                    "provider_instance_id": "assistant",
                    "conversation_id": "default",
                },
                "turn_id": "t-mem-fail",
                "query": "TICK-802",
                "max_chars": 4000,
            },
            CTX,
        )
        assert [b["source_ref"] for b in degraded["blocks"]][0] == "rule:r-sync-2"

        # Disabling a synced rule fails closed when memory tombstone append fails.
        fail_memory = False
        await plugin.provides["context.rules.upsert.v1"](
            {
                "request_id": "req-sync-4",
                "rule_id": "r-sync-3",
                "scope_kind": "global",
                "text": "Правило для проверки отзыва",
                "enabled": True,
            },
            CTX,
        )
        fail_memory = True
        with pytest.raises(ServiceError) as sync_err:
            await plugin.provides["context.rules.toggle.v1"](
                {
                    "request_id": "req-sync-5",
                    "rule_id": "r-sync-3",
                    "enabled": False,
                },
                CTX,
            )
        assert sync_err.value.code == "memory_sync_failed"
    finally:
        await plugin.close()


@pytest.mark.asyncio
async def test_knowledge_dir_skills_load_and_override_bundled(tmp_path: Path) -> None:
    knowledge_dir = tmp_path / "knowledge"
    skill_dir = knowledge_dir / "skills" / "short-brief"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        "---\nname: short-brief\ndescription: Custom override\n---\n\nAlways answer in one line.\n",
        encoding="utf-8",
    )
    custom_dir = knowledge_dir / "skills" / "sql-audit"
    custom_dir.mkdir(parents=True)
    (custom_dir / "SKILL.md").write_text(
        "---\nname: sql-audit\ndescription: Check migrations for locks\n---\n\nCheck ACCESS EXCLUSIVE locks.\n",
        encoding="utf-8",
    )
    plugin = create({"knowledge_dir": str(knowledge_dir)}, _env(tmp_path / "state"))
    await plugin.open()
    try:
        out = await plugin.provides["assistant.context.collect.v1"](
            {
                "conversation_ref": {
                    "provider_instance_id": "assistant",
                    "conversation_id": "default",
                },
                "turn_id": "t-skill",
                "query": "sql-audit migration",
                "max_chars": 4000,
            },
            CTX,
        )
        by_ref = {b["source_ref"]: b["text"] for b in out["blocks"]}
        assert "Always answer in one line." in by_ref["procedure:short-brief"]
        assert "ACCESS EXCLUSIVE" in by_ref["procedure:sql-audit"]
    finally:
        await plugin.close()
