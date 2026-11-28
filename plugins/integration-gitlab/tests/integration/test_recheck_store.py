"""Explicit attempt admission survives cuts without replay or foreign writes."""

from contextlib import contextmanager
import json
import os

import pytest
from serafima_plugin_api import ServiceError
from serafima_plugin_api.context import canonical_json

from serafima_gitlab.infrastructure.state_files import StateFiles
from serafima_gitlab.recheck_store import RecheckStore
from serafima_gitlab.watch_contracts import canonical_sha256
from serafima_gitlab.watch_store import WatchStore

from test_watch_store import ACCOUNT, PIN, PROJECT


@contextmanager
def error(code):
    with pytest.raises(ServiceError) as caught:
        yield
    assert caught.value.code == code


def body(request="explicit", revision="gr1"):
    return {
        "request_id": request,
        "expected_resource_revision": revision,
        "prior_report": {
            "provider_instance_id": "gitlab",
            "instance_url": PROJECT["instance_url"],
            "project_id": 17,
            "mr_iid": 4,
            "revision_sha256": canonical_sha256(PIN),
            "report_id": "a" * 64,
            "report_sha256": "b" * 64,
        },
        "revision_json": canonical_json(PIN),
    }


@pytest.fixture
def owned(tmp_path):
    owner = WatchStore(tmp_path / "gitlab", "gitlab")
    owner.open()
    store = RecheckStore(owner)
    store.open()
    try:
        yield owner, store
    finally:
        store.close()
        owner.close()


def admit(store, **kwargs):
    return store.admit(body(**kwargs), PROJECT, PIN, ACCOUNT, "g2")


def reopened(owner):
    store = RecheckStore(owner)
    store.open()
    return store


def test_absent_optional_store_read_does_not_create_or_change_watch_ledger(owned):
    owner, store = owned
    original = (owner.root / "watch/ledger.json").read_bytes()
    assert store.head(PROJECT, PIN) is None
    assert store.request("none") == {"status": "not_recorded"}
    assert store.resource_revision() == "gr1"
    assert not (owner.root / "watch/rechecks").exists()
    assert (owner.root / "watch/ledger.json").read_bytes() == original


@pytest.mark.parametrize("started", [False, True])
def test_cold_unfinished_attempt_is_unknown_and_admission_receipt_is_immutable(
    owned, started
):
    owner, store = owned
    original = (owner.root / "watch/ledger.json").read_bytes()
    receipt = admit(store)
    if started:
        assert store.claim()["attempt_id"] == receipt["result"]["attempt_id"]
    store.close()
    restart = reopened(owner)
    head = restart.head(PROJECT, PIN)
    assert head["status"] == "unknown" and head["reason_code"] == "interrupted"
    assert restart.claim() is None
    assert restart.saved(body()) == receipt
    assert restart.request("explicit")["receipt"] == receipt
    assert (owner.root / "watch/ledger.json").read_bytes() == original


def test_busy_cas_conflict_capacity_and_parent_are_preserved(owned, monkeypatch):
    _, store = owned
    first = admit(store)
    with error("stale_revision"):
        store.preflight(body("another"))
    with error("unavailable"):
        store.preflight(body("another", store.resource_revision()))
    with error("request_id_conflict"):
        store.saved(body(revision=store.resource_revision()))
    assert store.saved(body()) == first
    store.claim()
    store.finish(first["result"]["attempt_id"], "unknown", "interrupted")
    second = admit(store, request="new-explicit", revision=store.resource_revision())
    assert (
        store.head(PROJECT, PIN)["parent_attempt_id"] == first["result"]["attempt_id"]
    )
    store.claim()
    store.finish(second["result"]["attempt_id"], "unknown", "interrupted")
    monkeypatch.setattr("serafima_gitlab.recheck_store.MAX_ATTEMPTS", 2)
    with error("unavailable"):
        store.preflight(body("third", store.resource_revision()))


def test_durable_write_lost_ack_is_not_new_admission_after_reopen(owned, monkeypatch):
    owner, store = owned
    write = StateFiles.write

    def lost_ack(files, *args, **kwargs):
        write(files, *args, **kwargs)
        if args[0] == "ledger.json":
            raise OSError("synthetic after durable claim write")

    with monkeypatch.context() as patch:
        patch.setattr(StateFiles, "write", lost_ack)
        with error("gitlab_storage_error"):
            admit(store)
    restart = reopened(owner)
    head = restart.head(PROJECT, PIN)
    assert head["status"] == "unknown"
    assert restart.saved(body())["result"]["attempt_id"] == head["attempt_id"]
    assert restart.claim() is None


