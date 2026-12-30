from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

Identifier = Annotated[int, Field(gt=0)]
Sha = Annotated[str, Field(pattern=r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")]


class ApiModel(BaseModel):
    model_config = ConfigDict(extra="ignore", strict=True)


class ProjectData(ApiModel):
    id: Identifier


class ActorId(ApiModel):
    id: Identifier


class UserData(ActorId):
    username: Annotated[str, Field(min_length=1)]


class DiffRefs(ApiModel):
    base_sha: Sha
    start_sha: Sha
    head_sha: Sha


class PipelineData(ApiModel):
    id: Identifier
    project_id: Identifier | None = None
    sha: Sha
    status: str
    ref: str | None = None
    source: str | None = None
    web_url: str | None = None
    updated_at: str | None = None


class MrParticipants(ApiModel):
    author: ActorId | None = None
    assignees: list[ActorId] = Field(default_factory=list)
    reviewers: list[ActorId] = Field(default_factory=list)


class MergeRequestData(MrParticipants):
    id: Identifier
    iid: Identifier
    project_id: Identifier
    source_project_id: Identifier | None
    target_project_id: Identifier
    sha: Sha
    title: str
    description: str | None
    state: str
    web_url: str
    diff_refs: DiffRefs | None
    head_pipeline: PipelineData | None = None
    source_branch: str | None = None


class VersionData(ApiModel):
    id: Identifier
    merge_request_id: Identifier
    base_commit_sha: Sha
    start_commit_sha: Sha
    head_commit_sha: Sha
    state: str
    real_size: str


class FileData(ApiModel):
    old_path: str
    new_path: str
    new_file: bool
    deleted_file: bool
    renamed_file: bool
    diff: str = ""
    collapsed: bool | None = None
    too_large: bool | None = None
    generated_file: bool | None = None
    a_mode: str | None = None
    b_mode: str | None = None


class VersionDetail(VersionData):
    diffs: list[FileData]


class PositionData(ApiModel):
    base_sha: Sha | None = None
    start_sha: Sha | None = None
    head_sha: Sha | None = None
    old_path: str | None = None
    new_path: str | None = None
    old_line: Identifier | None = None
    new_line: Identifier | None = None
    position_type: str | None = None


class NoteData(ApiModel):
    id: Identifier
    body: str
    created_at: str
    updated_at: str
    system: bool
    resolved: bool | None = None
    resolvable: bool | None = None
    position: PositionData | None = None


class DiscussionData(ApiModel):
    id: str
    individual_note: bool
    notes: list[NoteData]


class LabelData(ApiModel):
    id: Identifier
    name: str
