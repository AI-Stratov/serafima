from __future__ import annotations

from pathlib import Path

from application.runtime.clock import Clock, SystemClock
from application.runtime.invoke import HOST_VERSION, RuntimeEngine
from application.runtime.ports import RuntimeComponents
from application.runtime.registry import RuntimeRegistry
from application.runtime.supervisor import Supervisor
from domain.runtime.artifacts import ArtifactManifest
from domain.runtime.profile import Profile
from infrastructure.runtime.loader import load_instances
from infrastructure.runtime.lock import RuntimeLock
from infrastructure.runtime.trace import TraceStore

__all__ = ["HOST_VERSION", "Runtime", "open_runtime"]


class Runtime(RuntimeEngine):
    def __init__(
        self,
        *,
        profile: Profile,
        data_dir: Path,
        trace_db_path: Path | None = None,
        artifact_manifest: ArtifactManifest | None = None,
        clock: Clock | None = None,
    ) -> None:
        data_dir = Path(data_dir)
        resolved_trace_db = (
            Path(trace_db_path)
            if trace_db_path is not None
            else data_dir / "host.sqlite3"
        )
        runtime_clock = clock if clock is not None else SystemClock()
        components = RuntimeComponents(
            lock=RuntimeLock(data_dir),
            registry=RuntimeRegistry(),
            supervisor=Supervisor(
                clock=runtime_clock,
                grace_seconds=profile.host.grace_seconds,
                cancel_seconds=profile.host.cancel_seconds,
                close_seconds=profile.host.close_seconds,
            ),
            open_trace=lambda: TraceStore.open_writer(resolved_trace_db),
            load_instances=lambda env_factory: load_instances(
                profile, env_factory, artifact_manifest
            ),
        )
        super().__init__(profile=profile, data_dir=data_dir, components=components)


async def open_runtime(
    *,
    profile: Profile,
    data_dir: Path,
    trace_db_path: Path | None = None,
    artifact_manifest: ArtifactManifest | None = None,
    clock: Clock | None = None,
) -> Runtime:
    runtime = Runtime(
        profile=profile,
        data_dir=data_dir,
        trace_db_path=trace_db_path,
        artifact_manifest=artifact_manifest,
        clock=clock,
    )
    await runtime.open()
    return runtime
