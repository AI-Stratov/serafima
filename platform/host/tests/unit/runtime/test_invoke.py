import asyncio
import json
import uuid

import pytest
from serafima_plugin_api import ServiceError, ServiceRef

from infrastructure.runtime.trace import TraceStore
from tests.unit.runtime.conftest import (
    open_test_runtime,
    plugin_table,
    profile_toml,
    write_profile,
)

CONTRACT = "fixture.echo.v0"


def one_alpha(tmp_path, config: str = "{}"):
    profile = write_profile(
        tmp_path,
        profile_toml(
            plugin_table(
                "alpha",
                "k3fix-installed",
                "k3fix_installed.plugin:create",
                config=config,
            )
        ),
    )
    return open_test_runtime(tmp_path, profile)


def two_instances(tmp_path, behavior: str | None = None):
    config = "{requires_dep = true, plugin_id = 'fixture.echo2'}"
    if behavior:
        config = (
            "{requires_dep = true, plugin_id = 'fixture.echo2',"
            f" behavior = '{behavior}'}}"
        )
    profile = write_profile(
        tmp_path,
        profile_toml(
            plugin_table("alpha", "k3fix-installed", "k3fix_installed.plugin:create"),
            plugin_table(
                "beta",
                "k3fix-installed",
                "k3fix_installed.plugin:create",
                config=config,
                bindings="{dep = 'alpha'}",
            ),
        ),
    )
    return open_test_runtime(tmp_path, profile)


def read_calls(runtime) -> list:
    store = TraceStore.open_inspect(runtime._data_dir / "host.sqlite3")
    calls = store.read_calls()
    store.close()
    return calls


def read_events(runtime) -> list:
    store = TraceStore.open_inspect(runtime._data_dir / "host.sqlite3")
    events = store.read_events()
    store.close()
    return events


def expect_code(action, code: str) -> ServiceError:
    with pytest.raises(ServiceError) as info:
        action()
    assert info.value.code == code
    return info.value


def service_ref(runtime) -> ServiceRef:
    instance = runtime.snapshot.to_json()["instances"][0]
    contribution = next(item for item in instance["contributions"] if item["services"])
    return ServiceRef(**contribution["services"][CONTRACT])


def test_root_invoke_success_recorded(tmp_path, fixtures):
    runtime = one_alpha(tmp_path)
    try:
        result = asyncio.run(runtime.invoke("alpha", CONTRACT, {"n": 1}))
        epoch = runtime.epoch
    finally:
        asyncio.run(runtime.close())
    assert result["echo"] == {"n": 1}
    assert result["instance"] == "alpha"
    calls = read_calls(runtime)
    assert len(calls) == 1
    call = calls[0]
    assert call["state"] == "succeeded"
    assert call["provider_instance"] == "alpha"
    assert call["contract"] == CONTRACT
    assert call["epoch"] == epoch
    assert json.loads(call["input"]) == {"n": 1}


def test_payload_and_result_json_isolation(tmp_path, fixtures):
    runtime = one_alpha(tmp_path)
    try:
        payload = {"marker": "first"}
        result = asyncio.run(runtime.invoke("alpha", CONTRACT, payload))
        payload["marker"] = "changed"
        result["echo"]["marker"] = "mutated"
        isolated = asyncio.run(runtime.invoke("alpha", CONTRACT, {"marker": "second"}))
        calls = read_calls(runtime)
    finally:
        asyncio.run(runtime.close())
    assert json.loads(calls[0]["input"]) == {"marker": "first"}
    assert json.loads(calls[0]["result"]) == {
        "echo": {"marker": "first"},
        "instance": "alpha",
    }
    assert json.loads(calls[1]["input"]) == {"marker": "second"}
    assert isolated["echo"] == {"marker": "second"}


def test_handler_input_isolated_from_caller(tmp_path, fixtures):
    runtime = one_alpha(tmp_path, config="{behavior = 'mutate_input'}")
    try:
        payload = {"marker": "keep"}
        result = asyncio.run(runtime.invoke("alpha", CONTRACT, payload))
    finally:
        asyncio.run(runtime.close())
    assert payload == {"marker": "keep"}
    assert result["echo"] == {"marker": "keep", "injected": True}


