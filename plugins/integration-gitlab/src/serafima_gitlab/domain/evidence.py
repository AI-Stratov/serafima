from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from difflib import SequenceMatcher
from urllib.parse import quote

from .findings import Candidate, CoverageGap, Finding
from .models import ChangedFile, Side, Snapshot, SourceBlob


class InvalidAnchor(ValueError):
    pass


def raw_lines(data: bytes) -> tuple[bytes, ...]:
    if not data:
        return ()
    parts = data.split(b"\n")
    return tuple(part + b"\n" for part in parts[:-1]) + (
        (parts[-1],) if parts[-1] else ()
    )


def readable_line(line: bytes) -> str:
    if line.endswith(b"\r\n"):
        line = line[:-2]
    elif line.endswith(b"\n"):
        line = line[:-1]
    return line.decode("utf-8")


@dataclass(frozen=True, slots=True)
class FileEvidence:
    change: ChangedFile
    old: SourceBlob | None
    new: SourceBlob | None
    old_lines: tuple[bytes, ...]
    new_lines: tuple[bytes, ...]
    changed_old: frozenset[int]
    changed_new: frozenset[int]

    def context(self) -> dict:
        return {
            "old_path": self.change.old_path,
            "new_path": self.change.new_path,
            "old": [
                {"line": n, "text": readable_line(line)}
                for n, line in enumerate(self.old_lines, 1)
            ],
            "new": [
                {"line": n, "text": readable_line(line)}
                for n, line in enumerate(self.new_lines, 1)
            ],
            "changed_old": sorted(self.changed_old),
            "changed_new": sorted(self.changed_new),
        }


@dataclass(frozen=True, slots=True)
class PreparedEvidence:
    files: tuple[FileEvidence, ...]
    gaps: tuple[CoverageGap, ...]


def _source(
    snapshot: Snapshot, side: Side, path: str
) -> tuple[SourceBlob | None, str | None]:
    matches = [s for s in snapshot.sources if s.side == side and s.path == path]
    if len(matches) != 1:
        return None, "missing_source" if not matches else "ambiguous_source"
    source = matches[0]
    expected_project = (
        snapshot.revision.target_project_id
        if side == "old"
        else snapshot.revision.source_project_id
    )
    expected_commit = (
        snapshot.revision.base_sha if side == "old" else snapshot.revision.head_sha
    )
    if (
        expected_project is None
        or source.project_id != expected_project
        or source.commit_sha != expected_commit
    ):
        return None, "source_identity_mismatch"
    if source.error or source.data is None:
        return None, "source_unavailable"
    if hashlib.sha256(source.data).hexdigest() != source.sha256:
        return None, "source_hash_mismatch"
    if b"\0" in source.data:
        return None, "binary_source"
    if source.data.startswith(b"version https://git-lfs.github.com/spec/v1"):
        return None, "lfs_pointer"
    try:
        source.data.decode("utf-8")
    except UnicodeDecodeError:
        return None, "non_utf8_source"
    return source, None


def _changed_lines(
    old: tuple[bytes, ...], new: tuple[bytes, ...]
) -> tuple[frozenset[int], frozenset[int]] | None:
    prefix = 0
    end_old, end_new = len(old), len(new)
    while prefix < min(end_old, end_new) and old[prefix] == new[prefix]:
        prefix += 1
    while (
        end_old > prefix and end_new > prefix and old[end_old - 1] == new[end_new - 1]
    ):
        end_old -= 1
        end_new -= 1
    before, after = old[prefix:end_old], new[prefix:end_new]
    if not set(before).intersection(after):
        return (
            frozenset(range(prefix + 1, end_old + 1)),
            frozenset(range(prefix + 1, end_new + 1)),
        )
    if len(before) * len(after) > 1_000_000:
        return None
    changed_old: set[int] = set()
    changed_new: set[int] = set()
    for tag, a, b, c, d in SequenceMatcher(
        None, before, after, autojunk=False
    ).get_opcodes():
        if tag != "equal":
            changed_old.update(range(prefix + a + 1, prefix + b + 1))
            changed_new.update(range(prefix + c + 1, prefix + d + 1))
    return frozenset(changed_old), frozenset(changed_new)


