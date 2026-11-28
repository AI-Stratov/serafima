from __future__ import annotations

import hashlib
import re
import uuid
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import TypeVar
from urllib.parse import quote, unquote, urlsplit

from pydantic import BaseModel, ValidationError
from serafima_plugin_api import JsonObject

from ..config import GitLabConfig
from ..domain.models import (
    ChangedFile,
    DiffPosition,
    Discussion,
    DiscussionNote,
    Pipeline,
    Revision,
    Side,
    Snapshot,
    SourceBlob,
)
from ..domain.ports import SnapshotError
from .dto import (
    DiscussionData,
    LabelData,
    MergeRequestData,
    PipelineData,
    ProjectData,
    UserData,
    VersionData,
    VersionDetail,
)
from .http import GitLabHttp, ReadBudget, origin
from .storage import SnapshotStore

T = TypeVar("T", bound=BaseModel)


def validated(kind: type[T], value: object) -> T:
    try:
        return kind.model_validate(value)
    except ValidationError as exc:
        raise SnapshotError("invalid_response") from exc


def file_path(value: str) -> str:
    if (
        not value
        or value.startswith("/")
        or "\x00" in value
        or any(part in {"", ".", ".."} for part in value.split("/"))
    ):
        raise SnapshotError("invalid_response")
    return value


def version_matches(mr: MergeRequestData, version: VersionData) -> bool:
    refs = mr.diff_refs
    return refs is not None and (
        version.merge_request_id == mr.id
        and version.base_commit_sha == refs.base_sha
        and version.start_commit_sha == refs.start_sha
        and version.head_commit_sha == refs.head_sha == mr.sha
    )


