from __future__ import annotations

import argparse
import asyncio
import json
import os
import signal
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from serafima_plugin_api import ConfigError, JsonObject

from infrastructure.container.runtime import HOST_VERSION, Runtime
from infrastructure.runtime.loader import ArtifactManifest, parse_artifact_manifest
from infrastructure.runtime.profile import load_profile_file
from infrastructure.runtime.owner import CleanupPending, run_owned
from infrastructure.runtime.trace import TraceStore

if TYPE_CHECKING:
    from fastapi import FastAPI


def _load_manifest(path: str | None) -> ArtifactManifest | None:
    if not path:
        return None
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    return parse_artifact_manifest(raw)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="serafima-host", description="Хост компонентов Серафимы"
    )
    parser.add_argument(
        "--version", action="version", version=f"serafima-host {HOST_VERSION}"
    )
    commands = parser.add_subparsers(dest="command", required=True)

    run = commands.add_parser(
        "run", help="Однократный вызов entry-компонента из профиля"
    )
    run.add_argument("--profile", required=True, help="Путь к профилю .toml или .json")
    run.add_argument("--data-dir", required=True, help="Каталог данных host")
    run.add_argument("--artifact-manifest", help="Путь к JSON artifact manifest")
    run.add_argument("--input-file", required=True, help="Файл с JSON входа вызова")

    serve = commands.add_parser("serve", help="Держать компоненты активными")
    serve.add_argument(
        "--profile", required=True, help="Путь к профилю .toml или .json"
    )
    serve.add_argument("--data-dir", required=True, help="Каталог данных host")
    serve.add_argument("--artifact-manifest", help="Путь к JSON artifact manifest")
    serve.add_argument(
        "--http", action="store_true", help="Поднять HTTP API в foreground"
    )
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=5000)

    call = commands.add_parser("call", help="Один корневой вызов нового runtime")
    call.add_argument("--profile", required=True, help="Путь к профилю .toml или .json")
    call.add_argument("--data-dir", required=True, help="Каталог данных host")
    call.add_argument("--artifact-manifest", help="Путь к JSON artifact manifest")
    call.add_argument("--plugin", required=True, help="Идентификатор экземпляра")
    call.add_argument("--contract", required=True, help="Контракт вызова")
    call.add_argument("--input-file", required=True, help="Файл с JSON входа вызова")

    inspect = commands.add_parser("inspect", help="Показать trace из data-dir")
    inspect.add_argument("--data-dir", required=True, help="Каталог данных host")
    inspect.add_argument(
        "--run-id", help="Показать результат корневого вызова этого run"
    )

    validate = commands.add_parser(
        "validate-profile", help="Проверить профиль без запуска"
    )
    validate.add_argument("--profile", required=True, help="Путь к профилю")
    return parser


def cmd_run(args: argparse.Namespace) -> int:
    try:
        profile = load_profile_file(Path(args.profile))
        payload = json.loads(Path(args.input_file).read_text(encoding="utf-8"))
        manifest = _load_manifest(args.artifact_manifest)
    except (ConfigError, OSError, ValueError) as exc:
        print(_call_stdout(None, None, error={"code": "config", "message": str(exc)}))
        print(f"ошибка конфигурации: {exc}", file=sys.stderr)
        return 2
    if profile.entry_plugin is None or profile.entry_contract is None:
        message = "профиль без entry_plugin и entry_contract: run требует entry"
        print(_call_stdout(None, None, error={"code": "config", "message": message}))
        print(f"ошибка конфигурации: {message}", file=sys.stderr)
        return 2
    runtime = Runtime(
        profile=profile, data_dir=Path(args.data_dir), artifact_manifest=manifest
    )
    code, record = _owned_call(
        runtime,
        profile.entry_plugin,
        profile.entry_contract,
        payload,
        cleanup_seconds=profile.host.grace_seconds,
        require_provides=True,
    )
    if record is not None:
        print(record)
    return code


async def _serve(app: FastAPI, host: str, port: int) -> int:
    import uvicorn

    app.state.runtime_started = asyncio.get_running_loop().create_future()
    server = uvicorn.Server(
        uvicorn.Config(app, host=host, port=port, workers=1, reload=False)
    )

    def _on_signal(sig, frame):
        server.should_exit = True

    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, _on_signal)
    serve_task = asyncio.create_task(server.serve())
    failure_task = asyncio.create_task(_watch_runtime_failure(app))
    await asyncio.wait({serve_task, failure_task}, return_when=asyncio.FIRST_COMPLETED)
    if failure_task.done() and failure_task.result():
        server.should_exit = True
    if not serve_task.done():
        failure_task.cancel()
        await asyncio.gather(failure_task, return_exceptions=True)
    await serve_task
    if getattr(app.state, "runtime_failure", None):
        return 1
    if not server.started:
        return 1
    return 0


async def _watch_runtime_failure(app: FastAPI) -> str | None:
    runtime = await app.state.runtime_started
    if runtime is None:
        return None
    cause = await runtime.wait_failure()
    app.state.runtime_failure = cause
    return cause


