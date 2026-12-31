from __future__ import annotations

import hashlib
import json
import os

import pytest
from serafima_plugin_sdk.fs_security import is_posix

from serafima_gitlab.domain.ports import ReportStorageError
from serafima_gitlab.infrastructure.reports import ReportStore


def report(**changes):
    return {
        "schema": "serafima.gitlab-review/1",
        "status": "reviewed",
        "revision": {"project_id": 10, "mr_iid": 7},
        "findings": [],
        **changes,
    }


def test_saved_report_hash_and_private_mode_survive_reopen(tmp_path):
    value = ReportStore(tmp_path).save(report())
    path = tmp_path / "reviews" / f"{value['report_id']}.json"
    if is_posix():
        assert path.stat().st_mode & 0o777 == 0o600
    assert ReportStore(tmp_path).latest(10, 7) == value
    assert ReportStore(tmp_path).save(report()) == value
    corrupted = {**json.loads(path.read_bytes()), "status": "partial"}
    path.write_text(json.dumps(corrupted))
    with pytest.raises(ReportStorageError):
        ReportStore(tmp_path).latest(10, 7)


@pytest.mark.parametrize("status", ["stale", "verification_unknown"])
def test_historical_or_unknown_review_is_saved_without_changing_latest(
    tmp_path, status
):
    store = ReportStore(tmp_path)
    current = store.save(report())
    historical = store.save(report(status=status))
    assert (tmp_path / "reviews" / f"{historical['report_id']}.json").is_file()
    assert ReportStore(tmp_path).latest(10, 7)["report_id"] == current["report_id"]


def test_corrupt_or_foreign_pointer_is_not_treated_as_missing_history(tmp_path):
    pointer = tmp_path / "reviews/latest/10-7.json"
    pointer.parent.mkdir(parents=True)
    pointer.write_text('{"report_id":"../../foreign"}')
    with pytest.raises(ReportStorageError):
        ReportStore(tmp_path).latest(10, 7)


@pytest.mark.parametrize("leaf", ["report", "pointer"])
def test_duplicate_saved_identity_is_not_accepted_as_verified_report(tmp_path, leaf):
    store = ReportStore(tmp_path)
    value = store.save(report())
    path = (
        tmp_path / "reviews" / f"{value['report_id']}.json"
        if leaf == "report"
        else tmp_path / "reviews/latest/10-7.json"
    )
    raw = path.read_bytes()
    duplicate = (
        b'{"report_id":' + json.dumps(value["report_id"]).encode() + b"," + raw[1:]
    )
    path.write_bytes(duplicate)
    with pytest.raises(ReportStorageError):
        store.latest(10, 7)
    assert path.read_bytes() == duplicate


def test_report_symlink_does_not_read_or_overwrite_another_file(tmp_path):
    store = ReportStore(tmp_path)
    value = store.save(report())
    source = tmp_path / "foreign.json"
    source.write_text("keep")
    target = tmp_path / "reviews" / f"{value['report_id']}.json"
    target.unlink()
    target.symlink_to(source)
    with pytest.raises(ReportStorageError):
        store.latest(10, 7)
    with pytest.raises(ReportStorageError):
        store.save(report())
    assert source.read_text() == "keep"


@pytest.mark.parametrize("layer", ["reviews", "latest"])
@pytest.mark.parametrize("operation", ["read", "save"])
def test_directory_symlinks_never_read_or_overwrite_foreign_state(
    tmp_path, layer, operation
):
    foreign = tmp_path / "foreign"
    previous = ReportStore(foreign).save(report())
    state = tmp_path / "state"
    state.mkdir()
    store = ReportStore(state)
    if layer == "reviews":
        (state / "reviews").symlink_to(foreign / "reviews", target_is_directory=True)
    else:
        store.save(report())
        (state / "reviews/latest/10-7.json").unlink()
        (state / "reviews/latest").rmdir()
        (state / "reviews/latest").symlink_to(
            foreign / "reviews/latest", target_is_directory=True
        )
    before = {
        path.relative_to(foreign): path.read_bytes()
        for path in foreign.rglob("*")
        if path.is_file()
    }
    with pytest.raises(ReportStorageError):
        if operation == "read":
            store.latest(10, 7)
        else:
            store.save(report(status="partial"))
    after = {
        path.relative_to(foreign): path.read_bytes()
        for path in foreign.rglob("*")
        if path.is_file()
    }
    assert after == before
    assert ReportStore(foreign).latest(10, 7)["report_id"] == previous["report_id"]


def test_configured_state_root_may_be_a_symlink(tmp_path):
    actual = tmp_path / "actual"
    actual.mkdir()
    configured = tmp_path / "configured"
    configured.symlink_to(actual, target_is_directory=True)
    value = ReportStore(configured).save(report())
    assert ReportStore(configured).latest(10, 7) == value
    assert (actual / "reviews" / f"{value['report_id']}.json").is_file()


