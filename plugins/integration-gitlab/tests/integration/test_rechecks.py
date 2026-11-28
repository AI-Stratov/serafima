"""Managed explicit rechecks preserve the prior report and survive caller loss."""

import asyncio
import copy
import json

import pytest
from serafima_plugin_api import ServiceError
from serafima_gitlab.application.review import ReviewService
from serafima_gitlab.watch_contracts import project_ref, revision_value

from test_watch import CTX, URL, configure, replace
from test_watch import opened  # noqa: F401


async def unknown(opened, *, legacy=True):
    plugin, credentials, fixture, _ = opened
    replace(credentials)
    original = plugin._env.call

    async def invalid(alias, payload, context):
        fixture.model_calls.append({"alias": alias})
        return {
            "message": {"role": "assistant", "content": "not JSON", "tool_calls": []},
            "finish_reason": "stop",
        }

    plugin._env.call = invalid
    try:
        if legacy:
            selected = plugin._store.snapshot()
            async with plugin._operation(selected) as (config, reader):
                snapshot = await reader.collect(URL)
                path, _ = reader._mr_identity(URL)
                project = project_ref(
                    {
                        "instance_url": selected.base_url,
                        "project_id": snapshot.revision.project_id,
                        "path_with_namespace": path,
                    }
                )
                pin = revision_value(snapshot.revision)
                plugin._watcher.store.begin_manual(project, pin)
                fence = lambda: plugin._watcher.fence(selected)
                prior = await ReviewService(
                    reader,
                    plugin._watcher._model("analysis_model", fence),
                    plugin._watcher._model("review_model", fence),
                    plugin._watcher.reports,
                    config,
                ).analyze(
                    URL, CTX, expected_revision=snapshot.revision, snapshot=snapshot
                )
                plugin._watcher.store.finish_manual(project, pin, prior["report_id"])
        else:
            prior = await plugin.review({"url": URL}, CTX)
    finally:
        plugin._env.call = original
    assert prior["status"] == "verification_unknown"
    before = len(fixture.calls), len(fixture.model_calls)
    history = await plugin.manual_reviews({"limit": 8}, CTX)
    assert (len(fixture.calls), len(fixture.model_calls)) == before
    item = history["items"][0]
    assert item["ref"]["report_id"] == prior["report_id"]
    assert item["account_binding"] == (
        "unverified_legacy" if legacy else "recorded_current_generation"
    )
    assert (item["account"] is None) is legacy
    return prior, item


async def intent(plugin, item, request="recheck"):
    payload = {"prior_report": item["ref"], "revision_json": item["revision_json"]}
    status = await plugin.recheck_status(payload, CTX)
    return {
        **payload,
        "request_id": request,
        "expected_resource_revision": status["resource_revision"],
    }


async def settled(plugin, item):
    async with asyncio.timeout(2):
        while True:
            status = await plugin.recheck_status(
                {"prior_report": item["ref"], "revision_json": item["revision_json"]},
                CTX,
            )
            if status["attempt"] and status["attempt"]["status"] not in {
                "pending",
                "analyzing",
            }:
                return status["attempt"]
            await asyncio.sleep(0)


@pytest.mark.asyncio
async def test_disabled_watch_manual_history_admission_and_report_use_normal_owned_api(
    opened,
):
    plugin, _, fixture, _ = opened
    prior, item = await unknown(opened)
    body = await intent(plugin, item)
    calls = len(fixture.model_calls)
    receipt = await plugin.recheck(body, CTX)
    assert receipt["result"]["status"] == "pending"
    assert len(fixture.model_calls) == calls
    assert plugin._watcher.store.status()["enabled"] is False
    assert await plugin.recheck(copy.deepcopy(body), CTX) == receipt
    assert (await plugin.recheck_request({"request_id": body["request_id"]}, CTX))[
        "receipt"
    ] == receipt
    assert await plugin._watcher.process_once() is True
    terminal = await settled(plugin, item)
    assert (
        terminal["status"] == "reviewed"
        and terminal["report_ref"]["report_id"] != prior["report_id"]
    )
    assert len(fixture.model_calls) == calls + 2
    after = len(fixture.model_calls)
    assert (await plugin.review({"url": URL}, CTX))["report_id"] == terminal[
        "report_ref"
    ]["report_id"]
    assert len(fixture.model_calls) == after
    assert (
        plugin._watcher.reports.read_exact(
            prior["report_id"],
            prior["revision"]["project_id"],
            prior["revision"]["mr_iid"],
        )[0]
        == prior
    )
    report = await plugin.review_report(
        {"ref": terminal["report_ref"], "revision_json": item["revision_json"]}, CTX
    )
    assert json.loads(report["report_json"])["previous_report_id"] == prior["report_id"]
    assert report["ref"]["report_sha256"] != report["ref"]["report_id"]
    before = len(fixture.calls), len(fixture.model_calls)
    history = await plugin.manual_reviews({"limit": 8}, CTX)
    assert (len(fixture.calls), len(fixture.model_calls)) == before
    assert history["items"][0]["ref"] == terminal["report_ref"]
    assert history["items"][0]["account_binding"] == "recorded_current_generation"
    with pytest.raises(ServiceError) as caught:
        await plugin.recheck(
            await intent(plugin, history["items"][0], "not-unknown"), CTX
        )
    assert caught.value.code == "not_eligible" and len(fixture.model_calls) == after