def _install_signal_handlers(
    loop: asyncio.AbstractEventLoop, stop: asyncio.Event, state: dict[str, int]
) -> list[signal.Signals]:
    def _on_signal(name: str) -> None:
        state["code"] = 130 if name == "SIGINT" else 143
        stop.set()

    installed: list[signal.Signals] = []
    candidates: list[signal.Signals] = [signal.SIGINT]
    if hasattr(signal, "SIGTERM"):
        candidates.append(signal.SIGTERM)
    for sig in candidates:
        try:
            loop.add_signal_handler(sig, _on_signal, sig.name)
            installed.append(sig)
        except NotImplementedError:
            if sig == signal.SIGINT:

                def _fallback(
                    _signum: int, _frame: object, _name: str = sig.name
                ) -> None:
                    loop.call_soon_threadsafe(_on_signal, _name)

                signal.signal(sig, _fallback)
    return installed


def _restore_signal_handlers(
    loop: asyncio.AbstractEventLoop, installed: list[signal.Signals]
) -> None:
    for sig in installed:
        loop.remove_signal_handler(sig)


async def _serve_headless(runtime: Runtime) -> int:
    stop = asyncio.Event()
    state = {"code": 0}
    installed = _install_signal_handlers(asyncio.get_running_loop(), stop, state)
    stop_task = None
    fail_task = None
    try:
        await runtime.start()
        stop_task = asyncio.create_task(stop.wait())
        fail_task = asyncio.create_task(runtime.wait_failure())
        await asyncio.wait({stop_task, fail_task}, return_when=asyncio.FIRST_COMPLETED)
        cause = runtime.fatal_cause
        await runtime.stop()
        if cause is not None:
            return 1
        return state["code"]
    finally:
        _restore_signal_handlers(asyncio.get_running_loop(), installed)
        for task in (stop_task, fail_task):
            if task is not None and not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)


def cmd_serve(args: argparse.Namespace) -> int:
    try:
        profile = load_profile_file(Path(args.profile))
        manifest = _load_manifest(args.artifact_manifest)
    except (ConfigError, OSError, ValueError) as exc:
        print(f"ошибка конфигурации: {exc}", file=sys.stderr)
        return 2
    if args.http:
        from infrastructure.config import AppSettings
        from infrastructure.web.app import create_app

        settings = AppSettings(
            HOST_PROFILE=str(Path(args.profile).resolve()),
            HOST_DATA_DIR=str(Path(args.data_dir).resolve()),
            HOST_ARTIFACT_MANIFEST=args.artifact_manifest or "",
            _env_file=None,
        )
        app = create_app(settings)
        return run_owned(
            _serve(app, args.host, args.port),
            lambda: (
                getattr(app.state, "startup_cleanup", None)
                or getattr(app.state, "shutdown_cleanup", None)
            ),
            profile.host.grace_seconds,
        )
    runtime = Runtime(
        profile=profile, data_dir=Path(args.data_dir), artifact_manifest=manifest
    )
    return run_owned(
        _serve_headless(runtime), lambda: runtime, profile.host.grace_seconds
    )


def _call_stdout(
    run_id: str | None, call_id: str | None, *, result=None, error=None
) -> str:
    record: dict[str, object] = {"run_id": run_id, "call_id": call_id}
    if result is not None:
        record["result"] = result
    else:
        record["error"] = error
    return json.dumps(record, ensure_ascii=False, indent=2)


async def _shutdown_cause(runtime: Runtime) -> str | None:
    cause: str | None
    try:
        await runtime.stop()
    except Exception as exc:
        cause = f"{type(exc).__name__}: {exc}"
    else:
        cause = runtime.fatal_cause
    if cause is not None:
        print(f"ошибка остановки runtime: {cause}", file=sys.stderr)
    return cause


async def _call_once(
    runtime: Runtime,
    plugin_id: str,
    contract: str,
    payload: JsonObject,
    *,
    require_provides: bool = False,
    close: bool = False,
) -> tuple[int, str | None]:
    stop = asyncio.Event()
    state = {"code": 0}
    installed = _install_signal_handlers(asyncio.get_running_loop(), stop, state)
    stop_task = None
    try:
        await runtime.start()
        problem = (
            _entry_problem(runtime, plugin_id, contract) if require_provides else None
        )
        if problem is not None:
            await runtime.stop()
            return (
                2,
                _call_stdout(None, None, error={"code": "config", "message": problem}),
            )
        call_task = asyncio.create_task(
            runtime.invoke_root(plugin_id, contract, payload)
        )
        stop_task = asyncio.create_task(stop.wait())
        await asyncio.wait({call_task, stop_task}, return_when=asyncio.FIRST_COMPLETED)
        if not call_task.done():
            call_task.cancel()
            await asyncio.gather(call_task, return_exceptions=True)
            await _shutdown_cause(runtime)
            return (
                state["code"],
                _call_stdout(
                    None,
                    None,
                    error={
                        "code": "interrupted",
                        "message": "вызов остановлен по сигналу",
                    },
                ),
            )
        run_id, call_id, result, error = await call_task
        cause = await _shutdown_cause(runtime) if close else None
        record = (
            _call_stdout(run_id, call_id, error=error)
            if error is not None
            else _call_stdout(run_id, call_id, result=result)
        )
        if state["code"]:
            return state["code"], record
        if error is not None or cause is not None:
            return 1, record
        return 0, record
    finally:
        _restore_signal_handlers(asyncio.get_running_loop(), installed)
        if stop_task is not None and not stop_task.done():
            stop_task.cancel()
            await asyncio.gather(stop_task, return_exceptions=True)


