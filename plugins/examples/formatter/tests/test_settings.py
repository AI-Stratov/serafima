import pytest
from serafima_plugin_api import ServiceError
from serafima_plugin_sdk import PluginHarness

from serafima_example_formatter.plugin import create

pytestmark = pytest.mark.asyncio

SET_CASE = "example.formatter.settings.set_case.v0"
READ = "example.formatter.settings.read.v0"
REQUESTS = "example.formatter.requests.read.v0"
HISTORY = "example.formatter.settings.history.v0"
UI_HISTORY = "example.formatter.ui.history.v0"


def payload(
    request_id: str = "r1",
    case: str = "upper",
    expected: str = "s1",
) -> dict:
    return {
        "request_id": request_id,
        "case": case,
        "expected_resource_revision": expected,
    }


def open_harness(tmp_path, artifact):
    return PluginHarness(create, {}, "formatter", tmp_path / "state", artifact)


async def test_success_writes_receipt_before_answer(tmp_path, artifact):
    async with open_harness(tmp_path, artifact) as harness:
        receipt = await harness.invoke(SET_CASE, payload())
        assert receipt == {
            "request_id": "r1",
            "command_id": "set_case",
            "input": {"case": "upper"},
            "before_revision": "s1",
            "resource_revision": "s2",
            "changed": True,
            "result": {"case": "upper"},
        }
        assert await harness.invoke(READ, {}) == {
            "case": "upper",
            "resource_revision": "s2",
        }


async def test_dedup_returns_saved_receipt(tmp_path, artifact):
    async with open_harness(tmp_path, artifact) as harness:
        first = await harness.invoke(SET_CASE, payload())
        repeat = await harness.invoke(SET_CASE, payload())
        assert repeat == first
        assert await harness.invoke(READ, {}) == {
            "case": "upper",
            "resource_revision": "s2",
        }
        changes = (await harness.invoke(HISTORY, {"limit": 10}))["changes"]
        assert [change["request_id"] for change in changes] == ["r1"]
        with pytest.raises(ServiceError) as conflict:
            await harness.invoke(SET_CASE, payload(case="lower"))
        assert conflict.value.code == "request_id_conflict"


async def test_stale_revision_leaves_no_receipt(tmp_path, artifact):
    async with open_harness(tmp_path, artifact) as harness:
        await harness.invoke(SET_CASE, payload())
        with pytest.raises(ServiceError) as stale:
            await harness.invoke(SET_CASE, payload(request_id="r2", expected="s1"))
        assert stale.value.code == "stale_revision"
        assert stale.value.details == {"current_resource_revision": "s2"}
        assert await harness.invoke(REQUESTS, {"request_id": "r2"}) == {
            "status": "not_recorded"
        }


async def test_same_case_keeps_revision_without_history(tmp_path, artifact):
    async with open_harness(tmp_path, artifact) as harness:
        await harness.invoke(SET_CASE, payload())
        receipt = await harness.invoke(
            SET_CASE, payload(request_id="r2", expected="s2")
        )
        assert receipt == {
            "request_id": "r2",
            "command_id": "set_case",
            "input": {"case": "upper"},
            "before_revision": "s2",
            "resource_revision": "s2",
            "changed": False,
            "result": {"case": "upper"},
        }
        changes = (await harness.invoke(HISTORY, {"limit": 10}))["changes"]
        assert [change["request_id"] for change in changes] == ["r1"]


async def test_expected_revision_format(tmp_path, artifact):
    async with open_harness(tmp_path, artifact) as harness:
        for expected in ["x1", "s0", "s01", "s", "S1", "s1 ", 5, None]:
            with pytest.raises(ServiceError) as bad:
                await harness.invoke(SET_CASE, payload(expected=expected))
            assert bad.value.code == "bad_request"


