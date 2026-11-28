import asyncio
import json
import subprocess
import sys
import sysconfig
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

from infrastructure.container.runtime import Runtime
from infrastructure.runtime.loader import parse_artifact_manifest
from infrastructure.runtime.profile import Profile, parse_profile

_ECHO_PLUGIN = """
import asyncio

from serafima_plugin_api import ServiceError

CONTEXTS = []


class FixtureContribution:
    def __init__(self, service_contract):
        self.local_id = "main"
        self.kind = "service"
        self.contract_version = "0.1"
        self.payload = {{"service": service_contract}}
        self.resources = ()
        self.service_contracts = (service_contract,)

    def validate(self):
        pass


class EchoPlugin:
    def __init__(self, config, env):
        self.api_version = "0.1"
        self.plugin_id = config.get("plugin_id", "{plugin_id}")
        self.behavior = config.get("behavior", "echo")
        self.contract = config.get("contract", "{contract}")
        self.env = env
        self.provides = {{self.contract: self._handle}}
        self.requires = {{"dep": "{contract}"}} if config.get("requires_dep") else {{}}
        self.contributions = (
            (FixtureContribution(self.contract),) if config.get("with_service") else ()
        )

    async def _handle(self, payload, context):
        if self.behavior == "fail_service":
            raise ServiceError(
                "fixture_failed",
                "управляемая ошибка fixture",
                {{"marker": payload.get("marker")}},
            )
        if self.behavior == "fail_unexpected":
            raise RuntimeError("неожиданная ошибка fixture")
        if self.behavior == "sleep":
            await asyncio.Event().wait()
        if self.behavior == "chain":
            child = await self.env.call("dep", {{"from": "chain"}}, context)
            return {{"child": child}}
        if self.behavior == "chain_no_context":
            child = await self.env.call("dep", {{"from": "chain"}}, None)
            return {{"child": child}}
        if self.behavior == "save_context":
            CONTEXTS.append(context)
            return {{"saved": True}}
        if self.behavior == "emit":
            await self.env.emit("fixture_event", {{"marker": payload.get("marker")}}, context)
            await self.env.emit("custom", {{"k": 1}}, context)
            return {{"emitted": True}}
        if self.behavior == "emit_bad":
            await self.env.emit("fixture_event", {{"x": object()}}, None)
            return {{"emitted": True}}
        if self.behavior == "mutate_input":
            payload["injected"] = True
            return {{"echo": payload}}
        return {{"echo": payload, "instance": self.env.instance_id}}

    async def open(self):
        pass

    async def close(self):
        pass


def create(config, env):
    return EchoPlugin(config, env)
"""

_BROKEN_PLUGIN = """
from serafima_plugin_api import ConfigError

CREATED = []


async def _handler(payload, context):
    return {}


class _Contribution:
    def __init__(self, service_contract, payload=None):
        self.local_id = "main"
        self.kind = "service"
        self.contract_version = "0.1"
        self.payload = {} if payload is None else payload
        self.resources = ()
        self.service_contracts = (service_contract,)

    def validate(self):
        pass


class WrongApi:
    api_version = "0.2"
    plugin_id = "fixture.wrongapi"
    provides = {}
    requires = {}
    contributions = ()

    async def open(self):
        pass

    async def close(self):
        pass


class SyncHandlerPlugin:
    api_version = "0.1"
    plugin_id = "fixture.sync"
    provides = {"fixture.sync.v0": lambda payload, context: {}}
    requires = {}
    contributions = ()

    async def open(self):
        pass

    async def close(self):
        pass


class OtherContractPlugin:
    api_version = "0.1"
    plugin_id = "fixture.othercontract"
    provides = {"fixture.other.v0": _handler}
    requires = {}
    contributions = ()

    async def open(self):
        pass

    async def close(self):
        pass


class BadContribution:
    local_id = "bad"
    kind = "query"
    contract_version = "0.1"
    payload = {}
    resources = ()
    service_contracts = ()

    def validate(self):
        raise ConfigError("сломанный вклад")


class BadContributionPlugin:
    api_version = "0.1"
    plugin_id = "fixture.badc"
    provides = {"fixture.badc.v0": _handler}
    requires = {}
    contributions = (BadContribution(),)

    async def open(self):
        pass

    async def close(self):
        pass


class NoValidateContribution:
    local_id = "novalidate"
    kind = "query"
    contract_version = "0.1"
    payload = {}
    resources = ()
    service_contracts = ()


class NoValidatePlugin:
    api_version = "0.1"
    plugin_id = "fixture.novalidate"
    provides = {"fixture.novalidate.v0": _handler}
    requires = {}
    contributions = (NoValidateContribution(),)

    async def open(self):
        pass

    async def close(self):
        pass


class UnknownServicePlugin:
    api_version = "0.1"
    plugin_id = "fixture.unknownsc"
    provides = {"fixture.unknownsc.v0": _handler}
    requires = {}
    contributions = (_Contribution("fixture.missing.v0"),)

    async def open(self):
        pass

    async def close(self):
        pass


class NonJsonPayloadPlugin:
    api_version = "0.1"
    plugin_id = "fixture.nonjson"
    provides = {"fixture.nonjson.v0": _handler}
    requires = {}
    contributions = (_Contribution("fixture.nonjson.v0", payload={"x": object()}),)

    async def open(self):
        pass

    async def close(self):
        pass


class MutatingPlugin:
    api_version = "0.1"
    plugin_id = "fixture.mutating"
    provides = {"fixture.mutating.v0": _handler}
    requires = {}
    contributions = ()

    async def open(self):
        pass

    async def close(self):
        pass


def create_wrong_api(config, env):
    return WrongApi()


def create_sync(config, env):
    return SyncHandlerPlugin()


def create_other_contract(config, env):
    return OtherContractPlugin()


def create_bad_contribution(config, env):
    return BadContributionPlugin()


def create_no_validate(config, env):
    return NoValidatePlugin()


def create_unknown_service(config, env):
    return UnknownServicePlugin()


def create_non_json_payload(config, env):
    return NonJsonPayloadPlugin()


def create_mutating(config, env):
    plugin = MutatingPlugin()
    CREATED.append(plugin)
    return plugin
"""

