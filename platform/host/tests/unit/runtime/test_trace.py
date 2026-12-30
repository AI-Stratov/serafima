import asyncio
import sqlite3

import pytest
from serafima_plugin_api import ConfigError, ServiceError

from infrastructure.container.runtime import open_runtime
from application.runtime.lifecycle import RuntimeState
from infrastructure.runtime.trace import TraceStore, TraceWriteError
from tests.unit.runtime.conftest import (
    plugin_table,
    profile_toml,
    write_profile,
)

EPOCH_ARGS = {
    "python_version": "3.13.15",
    "host_version": "0.1.0",
    "api_version": "0.1.0",
    "sdk_version": None,
    "code_digests": '{"k3fix-installed": "abc"}',
    "profile": '{"profile_version": 1}',
}


def make_record(call_id: str = "c1"):
    from domain.runtime.invocation import CallRecord
    from domain.runtime.status import CallState

    return CallRecord(
        call_id=call_id,
        run_id="r1",
        parent_call_id=None,
        epoch="e1",
        caller_instance=None,
        provider_instance="alpha",
        contract="fixture.echo.v0",
        input='{"n":1}',
        started_at="2026-01-01T00:00:00Z",
        state=CallState.RUNNING,
    )


def test_new_database_initialized(tmp_path):
    store = TraceStore.open_writer(tmp_path / "host.sqlite3")
    try:
        store.begin_epoch("e1", **EPOCH_ARGS)
        raw = sqlite3.connect(tmp_path / "host.sqlite3")
        version = raw.execute("PRAGMA user_version").fetchone()[0]
        tables = raw.execute(
            "SELECT count(*) FROM sqlite_master WHERE type='table'"
            " AND name NOT LIKE 'sqlite_%'"
        ).fetchone()[0]
        raw.close()
    finally:
        store.close()
    assert version == 1
    assert tables == 3


def test_unknown_user_version_rejected_before_writes(tmp_path):
    raw = sqlite3.connect(tmp_path / "host.sqlite3")
    raw.execute("PRAGMA user_version = 2")
    raw.commit()
    raw.close()
    with pytest.raises(ConfigError, match="неизвестная версия"):
        TraceStore.open_writer(tmp_path / "host.sqlite3")
    check = sqlite3.connect(tmp_path / "host.sqlite3")
    version = check.execute("PRAGMA user_version").fetchone()[0]
    tables = check.execute(
        "SELECT count(*) FROM sqlite_master WHERE type='table'"
    ).fetchone()[0]
    check.close()
    assert version == 2
    assert tables == 0


def test_zero_version_with_tables_rejected(tmp_path):
    raw = sqlite3.connect(tmp_path / "host.sqlite3")
    raw.execute("CREATE TABLE somebody_else (id integer)")
    raw.commit()
    raw.close()
    with pytest.raises(ConfigError, match="без версии"):
        TraceStore.open_writer(tmp_path / "host.sqlite3")


def test_recovery_marks_running_calls_interrupted(tmp_path):
    first = TraceStore.open_writer(tmp_path / "host.sqlite3")
    first.begin_epoch("e1", **EPOCH_ARGS)
    first.start_call(make_record(), '{"call_id":"c1","state":"running"}')
    first.close()

    inspecting = TraceStore.open_inspect(tmp_path / "host.sqlite3")
    assert inspecting.read_calls()[0]["state"] == "running"
    inspecting.close()

    second = TraceStore.open_writer(tmp_path / "host.sqlite3")
    recovered = second.recover_interrupted()
    calls = second.read_calls()
    events = second.read_events()
    second.close()
    assert recovered == 1
    assert calls[0]["state"] == "interrupted"
    assert any(event["kind"] == "call_interrupted" for event in events)


def test_inspect_rejects_writes(tmp_path):
    store = TraceStore.open_writer(tmp_path / "host.sqlite3")
    store.begin_epoch("e1", **EPOCH_ARGS)
    store.close()
    inspecting = TraceStore.open_inspect(tmp_path / "host.sqlite3")
    try:
        with pytest.raises(TraceWriteError):
            inspecting.emit_event("e1", None, None, "hacked", "{}")
    finally:
        inspecting.close()


class FailOnUpdate:
    def __init__(self, inner):
        self._inner = inner

    def execute(self, sql, *args):
        if sql.lstrip().upper().startswith("UPDATE CALLS"):
            raise sqlite3.OperationalError("update сломан")
        return self._inner.execute(sql, *args)

    def __enter__(self):
        self._inner.__enter__()
        return self

    def __exit__(self, *args):
        return self._inner.__exit__(*args)

    def close(self):
        return self._inner.close()


