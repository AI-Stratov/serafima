from __future__ import annotations

import hashlib
from dataclasses import replace

import pytest
from hypothesis import given, settings, strategies as st

from serafima_gitlab.domain.evidence import (
    InvalidAnchor,
    anchor,
    prepare_evidence,
    raw_lines,
)
from serafima_gitlab.domain.findings import Candidate
from serafima_gitlab.domain.models import ChangedFile, Revision, Snapshot, SourceBlob


def snapshot(
    old=b"def ready(value):\n    return value > 0\n",
    new=b"def ready(value):\n    return value >= 0\n",
):
    revision = Revision(10, 7, 20, 10, 3, "a" * 40, "b" * 40, "c" * 40)
    sources = tuple(
        SourceBlob(side, "app.py", project, sha, data, hashlib.sha256(data).hexdigest())
        for side, project, sha, data in [
            ("old", 10, revision.base_sha, old),
            ("new", 20, revision.head_sha, new),
        ]
    )
    return Snapshot(
        "f" * 64,
        "https://gitlab.test",
        "https://gitlab.test/team/repo/-/merge_requests/7",
        "Ready",
        "",
        "opened",
        revision,
        "2026-11-14T00:00:00Z",
        (
            ChangedFile(
                "app.py", "app.py", False, False, False, "truncated", too_large=True
            ),
        ),
        sources,
        (),
        (),
        (),
        (),
        True,
    )


def candidate(**kwargs):
    return replace(
        Candidate(
            "P1",
            "Неверная граница",
            "Ноль допускается.",
            "Использовать строгое сравнение.",
            "app.py",
            "new",
            2,
            2,
        ),
        **kwargs,
    )


def test_raw_source_reconstructs_anchor_instead_of_truncated_api_patch():
    value = snapshot()
    prepared = prepare_evidence(value, 10000)
    result = anchor(value, prepared, candidate())
    assert result.quote == "    return value >= 0"
    assert (
        result.excerpt_sha256 == hashlib.sha256(b"    return value >= 0\n").hexdigest()
    )
    assert result.commit_sha == value.revision.head_sha
    assert result.project_id == 20
    assert (
        "/projects/20/" in result.source_url and "ref=" + "c" * 40 in result.source_url
    )
    assert prepared.files[0].changed_new == frozenset({2})


def test_old_side_points_to_target_base_and_unchanged_context_is_rejected():
    value = snapshot()
    prepared = prepare_evidence(value, 10000)
    old = anchor(value, prepared, candidate(side="old"))
    assert old.project_id == 10 and old.commit_sha == value.revision.base_sha
    assert old.quote == "    return value > 0"
    with pytest.raises(InvalidAnchor, match="line_not_changed"):
        anchor(value, prepared, candidate(start_line=1, end_line=1))


@pytest.mark.parametrize(
    "change,reason",
    [
        ({"project_id": 10}, "source_identity_mismatch"),
        ({"commit_sha": "d" * 40}, "source_identity_mismatch"),
        ({"sha256": "0" * 64}, "source_hash_mismatch"),
        ({"data": None, "sha256": None, "error": "not_found"}, "source_unavailable"),
    ],
)
def test_wrong_fork_commit_hash_or_unavailable_source_never_becomes_reviewed(
    change, reason
):
    value = snapshot()
    value = replace(
        value, sources=(value.sources[0], replace(value.sources[1], **change))
    )
    prepared = prepare_evidence(value, 10000)
    assert prepared.files == ()
    assert prepared.gaps[0].reason == reason


@pytest.mark.parametrize(
    "data,reason",
    [
        (b"x\0y", "binary_source"),
        (b"\xff", "non_utf8_source"),
        (
            b"version https://git-lfs.github.com/spec/v1\noid sha256:abc\n",
            "lfs_pointer",
        ),
    ],
)
def test_unreviewable_source_is_an_explicit_gap(data, reason):
    value = snapshot(new=data)
    prepared = prepare_evidence(value, 10000)
    assert prepared.files == () and prepared.gaps[0].reason == reason


