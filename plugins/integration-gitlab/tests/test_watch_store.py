"""Owned durable observations, CAS receipts and no-replay crash recovery."""

from __future__ import annotations

import json

import pytest
from serafima_plugin_api import ServiceError
from serafima_plugin_sdk.fs_security import is_posix

from serafima_gitlab.infrastructure.state_files import StateFiles
from serafima_gitlab.watch_contracts import canonical_sha256, revision
from serafima_gitlab.watch_store import WatchStore

PROJECT = {
    "instance_url": "https://git.example",
    "project_id": 17,
    "path_with_namespace": "team/repo",
}
ACCOUNT = {"user_id": 204, "username": "fixture"}
PIN = {
    "project_id": 17,
    "mr_iid": 4,
    "source_project_id": 23,
    "target_project_id": 17,
    "version_id": 9,
    "base_sha": "a" * 40,
    "start_sha": "b" * 40,
    "head_sha": "c" * 40,
}
BODY = {
    "enabled": True,
    "url": "https://git.example/team/repo/-/merge_requests/4",
    "request_id": "configure",
    "expected_resource_revision": "gw1",
}


def row(iid=4, changed=False):
    return {
        "mr_iid": iid,
        "mr_url": f"https://git.example/team/repo/-/merge_requests/{iid}",
        "title": "MR",
        "fingerprint": canonical_sha256({"id": iid, "changed": changed}),
        "head_sha": ("d" if changed else "c") * 40,
        "diff_refs": None,
        "updated_at": None,
    }


@pytest.fixture
def store(tmp_path):
    value = WatchStore(tmp_path / "plugin", "gitlab")
    value.open()
    try:
        yield value
    finally:
        value.close()


def pending(store):
    store.configure(BODY, ACCOUNT, PROJECT, 4)
    store.scan([row()])
    key, expected = store.discovery()
    store.resolved(key, expected, PIN)
    return store.claim()


def test_claim_is_single_and_reopen_marks_unknown_without_replay(store):
    item = pending(store)
    assert item["status"] == "analyzing"
    assert store.claim() is None
    root = store.root
    store.close()
    restarted = WatchStore(root, "gitlab")
    restarted.open()
    try:
        page = restarted.inbox({"cursor": None, "limit": 20})
        assert page["items"][0]["status"] == "unknown"
        assert restarted.claim() is None
        assert json.loads(page["items"][0]["revision_json"]) == PIN
    finally:
        restarted.close()


def test_after_commit_lost_response_is_recovered_by_exact_request(store, monkeypatch):
    original = StateFiles.write

    def fault(files, *args, **kwargs):
        original(files, *args, **kwargs)
        raise OSError("fixture after durable replace")

    monkeypatch.setattr(StateFiles, "write", fault)
    with pytest.raises(OSError):
        store.configure(BODY, ACCOUNT, PROJECT, 4)
    store.close()
    monkeypatch.setattr(StateFiles, "write", original)
    reopened = WatchStore(store.root, "gitlab")
    reopened.open()
    try:
        saved = reopened.saved(BODY)
        assert saved["resource_revision"] == "gw2" and saved["changed"] is True
        assert reopened.configure(BODY, ACCOUNT, PROJECT, 4) == saved
        with pytest.raises(ServiceError) as conflict:
            reopened.saved({**BODY, "url": PROJECT["instance_url"] + "/other/repo"})
        assert conflict.value.code == "request_id_conflict"
    finally:
        reopened.close()


def test_initial_baseline_and_pending_capacity_never_turn_into_backlog_analysis(store):
    store.configure(
        {**BODY, "url": PROJECT["instance_url"] + "/team/repo"}, ACCOUNT, PROJECT, None
    )
    store.scan([row(i) for i in range(1, 1001)])
    assert store.claim() is None and store.status()["pending_count"] == 0
    store.scan([row(i, True) for i in range(1, 1001)])
    assert store.status()["pending_count"] == 50
    for _ in range(10):
        key, expected = store.discovery()
        pin = {**PIN, "mr_iid": expected["mr_iid"]}
        store.resolved(key, expected, pin)
    store.scan([row(i, True) for i in range(1, 1001)])
    assert store.status()["pending_count"] == 50


@pytest.mark.parametrize(
    "mutation",
    [
        {"project_id": True},
        {"mr_iid": False},
        {"version_id": 2**53},
        {"target_project_id": 23},
        {"head_sha": "c" * 39},
        {"extra": "value"},
    ],
)
def test_full_revision_identity_is_closed_and_bool_is_not_integer(mutation):
    with pytest.raises(ServiceError):
        revision({**PIN, **mutation})


def test_foreign_nonempty_namespace_is_not_modified(tmp_path):
    root = tmp_path / "plugin"
    directory = root / "watch"
    directory.mkdir(parents=True, mode=0o700)
    marker = directory / "foreign"
    marker.write_text("foreign state")
    before = {p.name: p.read_bytes() for p in directory.iterdir()}
    with pytest.raises(ValueError):
        WatchStore(root, "gitlab").open()
    assert {p.name: p.read_bytes() for p in directory.iterdir()} == before