class GitLabSnapshotReader:
    def __init__(
        self, config: GitLabConfig, state_dir: Path, *, http: GitLabHttp | None = None
    ) -> None:
        self.config = config
        self.http = http or GitLabHttp(config)
        self.store = SnapshotStore(state_dir, config.max_snapshot_bytes)

    async def check_connection(self) -> JsonObject:
        data, _ = await self.http.json(
            "/user", ReadBudget(self.config.max_snapshot_bytes)
        )
        user = validated(UserData, data)
        return {
            "status": "connected",
            "instance_url": self.config.base_url,
            "user_id": user.id,
            "username": user.username,
        }

    def _mr_identity(self, url: str) -> tuple[str, int]:
        try:
            parsed = urlsplit(url)
        except ValueError as exc:
            raise SnapshotError("bad_mr_url") from exc
        prefix = urlsplit(self.config.base_url).path.rstrip("/")
        if (
            origin(url) != origin(self.config.base_url)
            or parsed.username is not None
            or parsed.password is not None
            or not parsed.path.startswith(prefix + "/")
        ):
            raise SnapshotError("bad_mr_url")
        relative = parsed.path[len(prefix) :]
        match = re.fullmatch(r"/(.+)/-/merge_requests/([1-9][0-9]*)/?", relative)
        if match is None:
            raise SnapshotError("bad_mr_url")
        project = unquote(match[1])
        file_path(project)
        if "/-/" in project:
            raise SnapshotError("bad_mr_url")
        return project, int(match[2])

    async def _mr(self, project: int, iid: int, budget: ReadBudget) -> MergeRequestData:
        data, _ = await self.http.json(
            f"/projects/{project}/merge_requests/{iid}", budget
        )
        mr = validated(MergeRequestData, data)
        if mr.project_id != project or mr.target_project_id != project or mr.iid != iid:
            raise SnapshotError("identity_mismatch")
        if mr.diff_refs is None or mr.sha != mr.diff_refs.head_sha:
            raise SnapshotError("revision_preparing")
        if origin(mr.web_url) != origin(self.config.base_url):
            raise SnapshotError("identity_mismatch")
        return mr

    async def _versions(
        self, project: int, iid: int, budget: ReadBudget
    ) -> list[VersionData]:
        rows = await self.http.items(
            f"/projects/{project}/merge_requests/{iid}/versions", budget
        )
        return [validated(VersionData, row) for row in rows]

    async def _source(
        self,
        side: Side,
        path: str,
        project: int | None,
        commit: str,
        budget: ReadBudget,
    ) -> SourceBlob:
        if project is None:
            return SourceBlob(
                side, path, None, commit, None, None, "project_unavailable"
            )
        try:
            data, _ = await self.http.request(
                f"/projects/{project}/repository/files/{quote(path, safe='')}/raw"
                f"?ref={commit}&lfs=false",
                budget,
            )
        except SnapshotError as exc:
            if exc.code in {"not_found", "access_denied", "response_too_large"}:
                return SourceBlob(side, path, project, commit, None, None, exc.code)
            raise
        return SourceBlob(
            side, path, project, commit, data, hashlib.sha256(data).hexdigest()
        )

    async def collect(self, mr_url: str) -> Snapshot:
        project_path, iid = self._mr_identity(mr_url)
        budget = ReadBudget(self.config.max_snapshot_bytes)
        raw_project, _ = await self.http.json(
            "/projects/" + quote(project_path, safe=""), budget
        )
        project = validated(ProjectData, raw_project).id
        mr = await self._mr(project, iid, budget)
        versions = await self._versions(project, iid, budget)
        version = next((v for v in versions if version_matches(mr, v)), None)
        if version is None:
            raise SnapshotError("revision_unavailable")
        detail, _ = await self.http.json(
            f"/projects/{project}/merge_requests/{iid}/versions/{version.id}", budget
        )
        diff = validated(VersionDetail, detail)
        if diff.id != version.id or not version_matches(mr, diff):
            raise SnapshotError("identity_mismatch")
        revision = Revision(
            project,
            iid,
            mr.source_project_id,
            mr.target_project_id,
            version.id,
            diff.base_commit_sha,
            diff.start_commit_sha,
            diff.head_commit_sha,
        )
        files = tuple(
            ChangedFile(
                file_path(f.old_path),
                file_path(f.new_path),
                f.new_file,
                f.deleted_file,
                f.renamed_file,
                f.diff,
                f.collapsed,
                f.too_large,
                f.generated_file,
                f.a_mode,
                f.b_mode,
            )
            for f in diff.diffs
        )
        if len({(f.old_path, f.new_path) for f in files}) != len(files):
            raise SnapshotError("invalid_response")
        if any(f.new_file and f.deleted_file for f in files):
            raise SnapshotError("invalid_response")
        complete = (
            diff.state == "collected"
            and diff.real_size.isdecimal()
            and (int(diff.real_size) == len(files))
        )
        limitations = [] if complete else ["file_list_incomplete"]
        sources = []
        for file in files:
            if not file.new_file:
                sources.append(
                    await self._source(
                        "old",
                        file.old_path,
                        revision.target_project_id,
                        revision.base_sha,
                        budget,
                    )
                )
            if not file.deleted_file:
                sources.append(
                    await self._source(
                        "new",
                        file.new_path,
                        revision.source_project_id,
                        revision.head_sha,
                        budget,
                    )
                )
            if file.collapsed is None or file.too_large is None:
                limitations.append("diff_flags_unavailable")
        for source in sources:
            if source.error:
                limitations.append(f"{source.side}:{source.path}:{source.error}")
        discussions = await self._discussions(project, iid, budget)
        pipelines = await self._pipelines(project, iid, mr, budget)
        labels = await self.http.items(f"/projects/{project}/labels", budget)
        names = tuple(validated(LabelData, item).name for item in labels)
        snapshot = Snapshot(
            uuid.uuid4().hex,
            self.config.base_url,
            mr.web_url,
            mr.title,
            mr.description or "",
            mr.state,
            revision,
            datetime.now(timezone.utc).isoformat(),
            files,
            tuple(sources),
            discussions,
            pipelines,
            names,
            tuple(dict.fromkeys(limitations)),
            bool(complete),
            source_branch=mr.source_branch,
        )
        current = await self._current(snapshot, budget)
        if not current:
            snapshot = replace(
                snapshot,
                is_current=False,
                limitations=(
                    *snapshot.limitations,
                    "revision_changed_during_collection",
                ),
            )
        self.store.save(snapshot)
        return snapshot

    async def _discussions(
        self, project: int, iid: int, budget: ReadBudget
    ) -> tuple[Discussion, ...]:
        values = await self.http.items(
            f"/projects/{project}/merge_requests/{iid}/discussions", budget
        )
        output = []
        for value in values:
            discussion = validated(DiscussionData, value)
            notes = []
            for note in discussion.notes:
                position = None
                if note.position is not None:
                    position = DiffPosition(**note.position.model_dump())
                notes.append(
                    DiscussionNote(
                        note.id,
                        note.body,
                        note.created_at,
                        note.updated_at,
                        note.system,
                        note.resolved,
                        note.resolvable,
                        position,
                    )
                )
            output.append(
                Discussion(discussion.id, discussion.individual_note, tuple(notes))
            )
        return tuple(output)

    async def _pipelines(
        self, project: int, iid: int, mr: MergeRequestData, budget: ReadBudget
    ) -> tuple[Pipeline, ...]:
        values = await self.http.items(
            f"/projects/{project}/merge_requests/{iid}/pipelines", budget
        )
        output = []
        for value in values:
            item = validated(PipelineData, value)
            if mr.head_pipeline is not None and item.id == mr.head_pipeline.id:
                if item.sha != mr.head_pipeline.sha:
                    raise SnapshotError("pipeline_changed")
                item = mr.head_pipeline
            output.append(Pipeline(**item.model_dump()))
        return tuple(output)

    async def _current(self, snapshot: Snapshot, budget: ReadBudget) -> bool:
        ref = snapshot.revision
        try:
            mr = await self._mr(ref.project_id, ref.mr_iid, budget)
        except SnapshotError as exc:
            if exc.code == "revision_preparing":
                return False
            raise
        versions = await self._versions(ref.project_id, ref.mr_iid, budget)
        return bool(versions) and (
            versions[0].id == ref.version_id
            and version_matches(mr, versions[0])
            and mr.source_project_id == ref.source_project_id
            and mr.target_project_id == ref.target_project_id
            and mr.title == snapshot.title
            and (mr.description or "") == snapshot.description
            and mr.state == snapshot.state
        )

    async def is_current(self, snapshot: Snapshot) -> bool:
        if snapshot.instance_url != self.config.base_url:
            return False
        return await self._current(snapshot, ReadBudget(self.config.max_snapshot_bytes))

    async def close(self) -> None:
        await self.http.close()