@pytest.mark.asyncio
async def test_admitted_held_model_survives_caller_close_lost_ack_and_exact_duplicate(
    opened,
):
    plugin, _, fixture, _ = opened
    _, item = await unknown(opened)
    fixture.hold_model = True
    run = asyncio.create_task(plugin.run())
    try:
        body = await intent(plugin, item)
        receipt = await plugin.recheck(body, CTX)
        await asyncio.wait_for(fixture.entered.wait(), 2)
        before = len(fixture.model_calls)
        assert (await plugin.recheck_request({"request_id": "recheck"}, CTX))[
            "receipt"
        ] == receipt
        assert await plugin.recheck(body, CTX) == receipt
        status_read = asyncio.create_task(
            plugin.recheck_status(
                {"prior_report": item["ref"], "revision_json": item["revision_json"]},
                CTX,
            )
        )
        status_read.cancel()
        with pytest.raises(asyncio.CancelledError):
            await status_read
        assert (
            plugin._watcher.analysis_lock.locked()
            and len(fixture.model_calls) == before
        )
        interim = await plugin.manual_reviews({"limit": 8}, CTX)
        assert interim["items"][0]["is_prior"] is True
        assert interim["items"][0]["account_binding"] == "unverified_legacy"
        assert interim["items"][0]["account"] is None
        assert interim["items"][0]["ref"] == item["ref"]
        fixture.release.set()
        terminal = await settled(plugin, item)
        assert (
            terminal["status"] == "reviewed" and len(fixture.model_calls) == before + 1
        )
        assert (await plugin.recheck_request({"request_id": "recheck"}, CTX))[
            "receipt"
        ] == receipt
    finally:
        fixture.release.set()
        await plugin.close()
        await run


@pytest.mark.asyncio
@pytest.mark.parametrize("started", [False, True])
async def test_owner_close_and_cold_unfinished_are_visible_unknown_without_replay(
    opened, started
):
    plugin, _, fixture, create = opened
    _, item = await unknown(opened)
    body = await intent(plugin, item)
    receipt = await plugin.recheck(body, CTX)
    fixture.hold_model = True
    run = asyncio.create_task(plugin.run()) if started else None
    if started:
        await asyncio.wait_for(fixture.entered.wait(), 2)
    await plugin.close()
    if run is not None:
        await run
    count = len(fixture.model_calls)
    restart = create()
    await restart.open()
    try:
        assert (await restart.recheck_request({"request_id": "recheck"}, CTX))[
            "receipt"
        ] == receipt
        status = await settled(restart, item)
        assert (
            status["status"] == "unknown"
            and status["reason_code"] == "interrupted"
            and status["report_ref"] is None
        )
        assert await restart._watcher.process_once() is False
        with pytest.raises(ServiceError) as caught:
            await restart.review({"url": URL}, CTX)
        assert caught.value.code == "analysis_unknown"
        assert len(fixture.model_calls) == count
        new_body = await intent(restart, item, "explicit-after-unknown")
        await restart.recheck(new_body, CTX)
        assert (
            restart._watcher.rechecks.store.head(
                {
                    "instance_url": item["ref"]["instance_url"],
                    "project_id": item["ref"]["project_id"],
                    "path_with_namespace": "team/repo",
                },
                json.loads(item["revision_json"]),
            )["parent_attempt_id"]
            == status["attempt_id"]
        )
    finally:
        await restart.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "field,value",
    [
        ("provider_instance_id", "foreign"),
        ("report_sha256", "f" * 64),
        ("report_id", "f" * 64),
        ("project_id", 999),
    ],
)
async def test_foreign_or_changed_report_ref_never_admits_a_model(opened, field, value):
    plugin, _, fixture, _ = opened
    _, item = await unknown(opened)
    body = await intent(plugin, item)
    body["prior_report"] = {**body["prior_report"], field: value}
    before = len(fixture.model_calls)
    with pytest.raises(ServiceError):
        await plugin.recheck(body, CTX)
    assert plugin._watcher.rechecks.store.heads() == {}
    assert len(fixture.model_calls) == before


