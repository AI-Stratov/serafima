import asyncio

import pytest

from _stubs import StubCaller
from conftest import PLUGIN_ID, ROOT_PACKAGE, command_envelope, query_envelope
from serafima_plugin_api import ConfigError, PackageIdentity, ServiceError
from serafima_plugin_sdk import PluginHarness, assert_error, assert_result

pytestmark = pytest.mark.asyncio

_STRIP_ARTIFACT = PackageIdentity(
    distribution="serafima-example-formatter",
    version="0.1.0",
    root_package=ROOT_PACKAGE,
    source_kind="editable",
    code_sha256="ab" * 32,
    wheel_sha256=None,
)


async def test_open_close_and_snapshot(formatter_factory, tmp_path):
    async with PluginHarness(
        formatter_factory, {}, "formatter", tmp_path / "state", formatter_factory.owner
    ) as harness:
        assert formatter_factory.state["opened"] is True
        assert formatter_factory.state["closed"] is False
        snapshot = harness.snapshot()
        assert snapshot.host_epoch and snapshot.revision
    assert formatter_factory.state["closed"] is True


async def test_harness_rejects_after_close_and_second_exit_noop(tmp_path):
    closes: list[int] = []

    def counting_factory(config, env):
        class CountingPlugin:
            api_version = "0.1"
            plugin_id = "example.counting.v0"
            requires: dict[str, str] = {}
            contributions = ()
            provides: dict[str, object] = {}

            async def open(self) -> None:
                pass

            async def close(self) -> None:
                closes.append(1)

        return CountingPlugin()

    harness = PluginHarness(
        counting_factory, {}, "counting", tmp_path / "state", _STRIP_ARTIFACT
    )
    async with harness:
        pass
    assert closes == [1]
    with pytest.raises(ConfigError, match="не открыт"):
        await harness.invoke("example.counting.v0", {})
    with pytest.raises(ConfigError, match="не открыт"):
        harness.snapshot()
    with pytest.raises(ConfigError, match="не открыт"):
        await harness.docs_catalog()
    await harness.__aexit__(None, None, None)
    assert closes == [1]


async def test_invoke_calls_own_contract(formatter_factory, tmp_path):
    async with PluginHarness(
        formatter_factory, {}, "formatter", tmp_path / "state", formatter_factory.owner
    ) as harness:
        result = await harness.invoke(
            "example.formatter.format.v0", {"text": " Привет, Мир!\n"}
        )
        assert result == {
            "text": "Привет, Мир!",
            "case": "preserve",
            "settings_revision": "s1",
        }


async def test_invoke_unknown_contract_unsupported(formatter_factory, tmp_path):
    async with PluginHarness(
        formatter_factory, {}, "formatter", tmp_path / "state", formatter_factory.owner
    ) as harness:
        with pytest.raises(ServiceError) as exc:
            await harness.invoke("example.ghost.v0", {})
        assert exc.value.code == "unsupported"


async def test_query_command_docs_with_local_doc_id(formatter_factory, tmp_path):
    async with PluginHarness(
        formatter_factory, {}, "formatter", tmp_path / "state", formatter_factory.owner
    ) as harness:
        result = assert_result(await harness.query(query_envelope(harness)), "r1")
        assert result == {"case": "preserve", "resource_revision": "s1"}
        stale = command_envelope(harness, expected_resource_revision="s9")
        error = assert_error(await harness.command(stale), "r1", "stale_revision")
        assert error["details"] == {"current_resource_revision": "s1"}
        receipt = assert_result(
            await harness.command(command_envelope(harness, request_id="r2")), "r2"
        )
        assert receipt == {
            "request_id": "r2",
            "case": "upper",
            "resource_revision": "s2",
        }
        read = await harness.docs_read("usage", "case")
        assert read["doc_id"] == f"{PLUGIN_ID}:usage"
        catalog = await harness.docs_catalog()
        assert catalog["documents"][0]["doc_id"] == f"{PLUGIN_ID}:usage"


async def test_envelope_epoch_and_revision_checked(formatter_factory, tmp_path):
    async with PluginHarness(
        formatter_factory, {}, "formatter", tmp_path / "state", formatter_factory.owner
    ) as harness:
        assert_error(
            await harness.query(query_envelope(harness, host_epoch="old")),
            "r1",
            "stale_host_epoch",
        )
        assert_error(
            await harness.query(query_envelope(harness, catalog_revision="old")),
            "r1",
            "stale_catalog_revision",
        )