def _entry_problem(runtime: Runtime, plugin_id: str, contract: str) -> str | None:
    instance = runtime._registry.get(plugin_id)
    if instance is None or contract not in instance.provides:
        return f"entry_contract не предоставляется {plugin_id}: {contract}"
    return None


def cmd_call(args: argparse.Namespace) -> int:
    try:
        profile = load_profile_file(Path(args.profile))
        payload = json.loads(Path(args.input_file).read_text(encoding="utf-8"))
        manifest = _load_manifest(args.artifact_manifest)
    except (ConfigError, OSError, ValueError) as exc:
        print(_call_stdout(None, None, error={"code": "config", "message": str(exc)}))
        print(f"ошибка конфигурации: {exc}", file=sys.stderr)
        return 2
    runtime = Runtime(
        profile=profile, data_dir=Path(args.data_dir), artifact_manifest=manifest
    )
    code, record = _owned_call(
        runtime,
        args.plugin,
        args.contract,
        payload,
        cleanup_seconds=profile.host.grace_seconds,
    )
    if record is not None:
        print(record)
    return code


def _owned_call(
    runtime: Runtime,
    plugin_id: str,
    contract: str,
    payload: JsonObject,
    *,
    cleanup_seconds: float,
    require_provides: bool = False,
) -> tuple[int, str | None]:
    completed: list[tuple[int, str | None]] = []

    async def perform() -> tuple[int, str | None]:
        outcome = await _call_once(
            runtime,
            plugin_id,
            contract,
            payload,
            require_provides=require_provides,
            close=True,
        )
        completed.append(outcome)
        return outcome

    try:
        return run_owned(perform(), lambda: runtime, cleanup_seconds)
    except CleanupPending as pending:
        if completed:
            pending.exit_code = completed[0][0] or 1
            if completed[0][1] is not None:
                print(completed[0][1])
        raise


def _decode(text: object) -> object:
    if not isinstance(text, str):
        return text
    try:
        return json.loads(text)
    except ValueError:
        return text


def _decode_call(row: dict[str, object]) -> dict[str, object]:
    decoded = dict(row)
    for field in ("input", "result", "error"):
        decoded[field] = _decode(row.get(field))
    return decoded


def cmd_inspect(args: argparse.Namespace) -> int:
    path = Path(args.data_dir) / "host.sqlite3"
    store = TraceStore.open_inspect(path)
    try:
        if args.run_id:
            root_raw = store.read_root_call(args.run_id)
            if root_raw is None:
                raise ConfigError(f"run не найден: {args.run_id}")
            root = _decode_call(root_raw)
            record: dict[str, object] = {
                "run_id": args.run_id,
                "call_id": root["call_id"],
            }
            if root["result"] is not None:
                record["result"] = root["result"]
            else:
                record["error"] = root["error"]
            print(json.dumps(record, ensure_ascii=False, indent=2))
            return 0
        calls = store.read_calls()
        events = store.read_events()
    finally:
        store.close()
    root_row: dict[str, object] | None = None
    for row in reversed(calls):
        if row.get("parent_call_id") is None:
            root_row = row
            break
    payload = {
        "run_id": root_row["run_id"] if root_row else None,
        "root": _decode_call(root_row) if root_row else None,
        "calls": [_decode_call(row) for row in calls],
        "events": [{**event, "payload": _decode(event["payload"])} for event in events],
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


def cmd_validate_profile(args: argparse.Namespace) -> int:
    profile = load_profile_file(Path(args.profile))
    print(f"профиль корректен: {len(profile.plugins)} плагинов")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "run":
            return cmd_run(args)
        if args.command == "serve":
            return cmd_serve(args)
        if args.command == "call":
            return cmd_call(args)
        if args.command == "inspect":
            return cmd_inspect(args)
        return cmd_validate_profile(args)
    except CleanupPending:
        raise
    except ConfigError as exc:
        print(f"ошибка конфигурации: {exc}", file=sys.stderr)
        return 2
    except (RuntimeError, OSError) as exc:
        print(f"ошибка: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


def process_entry(argv: list[str] | None = None) -> int:
    """Вход отдельного процесса с завершением при зависшем startup cleanup."""
    try:
        return main(argv)
    except CleanupPending as pending:
        if not pending.runtime.cleanup_pending:
            raise
        print(
            f"{pending.phase}_cleanup_pending phase={pending.phase} "
            f"cause_type={type(pending.first_cause).__name__}",
            file=sys.stderr,
            flush=True,
        )
        sys.stdout.flush()
        os._exit(pending.exit_code)


if __name__ == "__main__":
    raise SystemExit(process_entry())