@pytest.mark.asyncio
async def test_changed_pin_or_connection_after_admission_is_not_a_new_subject(opened):
    plugin, credentials, fixture, _ = opened
    _, item = await unknown(opened)
    await plugin.recheck(await intent(plugin, item), CTX)
    before = len(fixture.model_calls)
    fixture.advance()
    assert await plugin._watcher.process_once()
    terminal = await settled(plugin, item)
    assert (
        terminal["status"] == "stale" and terminal["reason_code"] == "revision_changed"
    )
    assert terminal["report_ref"] is None and len(fixture.model_calls) == before


@pytest.mark.asyncio
async def test_generation_change_during_model_is_unknown_and_does_not_call_verifier(
    opened,
):
    plugin, credentials, fixture, _ = opened
    _, item = await unknown(opened)
    await plugin.recheck(await intent(plugin, item), CTX)
    fixture.hold_model = True
    work = asyncio.create_task(plugin._watcher.process_once())
    try:
        await asyncio.wait_for(fixture.entered.wait(), 2)
        before = len(fixture.model_calls)
        replace(credentials, "rotated-synthetic-token")
        fixture.release.set()
        assert await work
        terminal = await settled(plugin, item)
        assert (
            terminal["status"] == "unknown"
            and terminal["reason_code"] == "connection_changed"
        )
        assert terminal["report_ref"] is None and len(fixture.model_calls) == before
    finally:
        fixture.release.set()
        await asyncio.gather(work, return_exceptions=True)


@pytest.mark.asyncio
async def test_report_saved_before_publication_cut_is_not_latest_authority_or_replayed(
    opened, monkeypatch
):
    plugin, _, fixture, _ = opened
    prior, item = await unknown(opened)
    await plugin.recheck(await intent(plugin, item), CTX)
    owner = plugin._watcher.rechecks.store
    finish = owner.finish

    def cut(key, status, reason, ref=None):
        if ref is not None:
            raise RuntimeError("synthetic report-publish cut")
        return finish(key, status, reason, ref)

    with monkeypatch.context() as patch:
        patch.setattr(owner, "finish", cut)
        with pytest.raises(RuntimeError, match="publish cut"):
            await plugin._watcher.process_once()
    terminal = await settled(plugin, item)
    assert terminal["status"] == "unknown" and terminal["report_ref"] is None
    assert (
        plugin._watcher.reports.latest(
            prior["revision"]["project_id"], prior["revision"]["mr_iid"]
        )["report_id"]
        != prior["report_id"]
    )
    before = len(fixture.model_calls)
    with pytest.raises(ServiceError) as caught:
        await plugin.review({"url": URL}, CTX)
    assert (
        caught.value.code == "analysis_unknown" and len(fixture.model_calls) == before
    )


@pytest.mark.asyncio
async def test_corrupt_unused_recheck_feature_does_not_fail_host_run_or_connection_check(
    opened,
):
    plugin, credentials, fixture, create = opened
    replace(credentials)
    state = plugin._env.state_dir
    await plugin.close()
    directory = state / "watch/rechecks"
    directory.mkdir(mode=0o700)
    (directory / "ledger.json").write_bytes(b"corrupt")
    restart = create()
    await restart.open()
    run = asyncio.create_task(restart.run())
    try:
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        assert not run.done()
        status = await restart.watch_status({}, CTX)
        assert status["enabled"] is False and status["phase"] == "disabled"
        with pytest.raises(ServiceError) as caught:
            await restart.manual_reviews({"limit": 8}, CTX)
        assert caught.value.code == "gitlab_storage_error"
        assert len(fixture.model_calls) == 0 and len(fixture.calls) == 0
        checked = await restart.check_connection({}, CTX)
        assert checked["username"] == "fixture-owner"
        assert not run.done() and len(fixture.model_calls) == 0
        assert len(fixture.calls) == 1
    finally:
        await restart.close()
        await run