def test_lock_symlink_and_ancestor_symlink_are_rejected_without_foreign_changes(
    store, tmp_path
):
    root = store.root
    store.close()
    target = tmp_path / "foreign"
    target.write_text("untouched")
    if is_posix():
        target.chmod(0o644)
    lock = root / "watch/watch.lock"
    lock.unlink()
    lock.symlink_to(target)
    with pytest.raises(OSError):
        WatchStore(root, "gitlab").open()
    assert target.read_text() == "untouched"
    if is_posix():
        assert target.stat().st_mode & 0o777 == 0o644
    actual = tmp_path / "actual"
    actual.mkdir()
    linked = tmp_path / "linked"
    linked.symlink_to(actual, target_is_directory=True)
    with pytest.raises(RuntimeError):
        WatchStore(linked / "plugin", "gitlab").open()
    assert list(actual.iterdir()) == []


def test_unfinished_manual_attempt_blocks_seed_and_manual_replay(store):
    store.begin_manual(PROJECT, PIN)
    root = store.root
    store.close()
    reopened = WatchStore(root, "gitlab")
    reopened.open()
    try:
        assert reopened.previous_attempt(PROJECT, PIN) == {
            "status": "unknown",
            "report_id": None,
        }
        with pytest.raises(ServiceError) as unknown:
            reopened.begin_manual(PROJECT, PIN)
        assert unknown.value.code == "analysis_unknown"
    finally:
        reopened.close()


def test_corrupt_or_foreign_ledger_is_refused_without_overwrite(store):
    root = store.root
    store.close()
    path = root / "watch/ledger.json"
    value = json.loads(path.read_text())
    value["instance_id"] = "foreign"
    path.write_text(json.dumps(value))
    before = path.read_bytes()
    with pytest.raises(RuntimeError):
        WatchStore(root, "gitlab").open()
    assert path.read_bytes() == before


def test_scope_migrates_legacy_settings_without_enabling_writes_or_account_scan(store):
    pending(store)
    root, instance = store.root, store.instance
    store.close()
    ledger = root / "watch" / "ledger.json"
    envelope = json.loads(ledger.read_bytes())
    envelope["schema"] = 1
    for key in ("projects", "discover_account", "auto_publish", "instance_url"):
        del envelope["payload"][key]
    for item in envelope["payload"]["items"].values():
        item.pop("relation", None)
    envelope["sha256"] = canonical_sha256(envelope["payload"])
    ledger.write_text(json.dumps(envelope))
    recovered = WatchStore(root, instance)
    recovered.open()
    try:
        status = recovered.status()
        assert status["projects"] == [PROJECT]
        assert not status["discover_account"] and not status["auto_publish"]
        assert recovered.saved(BODY)["resource_revision"] == "gw2"
    finally:
        recovered.close()


def test_same_iid_on_two_projects_has_independent_revision_and_inbox(store):
    second = {**PROJECT, "project_id": 18, "path_with_namespace": "group/two"}
    scope = {
        "request_id": "multi",
        "expected_resource_revision": "gw1",
        "enabled": True,
        "urls": ["https://git.example/team/repo", "https://git.example/group/two"],
        "discover_account": False,
        "auto_publish": False,
    }
    store.configure(scope, ACCOUNT, PROJECT, None, projects=[PROJECT, second])
    store.scan([])
    rows = [
        {
            **row(),
            "project": p,
            "mr_url": f"{p['instance_url']}/{p['path_with_namespace']}/-/merge_requests/4",
        }
        for p in (PROJECT, second)
    ]
    store.scan(rows)
    for _ in rows:
        key, expected = store.discovery()
        pid = expected["project"]["project_id"]
        store.resolved(
            key, expected, {**PIN, "project_id": pid, "target_project_id": pid}
        )
    assert sorted(
        item["project"]["project_id"] for item in store.observations().values()
    ) == [17, 18]


def test_pause_scoped_watch_remembers_filters_and_keeps_it_inactive_after_reopen(store):
    second = {**PROJECT, "project_id": 18, "path_with_namespace": "group/two"}
    scope = {
        "request_id": "enable",
        "expected_resource_revision": "gw1",
        "enabled": True,
        "urls": ["https://git.example/team/repo", "https://git.example/group/two"],
        "discover_account": True,
        "auto_publish": True,
    }
    store.configure(scope, ACCOUNT, PROJECT, None, projects=[PROJECT, second])
    pause = {
        "request_id": "pause",
        "expected_resource_revision": "gw2",
        "enabled": False,
        "urls": [],
        "discover_account": False,
        "auto_publish": False,
    }
    store.configure(pause, None, None, None)
    store.close()
    store.open()
    status = store.status()
    assert status["phase"] == "disabled" and not status["enabled"]
    assert status["projects"] == [PROJECT, second]
    assert status["discover_account"] and status["auto_publish"]
    assert store.discovery() is None and store.claim() is None
    assert store.saved(pause)["resource_revision"] == "gw3"
    store.configure(
        {**scope, "request_id": "resume", "expected_resource_revision": "gw3"},
        ACCOUNT,
        PROJECT,
        None,
        projects=[PROJECT, second],
    )
    assert store.policy()["enabled"] and store.status()["projects"] == [PROJECT, second]