async def test_request_id_form(tmp_path, artifact):
    async with open_harness(tmp_path, artifact) as harness:
        for request_id in ["", "r" * 129, 5, None]:
            with pytest.raises(ServiceError) as bad:
                await harness.invoke(SET_CASE, payload(request_id=request_id))
            assert bad.value.code == "bad_request"
        with pytest.raises(ServiceError) as bad:
            await harness.invoke(REQUESTS, {"request_id": ""})
        assert bad.value.code == "bad_request"


async def test_history_limit_bounds(tmp_path, artifact):
    async with open_harness(tmp_path, artifact) as harness:
        await harness.invoke(SET_CASE, payload())
        await harness.invoke(
            SET_CASE, payload(request_id="r2", case="lower", expected="s2")
        )
        for limit in [0, 101, True, False, "5", None]:
            with pytest.raises(ServiceError) as bad:
                await harness.invoke(HISTORY, {"limit": limit})
            assert bad.value.code == "bad_request"
        first = await harness.invoke(HISTORY, {"limit": 1})
        assert [change["request_id"] for change in first["changes"]] == ["r2"]
        hundred = await harness.invoke(HISTORY, {"limit": 100})
        assert [change["request_id"] for change in hundred["changes"]] == [
            "r2",
            "r1",
        ]


async def test_history_change_shape(tmp_path, artifact):
    async with open_harness(tmp_path, artifact) as harness:
        await harness.invoke(SET_CASE, payload())
        await harness.invoke(
            SET_CASE, payload(request_id="r2", case="lower", expected="s2")
        )
        changes = (await harness.invoke(HISTORY, {"limit": 10}))["changes"]
        assert changes == [
            {
                "request_id": "r2",
                "before_case": "upper",
                "case": "lower",
                "before_revision": "s2",
                "resource_revision": "s3",
            },
            {
                "request_id": "r1",
                "before_case": "preserve",
                "case": "upper",
                "before_revision": "s1",
                "resource_revision": "s2",
            },
        ]


async def test_requests_read_done_and_not_recorded(tmp_path, artifact):
    async with open_harness(tmp_path, artifact) as harness:
        assert await harness.invoke(REQUESTS, {"request_id": "r1"}) == {
            "status": "not_recorded"
        }
        saved = await harness.invoke(SET_CASE, payload())
        assert await harness.invoke(REQUESTS, {"request_id": "r1"}) == {
            "status": "done",
            "receipt": saved,
        }


async def test_ui_history_rejects_any_fields(tmp_path, artifact):
    async with open_harness(tmp_path, artifact) as harness:
        for bad_input in [{"limit": 5}, {"unknown": 1}]:
            with pytest.raises(ServiceError) as bad:
                await harness.invoke(UI_HISTORY, bad_input)
            assert bad.value.code == "bad_request"


async def test_ui_history_returns_last_ten_changes(tmp_path, artifact):
    async with open_harness(tmp_path, artifact) as harness:
        for index in range(12):
            await harness.invoke(
                SET_CASE,
                payload(
                    request_id=f"r{index + 1}",
                    case="upper" if index % 2 == 0 else "lower",
                    expected=f"s{index + 1}",
                ),
            )
        changes = (await harness.invoke(UI_HISTORY, {}))["changes"]
        assert len(changes) == 10
        assert [change["request_id"] for change in changes] == [
            f"r{index}" for index in range(12, 2, -1)
        ]
        full = (await harness.invoke(HISTORY, {"limit": 100}))["changes"]
        assert changes == full[:10]


async def test_history_limit_is_required(tmp_path, artifact):
    async with open_harness(tmp_path, artifact) as harness:
        await harness.invoke(SET_CASE, payload())
        with pytest.raises(ServiceError) as missing:
            await harness.invoke(HISTORY, {})
        assert missing.value.code == "bad_request"
        assert await harness.invoke(UI_HISTORY, {}) == {
            "changes": [
                {
                    "request_id": "r1",
                    "before_case": "preserve",
                    "case": "upper",
                    "before_revision": "s1",
                    "resource_revision": "s2",
                }
            ]
        }