@pytest.mark.parametrize(
    "damage",
    [
        "missing",
        "corrupt",
        "duplicate",
        "nan",
        "foreign",
        "schema_bool",
        "file_mode",
        "hardlink",
    ],
)
def test_invalid_optional_state_is_unavailable_without_fresh_reset_or_host_exception(
    owned, damage, tmp_path
):
    owner, store = owned
    admit(store)
    path = owner.root / "watch/rechecks/ledger.json"
    if damage == "missing":
        path.unlink()
    elif damage == "corrupt":
        path.write_bytes(b"broken")
    elif damage == "duplicate":
        path.write_bytes(
            path.read_bytes().replace(
                b'{"instance_id":', b'{"instance_id":"gitlab","instance_id":', 1
            )
        )
    elif damage == "nan":
        path.write_bytes(path.read_bytes().replace(b'"schema":1', b'"schema":NaN', 1))
    elif damage in {"foreign", "schema_bool"}:
        value = json.loads(path.read_bytes())
        value["instance_id" if damage == "foreign" else "schema"] = (
            "foreign" if damage == "foreign" else True
        )
        path.write_text(json.dumps(value))
    elif damage == "file_mode":
        path.chmod(0o644)
    elif damage == "hardlink":
        os.link(path, tmp_path / "outside")
    before = path.read_bytes() if path.exists() else None
    restart = reopened(owner)
    with error("gitlab_storage_error"):
        restart.request("explicit")
    assert (path.read_bytes() if path.exists() else None) == before


@pytest.mark.parametrize("layer", ["directory", "file"])
def test_symlink_target_is_untouched_and_feature_is_unavailable(owned, layer, tmp_path):
    owner, store = owned
    admit(store)
    path = owner.root / "watch/rechecks"
    target = tmp_path / "foreign"
    target.mkdir(mode=0o700)
    sentinel = target / "ledger.json"
    sentinel.write_text("keep-private")
    sentinel.chmod(0o644)
    if layer == "directory":
        (path / "ledger.json").unlink()
        path.rmdir()
        path.symlink_to(target, target_is_directory=True)
    else:
        path = path / "ledger.json"
        path.unlink()
        path.symlink_to(sentinel)
    restart = reopened(owner)
    with error("gitlab_storage_error"):
        restart.resource_revision()
    assert (
        sentinel.read_text() == "keep-private"
        and sentinel.stat().st_mode & 0o777 == 0o644
    )


def test_missing_active_subtree_does_not_create_fresh_state(owned):
    owner, store = owned
    receipt = admit(store)
    path = owner.root / "watch/rechecks"
    (path / "ledger.json").unlink()
    path.rmdir()
    with error("gitlab_storage_error"):
        store.finish(receipt["result"]["attempt_id"], "unknown", "interrupted")
    assert not path.exists()


def test_cold_missing_previously_accepted_subtree_is_not_legacy_absence(owned):
    owner, store = owned
    admit(store)
    path = owner.root / "watch/rechecks"
    (path / "ledger.json").unlink()
    path.rmdir()
    restart = reopened(owner)
    with error("gitlab_storage_error"):
        restart.resource_revision()
    assert not path.exists()


@pytest.mark.parametrize("part", ["anchor_missing", "anchor_corrupt", "marker_only"])
def test_partial_presence_pair_does_not_adopt_or_create_fresh_state(owned, part):
    owner, store = owned
    admit(store)
    anchor = owner.root / "watch/rechecks-owner.json"
    directory = owner.root / "watch/rechecks"
    if part == "anchor_missing":
        anchor.unlink()
    elif part == "anchor_corrupt":
        anchor.write_text("foreign")
    else:
        (directory / "ledger.json").unlink()
        directory.rmdir()
    before = {
        str(path): path.read_bytes() for path in owner.root.rglob("*") if path.is_file()
    }
    restart = reopened(owner)
    with error("gitlab_storage_error"):
        restart.request("explicit")
    assert {
        str(path): path.read_bytes() for path in owner.root.rglob("*") if path.is_file()
    } == before


def test_unknown_programming_error_is_not_converted_to_optional_unavailable(
    owned, monkeypatch
):
    owner, store = owned
    admit(store)

    def bug(*args, **kwargs):
        raise RuntimeError("synthetic programming bug")

    monkeypatch.setattr(StateFiles, "read", bug)
    with pytest.raises(RuntimeError, match="programming bug"):
        reopened(owner)


def test_checked_generation_is_persisted_and_changes_resource_revision(owned):
    owner, store = owned
    store.checked("g2", ACCOUNT)
    first = store.resource_revision()
    store.checked("g2", ACCOUNT)
    assert store.resource_revision() == first
    assert reopened(owner).current_account("g2") == ACCOUNT
    assert store.current_account("g3") is None
    store.checked("g3", {**ACCOUNT, "user_id": 205})
    assert int(store.resource_revision()[2:]) > int(first[2:])