def test_terminal_write_failure_fails_runtime(tmp_path, fixtures):
    profile = write_profile(
        tmp_path,
        profile_toml(
            plugin_table("alpha", "k3fix-installed", "k3fix_installed.plugin:create")
        ),
    )

    async def scenario():
        runtime = await open_runtime(profile=profile, data_dir=tmp_path / "data")
        runtime._trace._conn = FailOnUpdate(runtime._trace._conn)
        with pytest.raises(ServiceError) as info:
            await runtime.invoke("alpha", "fixture.echo.v0", {"n": 1})
        assert info.value.code == "failed"
        assert "update сломан" in str(info.value)
        assert runtime.state is RuntimeState.FAILED
        assert runtime.ready is False
        await runtime.stop()
        assert not runtime.cleanup_pending
        assert runtime._loading_snapshot is None
        return runtime

    runtime = asyncio.run(scenario())
    store = TraceStore.open_inspect(tmp_path / "data" / "host.sqlite3")
    calls = store.read_calls()
    epoch = store.read_epoch(runtime.epoch)
    store.close()
    assert calls[0]["state"] == "running"
    assert "update сломан" in str(epoch["fatal_cause"])


def test_epoch_row_keeps_metadata(tmp_path):
    store = TraceStore.open_writer(tmp_path / "host.sqlite3")
    store.begin_epoch("e1", **EPOCH_ARGS)
    store.set_snapshot("e1", '{"revision": "r"}')
    store.finish_epoch("e1")
    row = store.read_epoch("e1")
    store.close()
    assert row["python_version"] == "3.13.15"
    assert row["host_version"] == "0.1.0"
    assert row["api_version"] == "0.1.0"
    assert row["sdk_version"] is None
    assert row["fatal_cause"] is None
    assert row["finished_at"] is not None
    assert "k3fix-installed" in row["code_digests"]
    assert "revision" in row["snapshot"]


def test_recovery_through_runtime_open(tmp_path, fixtures):
    profile = write_profile(
        tmp_path,
        profile_toml(
            plugin_table("alpha", "k3fix-installed", "k3fix_installed.plugin:create")
        ),
    )
    first = asyncio.run(open_runtime(profile=profile, data_dir=tmp_path / "data"))
    asyncio.run(first.invoke("alpha", "fixture.echo.v0", {"n": 1}))
    asyncio.run(first.close())

    raw = sqlite3.connect(tmp_path / "data" / "host.sqlite3")
    raw.execute("UPDATE calls SET state='running' WHERE state='succeeded'")
    raw.commit()
    raw.close()

    second = asyncio.run(open_runtime(profile=profile, data_dir=tmp_path / "data"))
    try:
        store = TraceStore.open_inspect(tmp_path / "data" / "host.sqlite3")
        calls = store.read_calls()
        store.close()
    finally:
        asyncio.run(second.close())
    states = sorted(call["state"] for call in calls)
    assert states == ["interrupted"]


def test_start_and_finish_call_transact(tmp_path):
    store = TraceStore.open_writer(tmp_path / "host.sqlite3")
    store.begin_epoch("e1", **EPOCH_ARGS)
    store.start_call(make_record(), '{"call_id":"c1","state":"running"}')
    store.finish_call(
        "c1",
        "succeeded",
        '{"call_id":"c1","state":"succeeded"}',
        result='{"ok":true}',
        error=None,
    )
    calls = store.read_calls()
    events = store.read_events()
    store.close()
    assert calls[0]["state"] == "succeeded"
    assert calls[0]["result"] == '{"ok":true}'
    kinds = [event["kind"] for event in events]
    assert kinds == ["epoch_started", "call_started", "call_finished"]


def test_open_writer_sets_wal_normal_and_busy_timeout(tmp_path):
    store = TraceStore.open_writer(tmp_path / "host.sqlite3")
    try:
        mode = store._conn.execute("PRAGMA journal_mode").fetchone()[0]
        sync = store._conn.execute("PRAGMA synchronous").fetchone()[0]
        busy = store._conn.execute("PRAGMA busy_timeout").fetchone()[0]
    finally:
        store.close()
    assert str(mode).lower() == "wal"
    assert int(sync) == 1
    assert int(busy) == 5000


def test_trace_payloads_redacted_by_default(tmp_path, monkeypatch):
    monkeypatch.delenv("SERAFIMA_HOST_TRACE_PAYLOADS", raising=False)
    store = TraceStore.open_writer(tmp_path / "host.sqlite3")
    try:
        store.begin_epoch("e1", **EPOCH_ARGS)
        store.start_call(make_record(), '{"call_id":"c1","state":"running"}')
        store.emit_event("e1", "alpha", "c1", "plugin.secret", '{"token":"secret"}')
        store.emit_event(
            "e1",
            "alpha",
            None,
            "runtime.area.unavailable",
            '{"area_id":"integrations"}',
        )
        store.finish_call(
            "c1",
            "failed",
            '{"call_id":"c1","state":"failed"}',
            result='{"answer":"pii"}',
            error='{"code":"boom","message":"secret body","details":{"x":1}}',
        )
        calls = store.read_calls()
        events = store.read_events()
    finally:
        store.close()
    assert calls[0]["input"] == '{"redacted":true}'
    assert calls[0]["result"] == '{"redacted":true}'
    assert calls[0]["error"] == '{"code":"boom","redacted":true}'
    by_kind = {event["kind"]: event["payload"] for event in events}
    assert by_kind["plugin.secret"] == '{"redacted":true}'
    assert by_kind["runtime.area.unavailable"] == '{"area_id":"integrations"}'


