"""Clean personal assistant server profile without coding or workspace packages."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from copy import deepcopy

from serafima_plugin_api import ConfigError, JsonObject

from composition._types import Provider, entry

FORBIDDEN_PERSONAL_DISTRIBUTIONS = frozenset(
    {
        "serafima-work",
        "serafima-workspace",
        "serafima-workspace-ui",
        "serafima-cabinet-ui",
        "serafima-orchestration-change",
        "serafima-orchestration-single",
        "serafima-runner-bridge",
        "serafima-tools-work-report",
        "serafima-tools-work-change",
        "serafima-verify-change",
        "serafima-verify-repo",
        "serafima-executor",
    }
)

DEFAULT_ASSISTANT_LIMITS: dict[str, int] = {
    "max_history_turns": 20,
    "max_context_chars": 16000,
    "max_prepared_chars": 64000,
    "max_active_conversations": 8,
}

DEFAULT_AGENT_LIMITS: dict[str, int] = {
    "max_model_calls": 12,
    "max_tool_calls": 12,
    "max_output_tokens": 4096,
}


def _build_failure_areas(
    plugins: list[JsonObject],
    *,
    extra_isolated_ids: Sequence[str] = (),
) -> JsonObject | None:
    present_ids = [str(row["id"]) for row in plugins]
    isolated: list[str] = [
        name for name in ("jira", "confluence", "voice_bridge") if name in present_ids
    ]
    for name in extra_isolated_ids:
        if name in present_ids and name not in isolated:
            isolated.append(name)
    if not isolated:
        return None
    isolated_set = set(isolated)
    core_ids = [name for name in present_ids if name not in isolated_set]
    areas: list[JsonObject] = [
        {
            "area_id": "core",
            "instance_ids": core_ids,
            "critical_instance_ids": core_ids,
        }
    ]
    for name in isolated:
        areas.append(
            {
                "area_id": name,
                "instance_ids": [name],
                "critical_instance_ids": [name],
            }
        )
    return {
        "primary_area_id": "core",
        "areas": areas,
    }


def build_personal_assistant_profile(
    *,
    model: Provider,
    gateway_config: JsonObject,
    gitlab_config: JsonObject | None = None,
    company_context_config: JsonObject | None = None,
    suggestions_config: JsonObject | None = None,
    jira_config: JsonObject | None = None,
    confluence_config: JsonObject | None = None,
    voice_bridge_config: JsonObject | None = None,
    memory_ledger_config: JsonObject | None = None,
    memory_engine_config: JsonObject | None = None,
    extra_plugins: Sequence[tuple[str, Provider]] | None = None,
    assistant_limits: Mapping[str, int] | None = None,
    agent_limits: Mapping[str, int] | None = None,
    include_procedures: bool = True,
    include_memory: bool = True,
    use_personal_gateway: bool = True,
) -> JsonObject:
    if model.distribution in FORBIDDEN_PERSONAL_DISTRIBUTIONS:
        raise ConfigError("Модель не может принадлежать замороженному кодинг-контуру")

    resolved_assistant_limits = dict(assistant_limits or DEFAULT_ASSISTANT_LIMITS)
    resolved_agent_limits = dict(agent_limits or DEFAULT_AGENT_LIMITS)

    if include_procedures and include_memory:
        company_context_factory = (
            "serafima_company_context.plugin:create_with_procedures_and_memory"
        )
    elif include_procedures:
        company_context_factory = (
            "serafima_company_context.plugin:create_with_procedures"
        )
    elif include_memory:
        company_context_factory = "serafima_company_context.plugin:create_with_memory"
    else:
        company_context_factory = "serafima_company_context.plugin:create"
    company_context_wiring: dict[str, str] = {}
    if include_procedures:
        company_context_wiring["procedures_skills"] = "procedures"
    if include_memory:
        company_context_wiring["memory_query"] = "memory_engine"
        company_context_wiring["memory_append"] = "memory_ledger"

    plugins: list[JsonObject] = [entry("model", model)]
    if include_procedures:
        plugins.append(
            entry(
                "procedures",
                Provider(
                    "serafima-procedures",
                    "serafima_procedures.plugin:create_assistant",
                    {},
                ),
            )
        )
    if include_memory:
        plugins.extend(
            [
                entry(
                    "memory_ledger",
                    Provider(
                        "serafima-memory-ledger",
                        "serafima_memory_ledger.plugin:create",
                        dict(memory_ledger_config or {}),
                    ),
                ),
                entry(
                    "memory_engine",
                    Provider(
                        "serafima-memory-engine-fts",
                        "serafima_memory_engine_fts.plugin:create",
                        dict(memory_engine_config or {}),
                    ),
                    {
                        "ledger_read_batch": "memory_ledger",
                        "ledger_cursor_get": "memory_ledger",
                        "ledger_cursor_update": "memory_ledger",
                        "ledger_revoke": "memory_ledger",
                        "ledger_redact": "memory_ledger",
                    },
                ),
            ]
        )
    resolved_gateway_config = dict(gateway_config)
    gitlab_conn_env = (
        gitlab_config.get("connection_dir_env") if gitlab_config is not None else None
    )
    jira_conn_env = (
        jira_config.get("connection_dir_env") if jira_config is not None else None
    )
    confluence_conn_env = (
        confluence_config.get("connection_dir_env")
        if confluence_config is not None
        else None
    )
    voice_conn_env = (
        voice_bridge_config.get("connection_dir_env")
        if voice_bridge_config is not None
        else None
    )
    has_managed_conn = any(
        isinstance(item, str)
        for item in (
            gitlab_conn_env,
            jira_conn_env,
            confluence_conn_env,
            voice_conn_env,
        )
    )
    if not use_personal_gateway and has_managed_conn:
        raise ConfigError(
            "use_personal_gateway=False несовместим с managed connection_dir_env"
        )

    if use_personal_gateway and include_memory:
        suggestions_factory = (
            "serafima_suggestions.plugin:create_with_context_rules_push_and_memory"
        )
    elif use_personal_gateway:
        suggestions_factory = (
            "serafima_suggestions.plugin:create_with_context_rules_and_push"
        )
    elif include_memory:
        suggestions_factory = (
            "serafima_suggestions.plugin:create_with_context_rules_and_memory"
        )
    else:
        suggestions_factory = "serafima_suggestions.plugin:create_with_context_rules"
    suggestions_wiring: dict[str, str] = {"company_context_upsert": "company_context"}
    if use_personal_gateway:
        suggestions_wiring["feed_push"] = "gateway"
    if include_memory:
        suggestions_wiring["memory_append"] = "memory_ledger"

    plugins.extend(
        [
            entry(
                "company_context",
                Provider(
                    "serafima-company-context",
                    company_context_factory,
                    dict(company_context_config or {}),
                ),
                company_context_wiring,
            ),
            entry(
                "suggestions",
                Provider(
                    "serafima-suggestions",
                    suggestions_factory,
                    dict(suggestions_config or {}),
                ),
                suggestions_wiring,
            ),
        ]
    )
    router_providers: list[JsonObject] = [
        {
            "alias": "suggestions",
            "optional": False,
            "tool_names": ["suggestions_feed_read"],
        }
    ]
    router_wiring: dict[str, str] = {
        "suggestions_list": "suggestions",
        "suggestions_call": "suggestions",
    }
    catalog_instances = ["suggestions", "company_context"]
    if include_memory:
        router_providers.append(
            {
                "alias": "memory",
                "optional": False,
                "tool_names": ["memory_query", "memory_inspect_entity"],
            }
        )
        router_wiring.update(
            {"memory_list": "memory_engine", "memory_call": "memory_engine"}
        )
        catalog_instances.extend(["memory_ledger", "memory_engine"])

    if gitlab_config is not None:
        if isinstance(gitlab_conn_env, str):
            if jira_config is not None and include_memory:
                gitlab_factory = (
                    "serafima_gitlab.managed:create_assistant_with_jira_and_memory"
                )
            elif jira_config is not None:
                gitlab_factory = "serafima_gitlab.managed:create_assistant_with_jira"
            elif include_memory:
                gitlab_factory = "serafima_gitlab.managed:create_assistant_with_memory"
            else:
                gitlab_factory = "serafima_gitlab.managed:create_assistant"
            gitlab_wiring: dict[str, str] = {
                "analysis_model": "model",
                "review_model": "model",
                "company_context": "company_context",
                "suggestions_publish": "suggestions",
                "suggestions_task": "suggestions",
                "suggestions_reconcile": "suggestions",
            }
            if jira_config is not None:
                gitlab_wiring["issue_context"] = "jira"
            if include_memory:
                gitlab_wiring["memory_append"] = "memory_ledger"
            catalog_instances.append("gitlab")
        else:
            gitlab_factory = "serafima_gitlab.plugin:create"
            gitlab_wiring = {
                "analysis_model": "model",
                "review_model": "model",
            }
        plugins.append(
            entry(
                "gitlab",
                Provider(
                    "serafima-integration-gitlab",
                    gitlab_factory,
                    dict(gitlab_config),
                ),
                gitlab_wiring,
            )
        )
        router_providers.insert(
            0,
            {
                "alias": "gitlab",
                "optional": False,
                "tool_names": ["gitlab_mr_analyze"],
            },
        )
        router_wiring.update({"gitlab_list": "gitlab", "gitlab_call": "gitlab"})

    if jira_config is not None:
        jira_factory = (
            "serafima_jira.plugin:create_assistant_with_context_and_memory"
            if include_memory
            else "serafima_jira.plugin:create_assistant_with_context"
        )
        jira_wiring: dict[str, str] = {
            "suggestions_publish": "suggestions",
            "suggestions_task": "suggestions",
            "suggestions_resolve": "suggestions",
            "suggestions_reconcile": "suggestions",
            "company_context": "company_context",
            "critic_model": "model",
        }
        if include_memory:
            jira_wiring["memory_append"] = "memory_ledger"
        plugins.append(
            entry(
                "jira",
                Provider(
                    "serafima-integration-jira",
                    jira_factory,
                    dict(jira_config),
                ),
                jira_wiring,
            )
        )
        router_providers.append(
            {
                "alias": "jira",
                "optional": True,
                "tool_names": ["jira_issue_get", "jira_search"],
            }
        )
        router_wiring.update({"jira_list": "jira", "jira_call": "jira"})
        catalog_instances.append("jira")

    if confluence_config is not None:
        confluence_factory = (
            "serafima_confluence.plugin:create_assistant_with_memory"
            if include_memory
            else "serafima_confluence.plugin:create_assistant"
        )
        confluence_wiring: dict[str, str] = (
            {"memory_append": "memory_ledger"} if include_memory else {}
        )
        plugins.append(
            entry(
                "confluence",
                Provider(
                    "serafima-integration-confluence",
                    confluence_factory,
                    dict(confluence_config),
                ),
                confluence_wiring,
            )
        )
        router_providers.append(
            {
                "alias": "confluence",
                "optional": True,
                "tool_names": ["confluence_page_read", "confluence_search"],
            }
        )
        router_wiring.update(
            {"confluence_list": "confluence", "confluence_call": "confluence"}
        )
        catalog_instances.append("confluence")

    if voice_bridge_config is not None:
        plugins.append(
            entry(
                "voice_bridge",
                Provider(
                    "serafima-bridge-stackchan",
                    "serafima_bridge_stackchan.plugin:create_with_tts",
                    dict(voice_bridge_config),
                ),
                {
                    "suggestions_feed": "suggestions",
                    "assistant_ensure": "assistant",
                    "assistant_submit": "assistant",
                    "assistant_get": "assistant",
                },
            )
        )
        catalog_instances.append("voice_bridge")

    if use_personal_gateway:
        if isinstance(gitlab_conn_env, str):
            resolved_gateway_config.setdefault(
                "gitlab_connection_dir_env", gitlab_conn_env
            )
        if isinstance(jira_conn_env, str):
            resolved_gateway_config.setdefault("jira_connection_dir_env", jira_conn_env)
        if isinstance(confluence_conn_env, str):
            resolved_gateway_config.setdefault(
                "confluence_connection_dir_env", confluence_conn_env
            )
        if isinstance(voice_conn_env, str):
            resolved_gateway_config.setdefault(
                "voice_connection_dir_env", voice_conn_env
            )
        gateway_factory = (
            "serafima_client_gateway.plugin:create_ui_text_personal_assistant"
        )
    else:
        gateway_factory = "serafima_client_gateway.plugin:create_ui_text_sc"

    plugins.extend(
        [
            entry(
                "tools_router",
                Provider(
                    "serafima-tools-router",
                    "serafima_tools_router.available:create",
                    {"providers": router_providers},
                ),
                router_wiring,
            ),
            entry(
                "agent",
                Provider(
                    "serafima-agent-basic",
                    "serafima_agent_basic.plugin:create_available",
                    resolved_agent_limits,
                ),
                {
                    "model": "model",
                    "tools_list": "tools_router",
                    "tools_call": "tools_router",
                },
            ),
            entry(
                "assistant",
                Provider(
                    "serafima-assistant",
                    "serafima_assistant.plugin:create_chat_v1",
                    resolved_assistant_limits,
                ),
                {
                    "agent": "agent",
                    "context": "company_context",
                    "delivery_offer": "gateway",
                    "delivery_lookup": "gateway",
                    "process": "assistant",
                },
            ),
            entry(
                "ui_catalog",
                Provider(
                    "serafima-ui-catalog",
                    "serafima_ui_catalog.plugin:create",
                    {"instance_ids": catalog_instances},
                ),
            ),
            entry(
                "gateway",
                Provider(
                    "serafima-client-gateway",
                    gateway_factory,
                    resolved_gateway_config,
                ),
                {
                    "catalog_read": "ui_catalog",
                    "catalog_query": "ui_catalog",
                    "catalog_command": "ui_catalog",
                    "catalog_docs_read": "ui_catalog",
                    "self_dispatch": "gateway",
                    "assistant_ensure": "assistant",
                    "assistant_submit": "assistant",
                    "assistant_cancel": "assistant",
                    "assistant_get": "assistant",
                    "assistant_history": "assistant",
                },
            ),
        ]
    )

    seen_ids = {str(row["id"]) for row in plugins}
    extra_isolated_ids: list[str] = []
    if extra_plugins is not None:
        for item in extra_plugins:
            if not isinstance(item, tuple) or len(item) != 2:
                raise ConfigError(
                    "extra_plugins должен содержать пары (instance_id, Provider)"
                )
            instance_id, provider = item
            if not isinstance(instance_id, str) or not instance_id.strip():
                raise ConfigError(
                    "instance_id в extra_plugins должен быть непустой строкой"
                )
            if not isinstance(provider, Provider):
                raise ConfigError(
                    f"Плагин {instance_id} в extra_plugins должен передаваться как Provider"
                )
            if instance_id in seen_ids:
                raise ConfigError(
                    f"Дублирующийся id плагина {instance_id} в extra_plugins"
                )
            if provider.distribution in FORBIDDEN_PERSONAL_DISTRIBUTIONS:
                raise ConfigError(
                    f"Пакет {provider.distribution} из замороженного кодинг-контура запрещён в personal_assistant"
                )
            seen_ids.add(instance_id)
            extra_isolated_ids.append(instance_id)
            plugins.append(entry(instance_id, provider))

    for row in plugins:
        dist = row.get("distribution")
        if isinstance(dist, str) and dist in FORBIDDEN_PERSONAL_DISTRIBUTIONS:
            raise ConfigError(
                f"Пакет {dist} из замороженного кодинг-контура запрещён в personal_assistant"
            )

    result: JsonObject = {
        "profile_version": 1,
        "plugins": deepcopy(plugins),
    }
    failure_areas = _build_failure_areas(plugins, extra_isolated_ids=extra_isolated_ids)
    if failure_areas is not None:
        result["failure_areas"] = failure_areas
    return result