_PYPROJECT = """[project]
name = "{distribution}"
version = "0.1.0"
description = "fixture plugin"
requires-python = ">=3.13,<3.14"
dependencies = []

[build-system]
requires = ["poetry-core==2.2.1"]
build-backend = "poetry.core.masonry.api"
"""

_LIFECYCLE_PLUGIN = """
import asyncio

from serafima_plugin_api import ServiceError

STATE = {{}}
RELEASE = {{}}
CLOSE_RELEASE = {{}}
SUPPRESS_RELEASE = {{}}
CLOSE_ORDER = []


class FixtureContribution:
    def __init__(self, service_contract):
        self.local_id = "main"
        self.kind = "service"
        self.contract_version = "0.1"
        self.payload = {{"service": service_contract}}
        self.resources = ()
        self.service_contracts = (service_contract,)

    def validate(self):
        pass


class LifecyclePlugin:
    def __init__(self, config, env):
        self.api_version = "0.1"
        self.plugin_id = config.get("plugin_id", "{plugin_id}")
        self.behavior = config.get("behavior", "echo")
        self.close_delay = float(config.get("close_delay", 0))
        self.open_error = config.get("open_error", "open не удался")
        self.contract = config.get("contract", "{contract}")
        self.env = env
        self.provides = {{self.contract: self._handle}}
        self.requires = {{"dep": self.contract}} if config.get("requires_dep") else {{}}
        self.contributions = (FixtureContribution(self.contract),)
        self.state = STATE.setdefault(
            env.instance_id, {{"open": 0, "close": 0, "calls": 0}}
        )

    async def _handle(self, payload, context):
        self.state["calls"] += 1
        if self.behavior == "wait_release":
            await RELEASE.setdefault(self.env.instance_id, asyncio.Event()).wait()
            return {{"released": True, "echo": payload}}
        if self.behavior == "suppress_cancel":
            try:
                await RELEASE.setdefault(self.env.instance_id, asyncio.Event()).wait()
            except asyncio.CancelledError:
                try:
                    await SUPPRESS_RELEASE.setdefault(
                        self.env.instance_id, asyncio.Event()
                    ).wait()
                except asyncio.CancelledError:
                    pass
                raise
            return {{"released": True}}
        if self.behavior == "fail_call":
            raise ServiceError("boom", "вызов не удался", {{}})
        if self.behavior == "spawn_crash":
            async def _boom():
                raise RuntimeError("фоновая задача упала")

            self.env.spawn(_boom())
            return {{"spawned": True}}
        if self.behavior == "drain_probe":
            await RELEASE.setdefault(self.env.instance_id, asyncio.Event()).wait()
            try:
                await self.env.call("dep", {{"probe": True}}, None)
                observed = "admitted"
            except ServiceError as exc:
                observed = exc.code
            return {{"observed": observed}}
        if self.behavior == "child":
            child = await self.env.call("dep", {{"from": "child"}}, context)
            return {{"child": child}}
        return {{"echo": payload, "instance": self.env.instance_id}}

    async def open(self):
        self.state["open"] += 1
        if self.behavior == "open_fail":
            raise RuntimeError(self.open_error)
        if self.behavior == "open_wait":
            await RELEASE.setdefault(self.env.instance_id, asyncio.Event()).wait()
        if self.behavior == "open_cancel_suppressed":
            try:
                await RELEASE.setdefault(self.env.instance_id, asyncio.Event()).wait()
            except asyncio.CancelledError:
                await SUPPRESS_RELEASE.setdefault(
                    self.env.instance_id, asyncio.Event()
                ).wait()
        if self.behavior in ("open_cleanup_wait", "open_emit_cleanup"):
            try:
                if self.behavior == "open_emit_cleanup":
                    await self.env.emit("opening", {{}})
                else:
                    await RELEASE.setdefault(self.env.instance_id, asyncio.Event()).wait()
            finally:
                self.state["open_cleanup"] = True
                await SUPPRESS_RELEASE.setdefault(
                    self.env.instance_id, asyncio.Event()
                ).wait()

    async def close(self):
        self.state["close"] += 1
        CLOSE_ORDER.append(self.env.instance_id)
        if self.behavior == "close_fail":
            raise RuntimeError("close не удался")
        if self.behavior == "close_hang":
            await CLOSE_RELEASE.setdefault(self.env.instance_id, asyncio.Event()).wait()
        if self.behavior == "close_uncooperative":
            (self.env.state_dir / "close_started").write_text("started", encoding="utf-8")
            release = CLOSE_RELEASE.setdefault(self.env.instance_id, asyncio.Event())
            while not release.is_set():
                try:
                    await release.wait()
                except asyncio.CancelledError:
                    pass
        if self.close_delay:
            await asyncio.sleep(self.close_delay)
            (self.env.state_dir / "close_finished").write_text("done", encoding="utf-8")

    async def run(self):
        if self.behavior == "run_exit":
            return
        if self.behavior == "run_crash":
            raise RuntimeError("run завершился ошибкой")
        await asyncio.Event().wait()


def create(config, env):
    return LifecyclePlugin(config, env)
"""


