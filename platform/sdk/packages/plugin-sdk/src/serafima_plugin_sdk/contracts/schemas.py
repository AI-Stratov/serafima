"""Strict Pydantic v2 boundary schemas and JSON Schema export for plugin contracts."""

from __future__ import annotations

from typing import Literal, TypeVar, cast

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from serafima_plugin_api import ConfigError
from serafima_plugin_api.context import JsonObject

__all__ = [
    "AgentExecuteRequestSchema",
    "AgentExecuteResponseSchema",
    "EntityRefSchema",
    "MemoryContextItemSchema",
    "MemoryContextPackSchema",
    "MemoryEngineStatusSchema",
    "MemoryQueryRequestSchema",
    "MemoryUnitSchema",
    "ModelCompleteRequestSchema",
    "ModelCompleteResponseSchema",
    "ModelMessageSchema",
    "SettingsSchemaCatalog",
    "SourceSettingsSchema",
    "ToolCallSchema",
    "ToolSpecSchema",
    "export_contract_schemas",
    "validate_model",
]

ModelT = TypeVar("ModelT", bound=BaseModel)


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ToolCallSchema(_StrictModel):
    id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    arguments: dict[str, object]
    arguments_error: str | None = None
    raw_arguments: str | None = None


class ModelMessageSchema(_StrictModel):
    role: Literal["system", "user", "assistant", "tool"]
    content: str | None = None
    tool_calls: list[ToolCallSchema] | None = None
    tool_call_id: str | None = None
    reasoning_content: str | None = None

    @model_validator(mode="after")
    def _validate_role_fields(self) -> ModelMessageSchema:
        if self.role in ("system", "user"):
            if not isinstance(self.content, str) or not self.content:
                raise ValueError(f"{self.role} требует непустой content")
            if (
                self.tool_calls is not None
                or self.tool_call_id is not None
                or self.reasoning_content is not None
            ):
                raise ValueError(
                    f"{self.role} не допускает tool_calls/tool_call_id/reasoning_content"
                )
        elif self.role == "assistant":
            if self.tool_calls is None or self.tool_call_id is not None:
                raise ValueError(
                    "assistant требует tool_calls и запрещает tool_call_id"
                )
        elif self.role == "tool":
            if (
                not isinstance(self.content, str)
                or not isinstance(self.tool_call_id, str)
                or not self.tool_call_id
                or self.tool_calls is not None
                or self.reasoning_content is not None
            ):
                raise ValueError(
                    "tool требует str content, непустой tool_call_id и без tool_calls/reasoning_content"
                )
        return self


class ToolSpecSchema(_StrictModel):
    name: str = Field(min_length=1)
    description: str
    input_schema: dict[str, object]


class ModelCompleteRequestSchema(_StrictModel):
    messages: list[ModelMessageSchema] = Field(min_length=1)
    tools: list[ToolSpecSchema]
    max_output_tokens: int = Field(gt=0)


class ModelCompleteResponseSchema(_StrictModel):
    message: ModelMessageSchema
    finish_reason: Literal["stop", "tool_calls", "length", "filtered", "other"]


class AgentExecuteRequestSchema(_StrictModel):
    messages: list[ModelMessageSchema] = Field(min_length=1)
    invocation_context: dict[str, object] | None = None


class AgentExecuteResponseSchema(_StrictModel):
    text: str
    appended_messages: list[ModelMessageSchema]
    model_calls: int = Field(ge=0)
    tool_calls: int = Field(ge=0)


class EntityRefSchema(_StrictModel):
    type: str = Field(min_length=1, max_length=32)
    id: str = Field(min_length=1, max_length=200)
    raw: str = Field(min_length=1, max_length=256)


