from __future__ import annotations

import pytest
from serafima_plugin_api import ConfigError

from serafima_plugin_sdk.contracts.models import validate_complete_input
from serafima_plugin_sdk.contracts.schemas import (
    AgentExecuteRequestSchema,
    MemoryQueryRequestSchema,
    ModelCompleteRequestSchema,
    ModelCompleteResponseSchema,
    SettingsSchemaCatalog,
    export_contract_schemas,
    validate_model,
)


def test_pydantic_models_match_wire_validators_and_reject_extras() -> None:
    req_payload = {
        "messages": [
            {"role": "system", "content": "You are helpful."},
            {"role": "user", "content": "Hello"},
        ],
        "tools": [],
        "max_output_tokens": 256,
    }
    validate_complete_input(req_payload, "input")
    parsed = validate_model(ModelCompleteRequestSchema, req_payload, "input")
    assert parsed.max_output_tokens == 256

    with pytest.raises(ConfigError, match="ошибка схемы"):
        validate_model(
            ModelCompleteRequestSchema, {**req_payload, "unexpected": 1}, "input"
        )

    resp = validate_model(
        ModelCompleteResponseSchema,
        {
            "message": {"role": "assistant", "content": "Hi!", "tool_calls": []},
            "finish_reason": "stop",
        },
        "output",
    )
    assert resp.finish_reason == "stop"

    mem_q = validate_model(
        MemoryQueryRequestSchema, {"query_text": "postgres lock"}, "query"
    )
    assert mem_q.token_budget == 2400

    agent_req = validate_model(
        AgentExecuteRequestSchema,
        {"messages": [{"role": "user", "content": "ping"}]},
        "agent",
    )
    assert agent_req.invocation_context is None

    catalog = validate_model(
        SettingsSchemaCatalog,
        {
            "schema_version": 1,
            "host_epoch": "e1",
            "catalog_revision": "r1",
            "sources": [
                {
                    "instance_id": "agent",
                    "queries": [],
                    "commands": [],
                    "cabinet_views": [],
                    "settings": [],
                }
            ],
        },
        "catalog",
    )
    assert catalog.sources[0].instance_id == "agent"


def test_export_contract_schemas_returns_json_schemas() -> None:
    schemas = export_contract_schemas()
    assert {
        "model.complete.request",
        "model.complete.response",
        "agent.execute.request",
        "agent.execute.response",
        "memory.unit",
        "memory.query.request",
        "memory.context.pack",
        "memory.engine.status",
        "settings.schema.catalog",
    } <= set(schemas)
    for name, schema in schemas.items():
        assert schema.get("type") == "object", name
        assert "properties" in schema, name


def test_memory_pydantic_schemas_roundtrip_canonical_runtime_objects() -> None:
    from serafima_plugin_sdk.contracts.memory import (
        ContextItem,
        ContextPack,
        MemoryUnit,
        validate_context_pack_output,
        validate_memory_unit,
    )
    from serafima_plugin_sdk.contracts.schemas import (
        MemoryContextPackSchema,
        MemoryEngineStatusSchema,
        MemoryUnitSchema,
    )

    unit = MemoryUnit(
        seq=1,
        unit_id="u-parity-1",
        unit_type="observation",
        occurred_at=1_700_000_000_000,
        observed_at=1_700_000_000_010,
        valid_until=None,
        trust_tier="system_of_record",
        content_role="artifact",
        source_system="git",
        source_uri="https://git.example/org/app/-/merge_requests/1",
        external_id="mr-1",
        author_id="alice",
        idempotency_key="1" * 64,
        content_hash="2" * 64,
        target_unit_id=None,
        supersedes_key=None,
        entity_refs=({"type": "issue", "id": "APP-1", "raw": "APP-1"},),
        provenance={"channel": "mr"},
        body_raw="Verified lock_timeout migration.",
    )
    unit_json = unit.to_json()
    validate_memory_unit(unit_json, "unit")
    validate_model(MemoryUnitSchema, unit_json, "unit")

    pack = ContextPack(
        engine_id="engine_fts",
        as_of_seq=1,
        token_budget=2400,
        tokens_used=12,
        items=(
            ContextItem(
                priority="P2_VERBATIM",
                text="Verified lock_timeout migration.",
                token_count=12,
                unit_ids=("u-parity-1",),
                source_uris=("https://git.example/org/app/-/merge_requests/1",),
                occurred_at=1_700_000_000_000,
                trust_tier="system_of_record",
                score=0.9,
            ),
        ),
        dropped_candidates=0,
        recall_tag="serafima:recall:engine_fts:seq=1",
    )
    pack_json = pack.to_json()
    validate_context_pack_output(pack_json, "pack")
    validate_model(MemoryContextPackSchema, pack_json, "pack")

    validate_model(
        MemoryEngineStatusSchema,
        {
            "engine_id": "engine_fts",
            "schema_version": 1,
            "last_applied_seq": 1,
            "status": "ready",
            "config_hash": "a" * 64,
        },
        "status",
    )

    default_q = validate_model(
        MemoryQueryRequestSchema, {"query_text": "lock_timeout"}, "query"
    )
    assert default_q.include_conflicts is True
    assert default_q.min_trust_tier == "team_peer"

    with pytest.raises(ConfigError, match="ошибка схемы"):
        validate_model(
            ModelCompleteRequestSchema,
            {
                "messages": [{"role": "user", "content": "hi", "tool_call_id": "bad"}],
                "tools": [],
                "max_output_tokens": 16,
            },
            "input",
        )
    with pytest.raises(ConfigError, match="ошибка схемы"):
        validate_model(
            MemoryUnitSchema, {**unit_json, "source_system": "x" * 65}, "unit"
        )
    with pytest.raises(ConfigError, match="ошибка схемы"):
        validate_model(
            MemoryContextPackSchema,
            {
                **pack_json,
                "items": [{**pack_json["items"][0], "token_count": 0}],
            },
            "pack",
        )