def test_parent_child_run_identity(tmp_path, fixtures):
    runtime = two_instances(tmp_path, behavior="chain")
    try:
        result = asyncio.run(runtime.invoke("beta", CONTRACT, {"start": True}))
    finally:
        asyncio.run(runtime.close())
    calls = read_calls(runtime)
    assert all(call["state"] == "succeeded" for call in calls)
    parent, child = calls[0], calls[1]
    assert parent["provider_instance"] == "beta"
    assert child["provider_instance"] == "alpha"
    assert child["call_id"] != parent["call_id"]
    assert child["run_id"] == parent["run_id"]
    assert child["parent_call_id"] == parent["call_id"]
    assert child["caller_instance"] == "beta"
    assert parent["parent_call_id"] is None
    assert result["child"]["echo"] == {"from": "chain"}


def test_env_call_without_context_starts_new_run(tmp_path, fixtures):
    runtime = two_instances(tmp_path, behavior="chain_no_context")
    try:
        asyncio.run(runtime.invoke("beta", CONTRACT, {}))
    finally:
        asyncio.run(runtime.close())
    calls = read_calls(runtime)
    parent, child = calls[0], calls[1]
    assert child["run_id"] != parent["run_id"]
    assert child["caller_instance"] == "beta"
    assert child["parent_call_id"] is None
    assert json.loads(child["input"]) == {"from": "chain"}


def test_stale_context_rejected(tmp_path, fixtures):
    from k3fix_installed.plugin import CONTEXTS

    runtime = one_alpha(tmp_path, config="{behavior = 'save_context'}")
    try:
        asyncio.run(runtime.invoke("alpha", CONTRACT, {}))
        context = CONTEXTS[-1]
        expect_code(
            lambda: asyncio.run(runtime.invoke("alpha", CONTRACT, {}, context=context)),
            "invalid_context",
        )
    finally:
        CONTEXTS.clear()
        asyncio.run(runtime.close())
    calls = read_calls(runtime)
    assert len(calls) == 1
    assert calls[0]["state"] == "succeeded"


def test_foreign_context_rejected(tmp_path, fixtures):
    from k3fix_installed.plugin import CONTEXTS

    profile = write_profile(
        tmp_path,
        profile_toml(
            plugin_table(
                "alpha",
                "k3fix-installed",
                "k3fix_installed.plugin:create",
                config="{behavior = 'save_context'}",
            ),
            plugin_table(
                "beta",
                "k3fix-installed",
                "k3fix_installed.plugin:create",
                config="{plugin_id = 'fixture.echo2', requires_dep = true}",
                bindings="{dep = 'alpha'}",
            ),
        ),
    )
    runtime = open_test_runtime(tmp_path, profile)
    try:
        asyncio.run(runtime.invoke("alpha", CONTRACT, {}))
        context = CONTEXTS[-1]
        expect_code(
            lambda: asyncio.run(runtime.invoke("beta", CONTRACT, {}, context=context)),
            "invalid_context",
        )
    finally:
        CONTEXTS.clear()
        asyncio.run(runtime.close())


def test_service_error_fails_only_call(tmp_path, fixtures):
    runtime = one_alpha(tmp_path, config="{behavior = 'fail_service'}")
    try:
        error = expect_code(
            lambda: asyncio.run(runtime.invoke("alpha", CONTRACT, {"marker": "m"})),
            "fixture_failed",
        )
        assert error.details == {"marker": "m"}
    finally:
        asyncio.run(runtime.close())
    recorded = json.loads(read_calls(runtime)[0]["error"])
    assert recorded["code"] == "fixture_failed"
    assert recorded["details"] == {"marker": "m"}
    assert recorded["message"] == "управляемая ошибка fixture"


def test_unexpected_error_wrapped_as_failed(tmp_path, fixtures):
    runtime = one_alpha(tmp_path, config="{behavior = 'fail_unexpected'}")
    try:
        expect_code(
            lambda: asyncio.run(runtime.invoke("alpha", CONTRACT, {})), "failed"
        )
    finally:
        asyncio.run(runtime.close())
    error = json.loads(read_calls(runtime)[0]["error"])
    assert error["code"] == "failed"
    assert "RuntimeError" in error["details"]["exception_type"]