class MemoryUnitSchema(_StrictModel):
    seq: int = Field(ge=1)
    unit_id: str = Field(min_length=1, max_length=128)
    unit_type: Literal["observation", "correction", "rule", "tombstone"]
    occurred_at: int = Field(ge=0)
    observed_at: int = Field(ge=0)
    valid_until: int | None = Field(default=None, ge=0)
    trust_tier: Literal[
        "user_explicit", "system_of_record", "team_peer", "untrusted_ext"
    ]
    content_role: Literal["human_user", "human_peer", "artifact", "system_bot"]
    source_system: str = Field(min_length=1, max_length=64)
    source_uri: str = Field(min_length=1, max_length=1024)
    external_id: str = Field(min_length=1, max_length=256)
    author_id: str | None = Field(default=None, max_length=256)
    idempotency_key: str = Field(min_length=1, max_length=128)
    content_hash: str = Field(min_length=1, max_length=128)
    target_unit_id: str | None = Field(default=None, max_length=128)
    supersedes_key: str | None = Field(default=None, max_length=256)
    entity_refs: list[EntityRefSchema] = Field(default_factory=list, max_length=64)
    provenance: dict[str, object] = Field(default_factory=dict)
    body_raw: str = Field(min_length=1, max_length=32000)


class MemoryQueryRequestSchema(_StrictModel):
    query_text: str = Field(min_length=1, max_length=2000)
    token_budget: int = Field(default=2400, ge=64, le=32000)
    as_of_ts: int | None = Field(default=None, ge=0)
    entity_hints: list[str] = Field(default_factory=list, max_length=32)
    min_trust_tier: Literal[
        "user_explicit", "system_of_record", "team_peer", "untrusted_ext"
    ] = "team_peer"
    include_conflicts: bool = True


class MemoryContextItemSchema(_StrictModel):
    priority: Literal["P0_RULE", "P1_STATE", "P2_VERBATIM", "P3_CONFLICT"]
    text: str
    token_count: int = Field(gt=0)
    occurred_at: int = Field(ge=0)
    trust_tier: Literal[
        "user_explicit", "system_of_record", "team_peer", "untrusted_ext"
    ]
    score: float
    unit_ids: list[str] = Field(min_length=1)
    source_uris: list[str] = Field(min_length=1)


class MemoryContextPackSchema(_StrictModel):
    engine_id: str
    as_of_seq: int = Field(ge=0)
    recall_tag: str
    token_budget: int = Field(ge=0)
    tokens_used: int = Field(ge=0)
    dropped_candidates: int = Field(ge=0)
    items: list[MemoryContextItemSchema]


class MemoryEngineStatusSchema(_StrictModel):
    engine_id: str
    schema_version: int = Field(ge=1)
    last_applied_seq: int = Field(ge=0)
    status: Literal["ready", "replaying", "degraded", "failed"]
    config_hash: str


class SourceSettingsSchema(_StrictModel):
    instance_id: str
    queries: list[dict[str, object]]
    commands: list[dict[str, object]]
    cabinet_views: list[dict[str, object]]
    settings: list[dict[str, object]]


class SettingsSchemaCatalog(_StrictModel):
    schema_version: Literal[1]
    host_epoch: str
    catalog_revision: str
    sources: list[SourceSettingsSchema]


_EXPORTED_MODELS: dict[str, type[BaseModel]] = {
    "model.complete.request": ModelCompleteRequestSchema,
    "model.complete.response": ModelCompleteResponseSchema,
    "agent.execute.request": AgentExecuteRequestSchema,
    "agent.execute.response": AgentExecuteResponseSchema,
    "memory.unit": MemoryUnitSchema,
    "memory.query.request": MemoryQueryRequestSchema,
    "memory.context.pack": MemoryContextPackSchema,
    "memory.engine.status": MemoryEngineStatusSchema,
    "settings.schema.catalog": SettingsSchemaCatalog,
}


def validate_model(
    model_cls: type[ModelT], payload: object, where: str = "payload"
) -> ModelT:
    try:
        return model_cls.model_validate(payload)
    except ValidationError as exc:
        raise ConfigError(f"{where}: ошибка схемы: {exc}") from exc


def export_contract_schemas() -> dict[str, JsonObject]:
    return {
        name: cast(JsonObject, model.model_json_schema())
        for name, model in _EXPORTED_MODELS.items()
    }