def test_latest_pointer_symlink_never_changes_foreign_file(tmp_path):
    store = ReportStore(tmp_path)
    store.save(report())
    foreign = tmp_path / "foreign.json"
    foreign.write_bytes(b"unrelated sentinel")
    pointer = tmp_path / "reviews/latest/10-7.json"
    pointer.unlink()
    pointer.symlink_to(foreign)
    with pytest.raises(ReportStorageError):
        store.latest(10, 7)
    with pytest.raises(ReportStorageError):
        store.save(report(status="partial"))
    assert foreign.read_bytes() == b"unrelated sentinel"


@pytest.mark.skipif(not is_posix(), reason="POSIX dir_fd open descriptor check")
def test_directory_replaced_after_open_cannot_redirect_publication(
    tmp_path, monkeypatch
):
    foreign = tmp_path / "foreign"
    previous = ReportStore(foreign).save(report())
    state = tmp_path / "state"
    store = ReportStore(state)
    store.save(report())
    before = {
        path.relative_to(foreign): path.read_bytes()
        for path in foreign.rglob("*")
        if path.is_file()
    }
    original_open = os.open
    replaced = False

    def swap_after_open(path, flags, *args, **kwargs):
        nonlocal replaced
        descriptor = original_open(path, flags, *args, **kwargs)
        if path == "reviews" and kwargs.get("dir_fd") is not None and not replaced:
            replaced = True
            (state / "reviews").rename(state / "original-reviews")
            (state / "reviews").symlink_to(
                foreign / "reviews", target_is_directory=True
            )
        return descriptor

    with monkeypatch.context() as patch:
        patch.setattr(os, "open", swap_after_open)
        with pytest.raises(ReportStorageError):
            store.save(report(status="partial"))
    assert replaced
    after = {
        path.relative_to(foreign): path.read_bytes()
        for path in foreign.rglob("*")
        if path.is_file()
    }
    assert after == before
    assert ReportStore(foreign).latest(10, 7) == previous


def test_same_hash_with_different_saved_bytes_is_not_replaced(tmp_path):
    store = ReportStore(tmp_path)
    value = store.save(report())
    path = tmp_path / "reviews" / f"{value['report_id']}.json"
    path.write_bytes(b"not the expected report")
    with pytest.raises(ReportStorageError):
        store.save(report())
    assert path.read_bytes() == b"not the expected report"


@pytest.mark.parametrize("leaf", ["report", "pointer"])
@pytest.mark.parametrize("kind", ["oversize", "directory", "fifo"])
def test_latest_rejects_unbounded_or_nonregular_files(tmp_path, leaf, kind):
    value = ReportStore(tmp_path).save(report())
    path = (
        tmp_path / "reviews" / f"{value['report_id']}.json"
        if leaf == "report"
        else tmp_path / "reviews/latest/10-7.json"
    )
    path.unlink()
    if kind == "oversize":
        path.write_bytes(b" " * (8 * 1024 * 1024 + 1))
    elif kind == "directory":
        path.mkdir()
    else:
        if not hasattr(os, "mkfifo"):
            pytest.skip("POSIX FIFO only")
        os.mkfifo(path)
    with pytest.raises(ReportStorageError):
        ReportStore(tmp_path).latest(10, 7)


def test_failed_atomic_publication_preserves_previous_and_leaves_no_temp_files(
    tmp_path, monkeypatch
):
    store = ReportStore(tmp_path)
    previous = store.save(report())
    incoming = report(status="partial")
    identifier = hashlib.sha256(
        json.dumps(
            incoming, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode()
    ).hexdigest()
    before = {path.relative_to(tmp_path) for path in tmp_path.rglob("*")}

    def fail(*args, **kwargs):
        raise OSError("synthetic publication failure")

    with monkeypatch.context() as patch:
        patch.setattr(os, "link", fail)
        with pytest.raises(ReportStorageError):
            store.save(incoming)
    assert ReportStore(tmp_path).latest(10, 7) == previous
    assert not (tmp_path / "reviews" / f"{identifier}.json").exists()
    assert {path.relative_to(tmp_path) for path in tmp_path.rglob("*")} == before


def test_failed_latest_replace_leaves_a_complete_historical_report(
    tmp_path, monkeypatch
):
    store = ReportStore(tmp_path)
    previous = store.save(report())
    incoming = report(status="partial")
    identifier = hashlib.sha256(
        json.dumps(
            incoming, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode()
    ).hexdigest()

    def fail(*args, **kwargs):
        raise OSError("synthetic latest failure")

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", fail)
        with pytest.raises(ReportStorageError):
            store.save(incoming)
    assert ReportStore(tmp_path).latest(10, 7) == previous
    path = tmp_path / "reviews" / f"{identifier}.json"
    assert json.loads(path.read_bytes())["status"] == "partial"
    assert sorted(item.name for item in (tmp_path / "reviews/latest").iterdir()) == [
        "10-7.json"
    ]
