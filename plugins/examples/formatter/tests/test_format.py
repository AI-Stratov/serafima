import pytest
from serafima_plugin_api import PackageIdentity, ServiceError
from serafima_plugin_sdk import PluginHarness

from serafima_example_formatter.plugin import create

pytestmark = pytest.mark.asyncio

FORMAT = "example.formatter.format.v0"
SET_CASE = "example.formatter.settings.set_case.v0"


async def test_preserve_strips_edges_only(tmp_path, artifact: PackageIdentity):
    async with PluginHarness(
        create, {}, "formatter", tmp_path / "state", artifact
    ) as harness:
        result = await harness.invoke(FORMAT, {"text": " Привет, Мир!\n"})
        assert result == {
            "text": "Привет, Мир!",
            "case": "preserve",
            "settings_revision": "s1",
        }


async def test_upper_and_lower_follow_saved_setting(tmp_path, artifact):
    async with PluginHarness(
        create, {}, "formatter", tmp_path / "state", artifact
    ) as harness:
        await harness.invoke(
            SET_CASE,
            {
                "request_id": "r1",
                "case": "upper",
                "expected_resource_revision": "s1",
            },
        )
        result = await harness.invoke(FORMAT, {"text": " Привет, Мир!\n"})
        assert result == {
            "text": "ПРИВЕТ, МИР!",
            "case": "upper",
            "settings_revision": "s2",
        }


async def test_lower_after_second_change(tmp_path, artifact):
    async with PluginHarness(
        create, {}, "formatter", tmp_path / "state", artifact
    ) as harness:
        await harness.invoke(
            SET_CASE,
            {
                "request_id": "r1",
                "case": "upper",
                "expected_resource_revision": "s1",
            },
        )
        await harness.invoke(
            SET_CASE,
            {
                "request_id": "r2",
                "case": "lower",
                "expected_resource_revision": "s2",
            },
        )
        result = await harness.invoke(FORMAT, {"text": " AbCd "})
        assert result == {
            "text": "abcd",
            "case": "lower",
            "settings_revision": "s3",
        }


async def test_empty_text_stays_empty(tmp_path, artifact):
    async with PluginHarness(
        create, {}, "formatter", tmp_path / "state", artifact
    ) as harness:
        assert (await harness.invoke(FORMAT, {"text": ""}))["text"] == ""
        assert (await harness.invoke(FORMAT, {"text": "   "}))["text"] == ""


async def test_unicode_is_not_normalized(tmp_path, artifact):
    async with PluginHarness(
        create, {}, "formatter", tmp_path / "state", artifact
    ) as harness:
        await harness.invoke(
            SET_CASE,
            {
                "request_id": "r1",
                "case": "upper",
                "expected_resource_revision": "s1",
            },
        )
        result = await harness.invoke(FORMAT, {"text": " cafe\u0301 "})
        assert result["text"] == "CAFE\u0301"
        assert "\u00c9" not in result["text"]


async def test_bad_format_input(tmp_path, artifact):
    async with PluginHarness(
        create, {}, "formatter", tmp_path / "state", artifact
    ) as harness:
        with pytest.raises(ServiceError) as unknown_field:
            await harness.invoke(FORMAT, {"text": "x", "lang": "ru"})
        assert unknown_field.value.code == "bad_request"
        with pytest.raises(ServiceError) as wrong_type:
            await harness.invoke(FORMAT, {"text": 5})
        assert wrong_type.value.code == "bad_request"