async def test_stub_used_for_requires(dependent_factory, tmp_path):
    stub = StubCaller({"example.model.complete.v0": {"text": " Привет "}})
    async with PluginHarness(
        dependent_factory,
        {},
        "stripper",
        tmp_path / "state",
        _STRIP_ARTIFACT,
        stubs={"model": stub},
    ) as harness:
        result = await harness.invoke("example.strip.v0", {"text": " Привет "})
        assert result == {"text": "Привет"}
        call = stub.calls[0]
        assert call.ref.contract == "example.model.complete.v0"
        assert call.ref.instance_id == "stub"
        assert call.payload == {"text": " Привет "}


async def test_missing_stub_rejected(dependent_factory, tmp_path):
    with pytest.raises(ConfigError, match="stub"):
        async with PluginHarness(
            dependent_factory, {}, "s", tmp_path / "state", _STRIP_ARTIFACT
        ):
            pass


async def test_extra_stub_rejected(formatter_factory, tmp_path):
    with pytest.raises(ConfigError, match="requires"):
        async with PluginHarness(
            formatter_factory,
            {},
            "formatter",
            tmp_path / "state",
            formatter_factory.owner,
            stubs={"model": StubCaller()},
        ):
            pass


def _run_factory(config, env):
    class RunPlugin:
        api_version = "0.1"
        plugin_id = "example.ghost.run"
        requires = {}
        contributions = ()
        provides = {}

        async def open(self) -> None:
            pass

        async def close(self) -> None:
            pass

        async def run(self) -> None:
            pass

    return RunPlugin()


async def test_run_rejected(tmp_path):
    with pytest.raises(ConfigError, match="run"):
        async with PluginHarness(
            _run_factory, {}, "s", tmp_path / "state", _STRIP_ARTIFACT
        ):
            pass


def _spawn_factory(config, env):
    class SpawnPlugin:
        api_version = "0.1"
        plugin_id = "example.ghost.spawn"
        requires = {}
        contributions = ()

        def __init__(self) -> None:
            self.provides = {"example.spawn.v0": self._spawn}

        async def open(self) -> None:
            pass

        async def close(self) -> None:
            pass

        async def _spawn(self, payload, context):
            env.spawn(asyncio.sleep(0))

    return SpawnPlugin()


async def test_spawn_rejected(tmp_path):
    with pytest.raises(ConfigError, match="spawn"):
        async with PluginHarness(
            _spawn_factory, {}, "s", tmp_path / "state", _STRIP_ARTIFACT
        ) as harness:
            await harness.invoke("example.spawn.v0", {})


async def test_optional_requires_and_has_binding(tmp_path):
    from serafima_plugin_api import ServiceError

    seen_in_init = {}

    def _opt_factory(config, env):
        seen_in_init["bound"] = env.has_binding("extra")

        class OptPlugin:
            api_version = "0.1"
            plugin_id = "example.opt"
            requires = {}
            optional_requires = {"extra": "example.extra.v0"}
            contributions = ()

            def __init__(self) -> None:
                self.provides = {"example.opt.v0": self._handle}

            async def open(self) -> None:
                pass

            async def close(self) -> None:
                pass

            async def _handle(self, payload, context):
                if payload.get("force"):
                    return await env.call("extra", {}, context)
                return {"bound": env.has_binding("extra")}

        return OptPlugin()

    async with PluginHarness(
        _opt_factory, {}, "opt", tmp_path / "state-unbound", _STRIP_ARTIFACT
    ) as harness:
        assert seen_in_init["bound"] is False
        assert await harness.invoke("example.opt.v0", {}) == {"bound": False}
        with pytest.raises(ServiceError) as exc:
            await harness.invoke("example.opt.v0", {"force": True})
        assert exc.value.code == "unavailable"

    async def _stub(ref, payload, context):
        return {"ok": True}

    async with PluginHarness(
        _opt_factory,
        {},
        "opt",
        tmp_path / "state-bound",
        _STRIP_ARTIFACT,
        stubs={"extra": _stub},
    ) as harness:
        assert seen_in_init["bound"] is True
        assert await harness.invoke("example.opt.v0", {"force": True}) == {"ok": True}