@pytest.mark.asyncio
async def test_legacy_manual_seed_is_visible_unknown_without_account_adoption_or_model_replay(
    opened,
):
    plugin, _, fixture, _ = opened
    prior, item = await unknown(opened)
    count = len(fixture.model_calls)
    await plugin.watch_configure(configure(), CTX)
    await plugin._watcher.poll_once()
    assert await plugin._watcher.process_once()
    observed = (await plugin.inbox_read({"cursor": None, "limit": 8}, CTX))["items"][0]
    assert observed["status"] == "unknown" and observed["report_ref"] is None
    assert observed["reason_code"] == "analysis_unknown"
    assert len(fixture.model_calls) == count
    saved = await plugin.review_report(
        {"ref": item["ref"], "revision_json": item["revision_json"]}, CTX
    )
    assert json.loads(saved["report_json"]) == prior


@pytest.mark.asyncio
async def test_fresh_normal_manual_publication_and_explicit_head_allow_exact_seed_adoption(
    opened,
):
    plugin, _, fixture, _ = opened
    prior, _ = await unknown(opened, legacy=False)
    count = len(fixture.model_calls)
    await plugin.watch_configure(configure(), CTX)
    await plugin._watcher.poll_once()
    assert await plugin._watcher.process_once()
    observed = (await plugin.inbox_read({"cursor": None, "limit": 8}, CTX))["items"][0]
    assert (
        observed["status"] == "unknown"
        and observed["report_ref"]["report_id"] == prior["report_id"]
    )
    assert len(fixture.model_calls) == count


@pytest.mark.asyncio
async def test_completed_explicit_head_is_seeded_without_new_model(opened):
    plugin, _, fixture, _ = opened
    _, item = await unknown(opened)
    await plugin.recheck(await intent(plugin, item), CTX)
    assert await plugin._watcher.process_once()
    terminal = await settled(plugin, item)
    count = len(fixture.model_calls)
    await plugin.watch_configure(configure(), CTX)
    await plugin._watcher.poll_once()
    assert await plugin._watcher.process_once()
    observed = (await plugin.inbox_read({"cursor": None, "limit": 8}, CTX))["items"][0]
    assert observed["report_ref"]["report_id"] == terminal["report_ref"]["report_id"]
    assert len(fixture.model_calls) == count


@pytest.mark.asyncio
@pytest.mark.parametrize("cut", ["before_publication", "before_original_finish"])
async def test_fresh_manual_publication_cut_does_not_grant_orphan_latest_after_restart(
    opened, monkeypatch, cut
):
    plugin, credentials, fixture, create = opened
    replace(credentials)
    owner = plugin._watcher

    def interrupted(*args, **kwargs):
        raise RuntimeError("synthetic publication cut")

    with monkeypatch.context() as patch:
        patch.setattr(
            owner.rechecks if cut == "before_publication" else owner.store,
            "publish" if cut == "before_publication" else "finish_manual",
            interrupted,
        )
        with pytest.raises(RuntimeError, match="publication cut"):
            await plugin.review({"url": URL}, CTX)
    assert owner.reports.latest(17, 4) is not None
    count = len(fixture.model_calls)
    await plugin.close()
    restart = create()
    await restart.open()
    try:
        with pytest.raises(ServiceError) as caught:
            await restart.review({"url": URL}, CTX)
        assert caught.value.code == "analysis_unknown"
        assert len(fixture.model_calls) == count
        assert all(
            row["status"] == "unknown" and row["report_id"] is None
            for row in restart._watcher.store.manual_claims().values()
        )
    finally:
        await restart.close()


@pytest.mark.asyncio
async def test_publication_capacity_refuses_before_first_model_and_preserves_history(
    opened, monkeypatch
):
    plugin, credentials, fixture, _ = opened
    replace(credentials)
    monkeypatch.setattr("serafima_gitlab.recheck_store.MAX_PUBLICATIONS", 0)
    with pytest.raises(ServiceError) as caught:
        await plugin.review({"url": URL}, CTX)
    assert caught.value.code == "unavailable"
    assert fixture.model_calls == []
    assert plugin._watcher.store.manual_claims() == {}
    assert plugin._watcher.rechecks.store.resource_revision() == "gr1"