def test_rename_and_deletion_use_the_correct_side_and_path():
    value = snapshot()
    renamed = replace(value.files[0], new_path="renamed.py", renamed_file=True)
    value = replace(
        value,
        files=(renamed,),
        sources=(value.sources[0], replace(value.sources[1], path="renamed.py")),
    )
    result = anchor(value, prepare_evidence(value, 10000), candidate(path="renamed.py"))
    assert "renamed.py" in result.source_url
    deleted = replace(value.files[0], deleted_file=True)
    value = replace(value, files=(deleted,), sources=(value.sources[0],))
    prepared = prepare_evidence(value, 10000)
    assert anchor(value, prepared, candidate(side="old")).project_id == 10
    with pytest.raises(InvalidAnchor, match="side_not_present"):
        anchor(value, prepared, candidate(path="renamed.py"))


def test_empty_new_file_and_mode_only_changes_are_not_fake_clean_text_reviews():
    value = snapshot(old=b"", new=b"")
    value = replace(
        value,
        files=(replace(value.files[0], new_file=True),),
        sources=(value.sources[1],),
    )
    assert prepare_evidence(value, 10000).gaps[0].reason == "non_text_change"
    assert raw_lines(b"") == () and raw_lines(b"\n") == (b"\n",)


@settings(max_examples=40, deadline=None)
@given(
    prefix=st.lists(st.text(alphabet="abcdёж🌞\u2028", max_size=20), max_size=8),
    suffix=st.lists(st.text(alphabet="efghёж🌞", max_size=20), max_size=8),
    ending=st.sampled_from(["\n", "\r\n"]),
    final_newline=st.booleans(),
)
def test_unicode_lf_line_numbers_and_exact_raw_hashes(
    prefix, suffix, ending, final_newline
):
    old_text = ending.join([*prefix, "OLD_SENTINEL", *suffix]) + (
        ending if final_newline else ""
    )
    new_text = ending.join([*prefix, "NEW_SENTINEL", *suffix]) + (
        ending if final_newline else ""
    )
    value = snapshot(old_text.encode(), new_text.encode())
    line = len(prefix) + 1
    result = anchor(
        value, prepare_evidence(value, 10000), candidate(start_line=line, end_line=line)
    )
    assert result.quote == "NEW_SENTINEL"
    expected = b"NEW_SENTINEL" + (ending.encode() if suffix or final_newline else b"")
    assert result.excerpt_sha256 == hashlib.sha256(expected).hexdigest()
    assert result.blob_sha256 == hashlib.sha256(new_text.encode()).hexdigest()


def test_changed_file_and_source_duplicates_cannot_silently_choose_an_anchor():
    value = snapshot()
    duplicate = replace(value, sources=(*value.sources, value.sources[1]))
    prepared = prepare_evidence(duplicate, 10000)
    assert prepared.files == () and prepared.gaps[0].reason == "ambiguous_source"
    duplicate_file = replace(value, files=(*value.files, value.files[0]))
    prepared = prepare_evidence(duplicate_file, 10000)
    assert prepared.gaps[0].reason == "duplicate_changed_file"


def test_context_budget_omits_whole_files_and_large_excerpts_are_rejected():
    value = snapshot()
    assert prepare_evidence(value, 1).gaps[0].reason == "context_budget"
    value = snapshot(new=b"x" * 9000 + b"\n")
    with pytest.raises(InvalidAnchor, match="excerpt_too_large"):
        anchor(
            value, prepare_evidence(value, 30000), candidate(start_line=1, end_line=1)
        )


def test_repeated_context_never_expands_a_change_into_unchanged_lines():
    value = snapshot(
        old=b"same\n" * 5000 + b"old\n" + b"same\n" * 5000,
        new=b"same\n" * 5000 + b"new\n" + b"same\n" * 5000,
    )
    prepared = prepare_evidence(value, 1_000_000)
    assert prepared.files[0].changed_new == frozenset({5001})
    with pytest.raises(InvalidAnchor, match="line_not_changed"):
        anchor(value, prepared, candidate(start_line=5002, end_line=5002))


def test_expensive_repeated_alignment_is_an_explicit_gap():
    value = snapshot(
        old=b"start-old\n" + b"a\nb\n" * 600 + b"end-old\n",
        new=b"start-new\n" + b"b\na\n" * 600 + b"end-new\n",
    )
    prepared = prepare_evidence(value, 1_000_000)
    assert prepared.files == ()
    assert prepared.gaps[0].reason == "diff_complexity"