def test_trace_prune_caps_rows_and_keeps_running_calls(tmp_path):
    store = TraceStore.open_writer(
        tmp_path / "host.sqlite3",
        store_payloads=True,
        max_calls=2,
        max_events=4,
        max_epochs=2,
        prune_every=1,
    )
    try:
        for ep in ("e1", "e2", "e3"):
            store.begin_epoch(ep, **EPOCH_ARGS)
        for idx in range(1, 5):
            cid = f"c{idx}"
            store.start_call(make_record(cid), '{"call_id":"' + cid + '"}')
            if idx < 4:
                store.finish_call(cid, "succeeded", '{"state":"succeeded"}')
        calls = store.read_calls()
        events = store.read_events()
        epochs = store._conn.execute("SELECT epoch FROM epochs").fetchall()
    finally:
        store.close()
    call_ids = {row["call_id"] for row in calls}
    assert "c4" in call_ids
    assert len(calls) <= 3
    assert len(events) <= 4
    assert [row[0] for row in epochs] == ["e2", "e3"]


def test_trace_redacts_profile_creates_indexes_and_reads_root_call(
    tmp_path, monkeypatch
):
    monkeypatch.delenv("SERAFIMA_HOST_TRACE_PAYLOADS", raising=False)
    store = TraceStore.open_writer(tmp_path / "host.sqlite3")
    try:
        assert store.stores_payloads is False
        store.begin_epoch("e1", **EPOCH_ARGS)
        store.start_call(make_record("c1"), '{"call_id":"c1","state":"running"}')
        store.finish_call(
            "c1",
            "succeeded",
            '{"call_id":"c1","state":"succeeded"}',
            result='{"ok":true}',
            epoch="e1",
            provider_instance="alpha",
        )
        with pytest.raises(TraceWriteError, match="не найден"):
            store.finish_call(
                "missing",
                "succeeded",
                '{"call_id":"missing","state":"succeeded"}',
                epoch="e1",
                provider_instance="alpha",
            )
        epoch = store.read_epoch("e1")
        root_call = store.read_root_call("r1")
        indexes = {
            row[0]
            for row in store._conn.execute(
                "SELECT name FROM sqlite_master WHERE type='index'"
                " AND name LIKE 'idx_%'"
            ).fetchall()
        }
    finally:
        store.close()
    assert epoch["profile"] == '{"redacted":true}'
    assert root_call is not None
    assert root_call["call_id"] == "c1"
    assert store_missing_check(tmp_path / "host.sqlite3") is None
    assert indexes == {
        "idx_calls_run_id",
        "idx_calls_epoch",
        "idx_events_epoch",
        "idx_events_call_id",
    }


def store_missing_check(path):
    inspecting = TraceStore.open_inspect(path)
    try:
        return inspecting.read_root_call("unknown-run")
    finally:
        inspecting.close()


def test_wait_failure_and_wait_ready_are_event_driven_without_sleep(
    tmp_path, fixtures, monkeypatch
):
    async def forbid_sleep(_delay):
        raise AssertionError("wait_ready/wait_failure must not poll via asyncio.sleep")

    profile = write_profile(
        tmp_path,
        profile_toml(
            plugin_table("alpha", "k3fix-installed", "k3fix_installed.plugin:create"),
            host="[host]\ngrace_seconds = 0\n",
        ),
    )

    async def scenario():
        runtime = await open_runtime(profile=profile, data_dir=tmp_path / "data")
        monkeypatch.setattr(asyncio, "sleep", forbid_sleep)
        await runtime.wait_ready()
        waiter = asyncio.create_task(runtime.wait_failure())
        await asyncio.gather(runtime.stop(), waiter)
        assert waiter.result() is None

    asyncio.run(scenario())


def test_buffered_trace_store_batches_and_flushes_reads(tmp_path):
    store = TraceStore.open_writer(
        tmp_path / "buffered.sqlite3", store_payloads=True, buffered=True
    )
    try:
        store.begin_epoch("e1", **EPOCH_ARGS)
        for idx in range(5):
            cid = f"bc-{idx}"
            store.start_call(make_record(cid), f'{{"call_id":"{cid}"}}')
            store.finish_call(
                cid,
                "succeeded",
                '{"state":"succeeded"}',
                result='{"ok":true}',
                epoch="e1",
                provider_instance="alpha",
            )
        calls = store.read_calls()
        assert len(calls) == 5
        assert all(row["state"] == "succeeded" for row in calls)
    finally:
        store.close()


def test_buffered_trace_store_writer_exception_never_deadlocks(tmp_path):
    store = TraceStore.open_writer(
        tmp_path / "boom.sqlite3", store_payloads=True, buffered=True
    )

    def boom(_batches):
        raise RuntimeError("unexpected writer failure")

    store._commit_batches = boom
    store.start_call(make_record("boom-1"), '{"call_id":"boom-1"}')
    with pytest.raises(TraceWriteError, match="unexpected writer failure"):
        store.flush()
    with pytest.raises(TraceWriteError, match="unexpected writer failure"):
        store.close()