@pytest.mark.asyncio
async def test_publication_checkpoint_failure_refuses_before_model_or_original_claim(
    opened, monkeypatch
):
    from serafima_gitlab.infrastructure.state_files import StateFiles

    plugin, credentials, fixture, _ = opened
    replace(credentials)
    original = StateFiles.write

    def unavailable(files, name, data, **kwargs):
        if b'"owner":"gitlab-rechecks"' in data:
            raise OSError("synthetic publication checkpoint failure")
        return original(files, name, data, **kwargs)

    monkeypatch.setattr(StateFiles, "write", unavailable)
    with pytest.raises(ServiceError) as caught:
        await plugin.review({"url": URL}, CTX)
    assert caught.value.code == "gitlab_storage_error"
    assert fixture.model_calls == []
    assert plugin._watcher.store.manual_claims() == {}
    assert plugin._watcher.reports.latest(17, 4) is None


@pytest.mark.asyncio
async def test_explicit_pending_has_priority_over_fresh_manual_revision(opened):
    plugin, _, fixture, _ = opened
    _, item = await unknown(opened)
    await plugin.recheck(await intent(plugin, item), CTX)
    calls = len(fixture.model_calls)
    fixture.advance()
    with pytest.raises(ServiceError) as caught:
        await plugin.review({"url": URL}, CTX)
    assert caught.value.code == "unavailable"
    assert len(fixture.model_calls) == calls
    assert len(plugin._watcher.store.manual_claims()) == 1


@pytest.mark.asyncio
async def test_combined_byte_reserve_refuses_recheck_before_model_without_poisoning_saved_reads(
    opened, monkeypatch
):
    plugin, _, fixture, _ = opened
    _, item = await unknown(opened)
    body = await intent(plugin, item)
    count = len(fixture.model_calls)
    monkeypatch.setattr("serafima_gitlab.recheck_store.MAX_BYTES", 8192)
    with pytest.raises(ServiceError) as caught:
        await plugin.recheck(body, CTX)
    assert caught.value.code == "unavailable"
    assert len(fixture.model_calls) == count
    assert (
        plugin._watcher.rechecks.store.resource_revision()
        == body["expected_resource_revision"]
    )
    assert await plugin.recheck_request({"request_id": body["request_id"]}, CTX) == {
        "status": "not_recorded"
    }


@pytest.mark.asyncio
async def test_fresh_publication_is_historical_after_account_rotation_and_cannot_be_rechecked(
    opened,
):
    plugin, credentials, fixture, _ = opened
    _, item = await unknown(opened, legacy=False)
    count = len(fixture.model_calls)
    replace(credentials, "synthetic-other-account")
    fixture.user = 205
    await plugin.check_connection({}, CTX)
    history = await plugin.manual_reviews({"limit": 8}, CTX)
    assert (
        history["items"][0]["account_binding"] == "historical"
        and history["items"][0]["account"] is None
    )
    with pytest.raises(ServiceError) as caught:
        await plugin.recheck(await intent(plugin, item), CTX)
    assert caught.value.code == "account_changed" and len(fixture.model_calls) == count