class FakeClock:

    def __init__(self) -> None:
        self._now = 0.0
        self._waiters: list[tuple[float, asyncio.Future]] = []

    @property
    def now(self) -> float:
        return self._now

    def monotonic(self) -> float:
        return self._now

    async def wait_until(self, deadline: float) -> None:
        if deadline <= self._now:
            return
        future = asyncio.get_running_loop().create_future()
        entry = (deadline, future)
        self._waiters.append(entry)
        try:
            await future
        finally:
            try:
                self._waiters.remove(entry)
            except ValueError:
                pass

    def advance(self, seconds: float) -> None:
        self._now += seconds
        for entry in [item for item in self._waiters if item[0] <= self._now]:
            self._waiters.remove(entry)
            entry[1].set_result(None)


def lifecycle_module():

    import k4fix_lifecycle.plugin as module

    module.STATE.clear()
    module.RELEASE.clear()
    module.CLOSE_RELEASE.clear()
    module.SUPPRESS_RELEASE.clear()
    module.CLOSE_ORDER.clear()
    return module


def lc_table(plugin_id: str, behavior: str = "echo", **extra: object) -> str:
    entries = [f"behavior = '{behavior}'"]
    bindings = "{}"
    for key, value in extra.items():
        if key == "bindings":
            bindings = str(value)
        else:
            entries.append(f"{key} = true" if value is True else f"{key} = '{value}'")
    return plugin_table(
        plugin_id,
        "k4fix-lifecycle",
        "k4fix_lifecycle.plugin:create",
        config="{" + ", ".join(entries) + "}",
        bindings=bindings,
    )


def _make_package(root: Path, distribution: str, package: str, files: dict) -> Path:
    source = root / "src" / package
    source.mkdir(parents=True)
    (source / "__init__.py").write_text("", encoding="utf-8")
    for name, content in files.items():
        (source / name).write_text(content, encoding="utf-8")
    (root / "pyproject.toml").write_text(
        _PYPROJECT.format(distribution=distribution), encoding="utf-8"
    )
    return root