def test_cancellation_recorded_and_propagates(tmp_path, fixtures):
    runtime = one_alpha(tmp_path, config="{behavior = 'sleep'}")
    try:

        async def scenario():
            task = asyncio.create_task(runtime.invoke("alpha", CONTRACT, {"n": 1}))
            for _ in range(50):
                await asyncio.sleep(0)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

        asyncio.run(scenario())
    finally:
        asyncio.run(runtime.close())
    call = read_calls(runtime)[0]
    assert call["state"] == "cancelled"
    assert call["result"] is None


def test_invoke_unknown_instance_and_contract(tmp_path, fixtures):
    runtime = one_alpha(tmp_path)
    try:
        expect_code(
            lambda: asyncio.run(runtime.invoke("ghost", CONTRACT, {})), "unavailable"
        )
        expect_code(
            lambda: asyncio.run(runtime.invoke("alpha", "fixture.ghost.v0", {})),
            "unsupported",
        )
    finally:
        asyncio.run(runtime.close())


def test_emit_event_written(tmp_path, fixtures):
    runtime = one_alpha(tmp_path, config="{behavior = 'emit'}")
    try:
        result = asyncio.run(runtime.invoke("alpha", CONTRACT, {"marker": "e1"}))
    finally:
        asyncio.run(runtime.close())
    assert result["emitted"] is True
    events = read_events(runtime)
    marker = [event for event in events if event["kind"] == "fixture_event"]
    assert len(marker) == 1
    assert json.loads(marker[0]["payload"]) == {"marker": "e1"}


def test_emit_bad_payload_fails_call(tmp_path, fixtures):
    runtime = one_alpha(tmp_path, config="{behavior = 'emit_bad'}")
    try:
        expect_code(
            lambda: asyncio.run(runtime.invoke("alpha", CONTRACT, {})), "bad_request"
        )
    finally:
        asyncio.run(runtime.close())
    assert read_calls(runtime)[0]["state"] == "failed"


def test_call_ref_success_and_gates(tmp_path, fixtures):
    profile = write_profile(
        tmp_path,
        profile_toml(
            plugin_table(
                "alpha",
                "k3fix-installed",
                "k3fix_installed.plugin:create",
                config="{with_service = true}",
            )
        ),
    )
    runtime = open_test_runtime(tmp_path, profile)
    try:
        ref = service_ref(runtime)
        result = asyncio.run(runtime.call_ref(ref, {"n": 2}))
        assert result["echo"] == {"n": 2}

        def broken(**overrides: object) -> ServiceRef:
            values = {
                "instance_id": ref.instance_id,
                "contract": ref.contract,
                "host_epoch": ref.host_epoch,
                "catalog_revision": ref.catalog_revision,
            }
            values.update(overrides)
            return ServiceRef(**values)

        gates = {
            "stale_host_epoch": broken(host_epoch=str(uuid.uuid4())),
            "stale_catalog_revision": broken(catalog_revision="0" * 64),
            "unavailable": broken(instance_id="ghost"),
            "unsupported": broken(contract="fixture.ghost.v0"),
        }
        for code, broken_ref in gates.items():
            expect_code(
                lambda broken_ref=broken_ref: asyncio.run(
                    runtime.call_ref(broken_ref, {})
                ),
                code,
            )
    finally:
        asyncio.run(runtime.close())


def test_call_ref_not_ready_before_open(tmp_path, fixtures):
    from infrastructure.container.runtime import Runtime

    profile = write_profile(
        tmp_path,
        profile_toml(
            plugin_table("alpha", "k3fix-installed", "k3fix_installed.plugin:create")
        ),
    )
    runtime = Runtime(profile=profile, data_dir=tmp_path / "data")
    ref = ServiceRef(
        instance_id="alpha",
        contract=CONTRACT,
        host_epoch=str(uuid.uuid4()),
        catalog_revision="0" * 64,
    )
    expect_code(lambda: asyncio.run(runtime.call_ref(ref, {})), "not_ready")


def test_events_carry_context(tmp_path, fixtures):
    from k3fix_installed.plugin import CONTEXTS

    runtime = one_alpha(tmp_path, config="{behavior = 'emit'}")
    try:
        asyncio.run(runtime.invoke("alpha", CONTRACT, {}))
    finally:
        CONTEXTS.clear()
        asyncio.run(runtime.close())
    events = read_events(runtime)
    kinds = [event["kind"] for event in events]
    assert "fixture_event" in kinds
    custom = next(event for event in events if event["kind"] == "custom")
    assert json.loads(custom["payload"]) == {"k": 1}