@pytest.mark.asyncio
@pytest.mark.parametrize("explicit", [False, True])
async def test_same_account_new_generation_is_historical_until_explicit_recheck(
    opened, explicit
):
    plugin, credentials, fixture, _ = opened
    _, item = await unknown(opened, legacy=False)
    if explicit:
        original = plugin._env.call

        async def invalid(alias, payload, context):
            fixture.model_calls.append({"alias": alias})
            return {
                "message": {
                    "role": "assistant",
                    "content": "not JSON",
                    "tool_calls": [],
                },
                "finish_reason": "stop",
            }

        plugin._env.call = invalid
        try:
            await plugin.recheck(await intent(plugin, item), CTX)
            assert await plugin._watcher.process_once()
        finally:
            plugin._env.call = original
        item = (await plugin.manual_reviews({"limit": 8}, CTX))["items"][0]
    count = len(fixture.model_calls)
    replace(credentials, "synthetic-same-account-new-key")
    await plugin.check_connection({}, CTX)
    history = await plugin.manual_reviews({"limit": 8}, CTX)
    assert history["items"][0]["account_binding"] == "historical"
    assert history["items"][0]["account"] is None
    assert (
        await plugin.review_report(
            {"ref": item["ref"], "revision_json": item["revision_json"]}, CTX
        )
    )["ref"] == item["ref"]
    with pytest.raises(ServiceError) as caught:
        await plugin.review({"url": URL}, CTX)
    assert caught.value.code == "analysis_unknown"
    await plugin.watch_configure(configure(), CTX)
    await plugin._watcher.poll_once()
    assert await plugin._watcher.process_once()
    row = (await plugin.inbox_read({"cursor": None, "limit": 8}, CTX))["items"][0]
    assert row["status"] == "unknown" and row["report_ref"] is None
    assert len(fixture.model_calls) == count
    receipt = await plugin.recheck(
        await intent(plugin, item, "new-generation-retry"), CTX
    )
    assert (
        receipt["result"]["status"] == "pending" and len(fixture.model_calls) == count
    )
    assert (
        plugin._watcher.rechecks.store.head(
            row["project"], json.loads(row["revision_json"])
        )["connection_revision"]
        == credentials.status()["resource_revision"]
    )
    assert await plugin._watcher.process_once()
    final = await settled(plugin, item)
    assert final["status"] == "reviewed" and len(fixture.model_calls) == count + 2
    assert (await plugin.review({"url": URL}, CTX))["report_id"] == final["report_ref"][
        "report_id"
    ]
    assert len(fixture.model_calls) == count + 2


@pytest.mark.asyncio
async def test_valid_retained_other_origin_does_not_hide_current_origin_history(opened):
    plugin, credentials, fixture, _ = opened
    prior, previous = await unknown(opened)
    old_raw = plugin._watcher.reports.read_claimed(prior["report_id"])[1]
    origin = "https://other-git.example"
    url = origin + "/team/repo/-/merge_requests/4"
    replace(credentials, "synthetic-other-origin", url=origin)
    fixture.base.mr["web_url"] = url
    report = await plugin.review({"url": url}, CTX)
    calls = len(fixture.calls), len(fixture.model_calls)
    history = await plugin.manual_reviews({"limit": 8}, CTX)
    assert (len(fixture.calls), len(fixture.model_calls)) == calls
    assert len(history["items"]) == 1
    current = history["items"][0]
    assert current["ref"]["instance_url"] == origin
    assert current["ref"]["report_id"] == report["report_id"]
    assert current["account_binding"] == "recorded_current_generation"
    assert (
        await plugin.review_report(
            {"ref": current["ref"], "revision_json": current["revision_json"]}, CTX
        )
    )["ref"] == current["ref"]
    with pytest.raises(ServiceError) as caught:
        await plugin.recheck_status(
            {
                "prior_report": previous["ref"],
                "revision_json": previous["revision_json"],
            },
            CTX,
        )
    assert caught.value.code == "not_found"
    assert plugin._watcher.reports.read_claimed(prior["report_id"])[1] == old_raw
    path = plugin._env.state_dir / "reviews" / (prior["report_id"] + ".json")
    path.write_bytes(b"corrupt retained report")
    with pytest.raises(ServiceError) as caught:
        await plugin.manual_reviews({"limit": 8}, CTX)
    assert caught.value.code == "gitlab_storage_error"


@pytest.mark.asyncio
async def test_retained_reverse_proxy_origin_is_correlated_by_original_subject_hash(
    opened,
):
    plugin, _, _, _ = opened
    project = project_ref(
        {
            "instance_url": "https://git.example/gitlab",
            "project_id": 17,
            "path_with_namespace": "team/repo",
        }
    )
    _, item = await unknown(opened)
    pin = json.loads(item["revision_json"])
    report = {"web_url": "https://git.example/gitlab/team/repo/-/merge_requests/4"}
    key = plugin._watcher.store.subject_key(project, pin)
    assert plugin._watcher.rechecks._manual_project(report, pin, key, None) == project
    from serafima_gitlab.domain.ports import ReportStorageError

    with pytest.raises(ReportStorageError):
        plugin._watcher.rechecks._manual_project(report, pin, "f" * 64, None)


@pytest.mark.asyncio
async def test_changed_fullpin_before_explicit_admission_refuses_without_model(opened):
    plugin, _, fixture, _ = opened
    _, item = await unknown(opened)
    count = len(fixture.model_calls)
    fixture.advance()
    with pytest.raises(ServiceError) as caught:
        await plugin.recheck(await intent(plugin, item), CTX)
    assert caught.value.code == "revision_changed" and len(fixture.model_calls) == count