def _pip(*args: str) -> None:
    result = subprocess.run(
        [sys.executable, "-m", "pip", *args], capture_output=True, text=True
    )
    if result.returncode != 0:
        raise RuntimeError(f"pip {' '.join(args)} не удался: {result.stderr}")


def _apply_new_pth() -> None:

    purelib = Path(sysconfig.get_paths()["purelib"])
    for pth in sorted(purelib.glob("k3fix*.pth")):
        for line in pth.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("import"):
                continue
            if Path(line).is_dir() and line not in sys.path:
                sys.path.insert(0, line)


def build_fixtures(tmp_path_factory) -> Iterator[SimpleNamespace]:
    root = tmp_path_factory.mktemp("k3fixtures")
    installed = _make_package(
        root / "installed",
        "k3fix-installed",
        "k3fix_installed",
        {
            "plugin.py": _ECHO_PLUGIN.format(
                plugin_id="fixture.echo", contract="fixture.echo.v0"
            ),
            "broken.py": _BROKEN_PLUGIN,
        },
    )
    editable = _make_package(
        root / "editable",
        "k3fix-editable",
        "k3fix_editable",
        {
            "plugin.py": _ECHO_PLUGIN.format(
                plugin_id="fixture.editable", contract="fixture.editable.v0"
            )
        },
    )
    other = _make_package(
        root / "other",
        "k3fix-other",
        "k3fix_other",
        {
            "plugin.py": _ECHO_PLUGIN.format(
                plugin_id="fixture.echo", contract="fixture.echo.v0"
            )
        },
    )
    lifecycle = _make_package(
        root / "lifecycle",
        "k4fix-lifecycle",
        "k4fix_lifecycle",
        {
            "plugin.py": _LIFECYCLE_PLUGIN.format(
                plugin_id="fixture.lifecycle", contract="fixture.lifecycle.v0"
            )
        },
    )
    wheels = root / "wheels"
    for source in (installed, other, lifecycle):
        _pip(
            "wheel", "--no-deps", "--no-build-isolation", "-w", str(wheels), str(source)
        )
    for wheel in sorted(wheels.glob("*.whl")):
        _pip("install", "--no-deps", str(wheel))
    _pip(
        "install",
        "--no-deps",
        "--no-build-isolation",
        "--editable",
        str(editable),
    )
    _apply_new_pth()
    try:
        yield SimpleNamespace(
            installed="k3fix-installed",
            editable="k3fix-editable",
            other="k3fix-other",
            lifecycle="k4fix-lifecycle",
        )
    finally:
        _pip(
            "uninstall",
            "-y",
            "k3fix-installed",
            "k3fix-other",
            "k3fix-editable",
            "k4fix-lifecycle",
        )


def plugin_table(
    plugin_id: str,
    distribution: str,
    factory: str,
    config: str = "{}",
    bindings: str = "{}",
) -> str:
    return (
        "[[plugins]]\n"
        f"id = {json.dumps(plugin_id)}\n"
        f"distribution = {json.dumps(distribution)}\n"
        f"factory = {json.dumps(factory)}\n"
        f"config = {config}\n"
        f"bindings = {bindings}\n\n"
    )


def profile_toml(*plugins: str, host: str = "", entry: str = "") -> str:
    parts = ["profile_version = 1\n"]
    if entry:
        parts.append(entry + "\n")
    if host:
        parts.append(host + "\n")
    parts.extend(plugins)
    return "\n".join(parts)


def write_profile(directory: Path, text: str) -> Profile:
    file = directory / "profile.toml"
    file.write_text(text, encoding="utf-8")
    return parse_profile(file)


class NoRunTasksRuntime(Runtime):

    def _start_run_tasks(self, loaded) -> None:
        return


def open_test_runtime(
    directory: Path,
    profile: Profile,
    manifest: dict | None = None,
    clock=None,
) -> Runtime:

    async def _open():
        runtime = NoRunTasksRuntime(
            profile=profile,
            data_dir=directory / "data",
            artifact_manifest=parse_artifact_manifest(manifest),
            clock=clock,
        )
        await runtime.open()
        return runtime

    return asyncio.run(_open())


def read_trace(data_dir: Path):
    from infrastructure.runtime.trace import TraceStore

    return TraceStore.open_inspect(data_dir / "host.sqlite3")


def call_trace(store):
    calls = store.read_calls()
    store.close()
    return calls
