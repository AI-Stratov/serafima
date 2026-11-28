from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

Side = Literal["old", "new"]


@dataclass(frozen=True, slots=True)
class Revision:
    project_id: int
    mr_iid: int
    source_project_id: int | None
    target_project_id: int
    version_id: int
    base_sha: str
    start_sha: str
    head_sha: str


@dataclass(frozen=True, slots=True)
class SourceBlob:
    side: Side
    path: str
    project_id: int | None
    commit_sha: str
    data: bytes | None
    sha256: str | None
    error: str | None = None


@dataclass(frozen=True, slots=True)
class ChangedFile:
    old_path: str
    new_path: str
    new_file: bool
    deleted_file: bool
    renamed_file: bool
    patch: str
    collapsed: bool | None = None
    too_large: bool | None = None
    generated: bool | None = None
    a_mode: str | None = None
    b_mode: str | None = None


@dataclass(frozen=True, slots=True)
class DiffPosition:
    base_sha: str | None
    start_sha: str | None
    head_sha: str | None
    old_path: str | None
    new_path: str | None
    old_line: int | None
    new_line: int | None
    position_type: str | None


@dataclass(frozen=True, slots=True)
class DiscussionNote:
    id: int
    body: str
    created_at: str
    updated_at: str
    system: bool
    resolved: bool | None
    resolvable: bool | None
    position: DiffPosition | None


@dataclass(frozen=True, slots=True)
class Discussion:
    id: str
    individual_note: bool
    notes: tuple[DiscussionNote, ...]


@dataclass(frozen=True, slots=True)
class Pipeline:
    id: int
    project_id: int | None
    sha: str
    ref: str | None
    status: str
    source: str | None = None
    web_url: str | None = None
    updated_at: str | None = None


@dataclass(frozen=True, slots=True)
class Snapshot:
    snapshot_id: str
    instance_url: str
    web_url: str
    title: str
    description: str
    state: str
    revision: Revision
    observed_at: str
    files: tuple[ChangedFile, ...]
    sources: tuple[SourceBlob, ...]
    discussions: tuple[Discussion, ...]
    pipelines: tuple[Pipeline, ...]
    project_labels: tuple[str, ...]
    limitations: tuple[str, ...]
    files_complete: bool
    is_current: bool = True
    source_branch: str | None = None