@pytest.mark.asyncio
async def test_automatic_only_unknown_uses_owned_inbox_ref_for_one_explicit_recheck(
    opened,
):
    plugin, credentials, fixture, _ = opened
    replace(credentials)
    await plugin.watch_configure(configure(), CTX)
    await plugin._watcher.poll_once()
    original = plugin._env.call

    async def invalid(alias, payload, context):
        fixture.model_calls.append({"alias": alias})
        return {
            "message": {"role": "assistant", "content": "not JSON", "tool_calls": []},
            "finish_reason": "stop",
        }

    plugin._env.call = invalid
    try:
        assert await plugin._watcher.process_once()
    finally:
        plugin._env.call = original
    row = (await plugin.inbox_read({"cursor": None, "limit": 8}, CTX))["items"][0]
    assert row["status"] == "unknown" and row["report_ref"] is not None
    assert (await plugin.manual_reviews({"limit": 8}, CTX))["items"] == []
    ref = {key: value for key, value in row["report_ref"].items() if key != "inbox_id"}
    owned = {"ref": ref, "revision_json": row["revision_json"]}
    prior = await plugin.review_report(owned, CTX)
    count = len(fixture.model_calls)
    receipt = await plugin.recheck(await intent(plugin, owned), CTX)
    assert (
        receipt["result"]["prior_report"] == ref and len(fixture.model_calls) == count
    )
    assert await plugin._watcher.process_once()
    final = await settled(plugin, owned)
    assert final["status"] == "reviewed" and len(fixture.model_calls) == count + 2
    current = (await plugin.inbox_read({"cursor": None, "limit": 8}, CTX))["items"][0]
    assert current["report_ref"] == {**final["report_ref"], "inbox_id": row["inbox_id"]}
    assert await plugin.review_report(owned, CTX) == prior


@pytest.mark.asyncio
async def test_actual_killed_owner_reopens_same_admission_unknown_without_model_replay(
    opened,
):
    import subprocess
    import sys
    from pathlib import Path

    plugin, _, fixture, create = opened
    directory = plugin._env.state_dir.parent
    await plugin.close()
    worker = Path(__file__).with_name("recheck_crash_worker.py")
    with (directory / "child.log").open("wb") as log:
        child = subprocess.Popen(
            [sys.executable, "-B", str(worker), str(directory)],
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        try:
            async with asyncio.timeout(8):
                while not (directory / "held.json").exists():
                    assert child.poll() is None
                    await asyncio.sleep(0.01)
            held = json.loads((directory / "held.json").read_bytes())
            assert held["pid"] == child.pid
            child.kill()
            assert await asyncio.to_thread(child.wait, 5) == -9
        finally:
            if child.poll() is None:
                child.kill()
                await asyncio.to_thread(child.wait, 5)
    restart = create()
    await restart.open()
    try:
        receipt = await restart.recheck_request({"request_id": "crash-explicit"}, CTX)
        assert receipt == {"status": "done", "receipt": held["receipt"]}
        status = await restart.recheck_status(held["read"], CTX)
        assert status["attempt"]["status"] == "unknown"
        assert status["attempt"]["reason_code"] == "interrupted"
        assert (
            status["attempt"]["attempt_id"] == held["receipt"]["result"]["attempt_id"]
        )
        assert status["attempt"]["report_ref"] is None
        assert not await restart._watcher.process_once()
        assert fixture.model_calls == []
        assert child.poll() == -9
    finally:
        await restart.close()


@pytest.mark.asyncio
async def test_malformed_remote_account_is_expected_refusal_not_invalid_store_or_programming_failure(
    opened,
):
    import httpx

    plugin, credentials, fixture, _ = opened
    replace(credentials)
    original = fixture.http

    async def invalid(request):
        if request.url.path == "/api/v4/user":
            fixture.calls.append(request)
            return httpx.Response(200, json={"id": 204, "username": "invalid\naccount"})
        return await original(request)

    fixture.http = invalid
    with pytest.raises(ServiceError) as caught:
        await plugin.check_connection({}, CTX)
    assert caught.value.code == "invalid_response"
    assert fixture.model_calls == []
    assert plugin._watcher.rechecks.store.resource_revision() == "gr1"