def prepare_evidence(snapshot: Snapshot, max_context_chars: int) -> PreparedEvidence:
    prepared: list[FileEvidence] = []
    gaps: list[CoverageGap] = []
    used = 0
    seen: set[tuple[str, str]] = set()
    for change in snapshot.files:
        path = change.old_path if change.deleted_file else change.new_path
        identity = (change.old_path, change.new_path)
        if identity in seen:
            gaps.append(CoverageGap(path, "duplicate_changed_file"))
            continue
        seen.add(identity)
        old, old_error = (
            (None, None)
            if change.new_file
            else _source(snapshot, "old", change.old_path)
        )
        new, new_error = (
            (None, None)
            if change.deleted_file
            else _source(snapshot, "new", change.new_path)
        )
        if old_error or new_error:
            gaps.append(
                CoverageGap(path, old_error or new_error or "source_unavailable")
            )
            continue
        old_lines = raw_lines(old.data) if old and old.data is not None else ()
        new_lines = raw_lines(new.data) if new and new.data is not None else ()
        source_chars = sum(len(line) for line in (*old_lines, *new_lines))
        if source_chars > max_context_chars - used:
            gaps.append(CoverageGap(path, "context_budget"))
            continue
        changes = _changed_lines(old_lines, new_lines)
        if changes is None:
            gaps.append(CoverageGap(path, "diff_complexity"))
            continue
        old_changes, new_changes = changes
        if not old_changes and not new_changes:
            gaps.append(CoverageGap(path, "non_text_change"))
            continue
        item = FileEvidence(
            change,
            old,
            new,
            old_lines,
            new_lines,
            old_changes,
            new_changes,
        )
        cost = len(
            json.dumps(item.context(), ensure_ascii=False, separators=(",", ":"))
        )
        if cost > max_context_chars - used:
            gaps.append(CoverageGap(path, "context_budget"))
            continue
        used += cost
        prepared.append(item)
    return PreparedEvidence(tuple(prepared), tuple(gaps))


def anchor(
    snapshot: Snapshot, prepared: PreparedEvidence, candidate: Candidate
) -> Finding:
    matches = [
        item
        for item in prepared.files
        if (item.change.old_path if candidate.side == "old" else item.change.new_path)
        == candidate.path
    ]
    if len(matches) != 1:
        raise InvalidAnchor("file_not_reviewed")
    item = matches[0]
    source = item.old if candidate.side == "old" else item.new
    lines = item.old_lines if candidate.side == "old" else item.new_lines
    changed = item.changed_old if candidate.side == "old" else item.changed_new
    if source is None or source.project_id is None or source.sha256 is None:
        raise InvalidAnchor("side_not_present")
    if (
        candidate.start_line < 1
        or candidate.end_line < candidate.start_line
        or candidate.end_line > len(lines)
        or candidate.end_line - candidate.start_line >= 20
    ):
        raise InvalidAnchor("line_range")
    if not changed.intersection(range(candidate.start_line, candidate.end_line + 1)):
        raise InvalidAnchor("line_not_changed")
    raw = b"".join(lines[candidate.start_line - 1 : candidate.end_line])
    if len(raw) > 8192:
        raise InvalidAnchor("excerpt_too_large")
    excerpt = hashlib.sha256(raw).hexdigest()
    identity = {
        "path": candidate.path,
        "side": candidate.side,
        "start_line": candidate.start_line,
        "end_line": candidate.end_line,
        "excerpt_sha256": excerpt,
    }
    finding_id = hashlib.sha256(
        json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()[:24]
    fingerprint = hashlib.sha256(
        json.dumps(
            {key: identity[key] for key in ("path", "side", "excerpt_sha256")},
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    source_url = (
        f"{snapshot.instance_url.rstrip('/')}/api/v4/projects/{source.project_id}"
        f"/repository/files/{quote(candidate.path, safe='')}/raw"
        f"?ref={source.commit_sha}&lfs=false#L{candidate.start_line}-L{candidate.end_line}"
    )
    return Finding(
        finding_id,
        fingerprint,
        candidate,
        source.project_id,
        source.commit_sha,
        source.sha256,
        excerpt,
        "\n".join(
            readable_line(line)
            for line in lines[candidate.start_line - 1 : candidate.end_line]
        ),
        source_url,
    )
