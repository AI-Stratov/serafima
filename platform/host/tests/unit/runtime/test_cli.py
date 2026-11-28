import asyncio
import json
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest
from serafima_plugin_api import identify_package

from infrastructure.cli import main
from infrastructure.runtime.lock import RuntimeLock
from tests.unit.runtime.conftest import (
    NoRunTasksRuntime,
    lifecycle_module,
    open_test_runtime,
    plugin_table,
    profile_toml,
    read_trace,
    write_profile,
)

BACKEND_DIR = Path(__file__).resolve().parents[3] / "src" / "backend"
CONTRACT = "fixture.lifecycle.v0"


def _alpha_profile(tmp_path, config: str = "{}", host: str = "") -> Path:
    write_profile(
        tmp_path,
        profile_toml(
            plugin_table(
                "alpha",
                "k4fix-lifecycle",
                "k4fix_lifecycle.plugin:create",
                config=config,
            ),
            host=host,
        ),
    )
    return tmp_path / "profile.toml"


def test_version_flag(capsys):
    with pytest.raises(SystemExit) as info:
        main(["--version"])
    assert info.value.code == 0
    assert "serafima-host" in capsys.readouterr().out


def test_validate_profile_ok(tmp_path, fixtures):
    lifecycle_module()
    profile = _alpha_profile(tmp_path)
    assert main(["validate-profile", "--profile", str(profile)]) == 0


def test_validate_profile_unknown_field(tmp_path):
    bad = tmp_path / "bad.toml"
    bad.write_text('profile_version = 1\nunknown = "x"\n', encoding="utf-8")
    assert main(["validate-profile", "--profile", str(bad)]) == 2


def test_validate_profile_broken_toml(tmp_path):
    bad = tmp_path / "bad.toml"
    bad.write_text("profile_version = ", encoding="utf-8")
    assert main(["validate-profile", "--profile", str(bad)]) == 2


def test_validate_profile_wrong_version(tmp_path):
    bad = tmp_path / "bad.toml"
    bad.write_text("profile_version = 2\n", encoding="utf-8")
    assert main(["validate-profile", "--profile", str(bad)]) == 2


def test_validate_profile_missing_file(tmp_path):
    assert main(["validate-profile", "--profile", str(tmp_path / "nope.toml")]) == 2


def test_inspect_prints_calls_and_events(tmp_path, fixtures, capsys):
    lifecycle_module()
    profile = write_profile(
        tmp_path,
        profile_toml(
            plugin_table("alpha", "k4fix-lifecycle", "k4fix_lifecycle.plugin:create")
        ),
    )
    runtime = open_test_runtime(tmp_path, profile)
    result = asyncio.run(runtime.invoke("alpha", CONTRACT, {"n": 7}))
    asyncio.run(runtime.close())
    assert result == {"echo": {"n": 7}, "instance": "alpha"}
    assert main(["inspect", "--data-dir", str(tmp_path / "data")]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["run_id"] == payload["root"]["run_id"]
    assert payload["root"]["contract"] == CONTRACT
    assert payload["root"]["state"] == "succeeded"
    assert payload["root"]["result"] == {"echo": {"n": 7}, "instance": "alpha"}
    assert [row["call_id"] for row in payload["calls"]] == [payload["root"]["call_id"]]
    seqs = [event["seq"] for event in payload["events"]]
    assert seqs == sorted(seqs) and seqs
    kinds = [event["kind"] for event in payload["events"]]
    assert "call_started" in kinds and "call_finished" in kinds


def test_inspect_run_id_reads_result(tmp_path, fixtures, capsys):
    lifecycle_module()
    profile = write_profile(
        tmp_path,
        profile_toml(
            plugin_table("alpha", "k4fix-lifecycle", "k4fix_lifecycle.plugin:create")
        ),
    )
    runtime = open_test_runtime(tmp_path, profile)
    asyncio.run(runtime.invoke("alpha", CONTRACT, {"n": 7}))
    asyncio.run(runtime.close())
    store = read_trace(tmp_path / "data")
    run_id = store.read_calls()[0]["run_id"]
    store.close()
    assert (
        main(["inspect", "--data-dir", str(tmp_path / "data"), "--run-id", run_id]) == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["run_id"] == run_id
    assert payload["call_id"]
    assert payload["result"] == {"echo": {"n": 7}, "instance": "alpha"}


def test_inspect_unknown_run_id_fails(tmp_path, fixtures):
    lifecycle_module()
    profile = write_profile(
        tmp_path,
        profile_toml(
            plugin_table("alpha", "k4fix-lifecycle", "k4fix_lifecycle.plugin:create")
        ),
    )
    runtime = open_test_runtime(tmp_path, profile)
    asyncio.run(runtime.invoke("alpha", CONTRACT, {"n": 1}))
    asyncio.run(runtime.close())
    assert (
        main(["inspect", "--data-dir", str(tmp_path / "data"), "--run-id", "no-such"])
        == 2
    )


def test_inspect_unsupported_trace_version(tmp_path, fixtures):
    lifecycle_module()
    profile = write_profile(
        tmp_path,
        profile_toml(
            plugin_table("alpha", "k4fix-lifecycle", "k4fix_lifecycle.plugin:create")
        ),
    )
    runtime = open_test_runtime(tmp_path, profile)
    asyncio.run(runtime.invoke("alpha", CONTRACT, {"n": 1}))
    asyncio.run(runtime.close())
    import sqlite3

    conn = sqlite3.connect(tmp_path / "data" / "host.sqlite3")
    conn.execute("PRAGMA user_version = 99")
    conn.commit()
    conn.close()
    assert main(["inspect", "--data-dir", str(tmp_path / "data")]) == 2


def test_inspect_without_trace_fails(tmp_path):
    assert main(["inspect", "--data-dir", str(tmp_path)]) == 2


def test_call_prints_ids_and_result(tmp_path, fixtures, capsys):
    lifecycle_module()
    profile = _alpha_profile(tmp_path)
    data_dir = tmp_path / "call-data"
    input_file = tmp_path / "input.json"
    input_file.write_text('{"n": 7}', encoding="utf-8")
    assert (
        main(
            [
                "call",
                "--profile",
                str(profile),
                "--data-dir",
                str(data_dir),
                "--plugin",
                "alpha",
                "--contract",
                CONTRACT,
                "--input-file",
                str(input_file),
            ]
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["run_id"] and payload["call_id"]
    assert payload["run_id"] != payload["call_id"]
    assert payload["result"] == {"echo": {"n": 7}, "instance": "alpha"}
    store = read_trace(data_dir)
    calls = store.read_calls()
    events = store.read_events()
    store.close()
    assert calls[0]["state"] == "succeeded"
    assert calls[0]["call_id"] == payload["call_id"]
    assert calls[0]["run_id"] == payload["run_id"]
    assert {event["call_id"] for event in events if event["call_id"]} == {
        payload["call_id"]
    }


def test_call_execution_error_exits_one(tmp_path, fixtures, capsys):
    lifecycle_module()
    profile = _alpha_profile(tmp_path, config="{behavior = 'fail_call'}")
    input_file = tmp_path / "input.json"
    input_file.write_text('{"n": 1}', encoding="utf-8")
    assert (
        main(
            [
                "call",
                "--profile",
                str(profile),
                "--data-dir",
                str(tmp_path / "data"),
                "--plugin",
                "alpha",
                "--contract",
                CONTRACT,
                "--input-file",
                str(input_file),
            ]
        )
        == 1
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["run_id"] and payload["call_id"]
    assert payload["error"]["code"] == "boom"
    store = read_trace(tmp_path / "data")
    calls = store.read_calls()
    store.close()
    assert calls[0]["state"] == "failed"
    assert calls[0]["call_id"] == payload["call_id"]


def test_call_config_error_prints_null_ids(tmp_path, fixtures, capsys):
    lifecycle_module()
    profile = _alpha_profile(tmp_path)
    missing = tmp_path / "missing.json"
    assert (
        main(
            [
                "call",
                "--profile",
                str(profile),
                "--data-dir",
                str(tmp_path / "data"),
                "--plugin",
                "alpha",
                "--contract",
                CONTRACT,
                "--input-file",
                str(missing),
            ]
        )
        == 2
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["run_id"] is None
    assert payload["call_id"] is None
    assert payload["error"]["code"] == "config"


def test_call_busy_data_dir_exits_one(tmp_path, fixtures, capsys):
    lifecycle_module()
    profile_obj = write_profile(
        tmp_path,
        profile_toml(
            plugin_table("alpha", "k4fix-lifecycle", "k4fix_lifecycle.plugin:create")
        ),
    )
    runtime = open_test_runtime(tmp_path, profile_obj)
    profile = _alpha_profile(tmp_path)
    input_file = tmp_path / "input.json"
    input_file.write_text("{}", encoding="utf-8")
    try:
        assert (
            main(
                [
                    "call",
                    "--profile",
                    str(profile),
                    "--data-dir",
                    str(tmp_path / "data"),
                    "--plugin",
                    "alpha",
                    "--contract",
                    CONTRACT,
                    "--input-file",
                    str(input_file),
                ]
            )
            == 1
        )
    finally:
        asyncio.run(runtime.close())
    assert "каталог данных занят" in capsys.readouterr().err


def _call_args(profile: Path, data_dir: Path, input_file: Path) -> list[str]:
    return [
        "call",
        "--profile",
        str(profile),
        "--data-dir",
        str(data_dir),
        "--plugin",
        "alpha",
        "--contract",
        CONTRACT,
        "--input-file",
        str(input_file),
    ]


def test_call_success_closes_runtime_and_reopens(tmp_path, fixtures, capsys):
    module = lifecycle_module()
    profile = write_profile(
        tmp_path,
        profile_toml(
            plugin_table("alpha", "k4fix-lifecycle", "k4fix_lifecycle.plugin:create")
        ),
    )
    profile_path = tmp_path / "profile.toml"
    data_dir = tmp_path / "data"
    input_file = tmp_path / "input.json"
    input_file.write_text('{"n": 7}', encoding="utf-8")
    assert main(_call_args(profile_path, data_dir, input_file)) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["result"] == {"echo": {"n": 7}, "instance": "alpha"}
    store = read_trace(data_dir)
    epoch = store.read_last_epoch()
    store.close()
    assert epoch["finished_at"]
    assert epoch["fatal_cause"] is None
    assert module.STATE["alpha"]["close"] == 1
    with RuntimeLock(data_dir):
        pass
    runtime = open_test_runtime(tmp_path, profile)
    result = asyncio.run(runtime.invoke("alpha", CONTRACT, {"n": 8}))
    asyncio.run(runtime.close())
    assert result == {"echo": {"n": 8}, "instance": "alpha"}


def test_call_service_error_closes_runtime_and_reopens(tmp_path, fixtures, capsys):
    module = lifecycle_module()
    profile = write_profile(
        tmp_path,
        profile_toml(
            plugin_table(
                "alpha",
                "k4fix-lifecycle",
                "k4fix_lifecycle.plugin:create",
                config="{behavior = 'fail_call'}",
            )
        ),
    )
    profile_path = tmp_path / "profile.toml"
    data_dir = tmp_path / "data"
    input_file = tmp_path / "input.json"
    input_file.write_text('{"n": 1}', encoding="utf-8")
    assert main(_call_args(profile_path, data_dir, input_file)) == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["error"]["code"] == "boom"
    store = read_trace(data_dir)
    epoch = store.read_last_epoch()
    store.close()
    assert epoch["finished_at"]
    assert module.STATE["alpha"]["close"] == 1
    with RuntimeLock(data_dir):
        pass
    runtime = open_test_runtime(tmp_path, profile)
    asyncio.run(runtime.close())


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _http_process(profile, data_dir: Path, port: int) -> subprocess.Popen:
    return _http_process_extra(profile, data_dir, [], port)


def _http_process_extra(
    profile, data_dir: Path, extra: list[str], port: int = 5000
) -> subprocess.Popen:
    env = dict(os.environ, PYTHONPATH=str(BACKEND_DIR))
    return subprocess.Popen(
        [
            sys.executable,
            "-m",
            "infrastructure.cli",
            "serve",
            "--http",
            "--profile",
            str(profile),
            "--data-dir",
            str(data_dir),
            *extra,
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ],
        env=env,
        cwd=str(BACKEND_DIR),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )


def test_serve_http_serves_ready_and_stops_on_sigint(tmp_path, fixtures):
    lifecycle_module()
    profile = _alpha_profile(tmp_path)
    port = _free_port()
    process = _http_process(profile, tmp_path / "data", port)
    try:
        deadline = time.monotonic() + 60
        while True:
            if time.monotonic() > deadline:
                raise RuntimeError("host не поднял readiness за 60 секунд")
            if process.poll() is not None:
                raise RuntimeError(
                    f"host завершился рано: {process.returncode} "
                    f"{process.stderr.read().decode()}"
                )
            try:
                response = httpx.get(
                    f"http://127.0.0.1:{port}/api/v1/health/ready", timeout=1.0
                )
                if response.status_code == 200:
                    break
            except httpx.TransportError:
                time.sleep(0.1)
        assert response.json() == {"status": "ready", "scope": "runtime"}
        process.send_signal(signal.SIGINT)
        assert process.wait(timeout=30) == 0
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=10)
    assert main(["inspect", "--data-dir", str(tmp_path / "data")]) == 0


def test_serve_http_failing_open_exits_nonzero(tmp_path, fixtures):
    lifecycle_module()
    profile = _alpha_profile(tmp_path, config="{behavior = 'open_fail'}")
    process = _http_process(profile, tmp_path / "data", _free_port())
    try:
        assert process.wait(timeout=60) != 0
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=10)


def _cli_process(profile, data_dir, *args) -> subprocess.Popen:
    env = dict(os.environ, PYTHONPATH=str(BACKEND_DIR))
    return subprocess.Popen(
        [
            sys.executable,
            "-m",
            "infrastructure.cli",
            *args,
            "--profile",
            str(profile),
            "--data-dir",
            str(data_dir),
        ],
        env=env,
        cwd=str(BACKEND_DIR),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )


def _wait_call_started(data_dir: Path, timeout: float = 30) -> None:
    deadline = time.monotonic() + timeout
    while True:
        if time.monotonic() > deadline:
            raise RuntimeError("call не начал вызов за 30 секунд")
        trace_file = data_dir / "host.sqlite3"
        if trace_file.is_file():
            try:
                store = read_trace(data_dir)
                calls = store.read_calls()
                store.close()
                if calls:
                    return
            except Exception:
                pass
        time.sleep(0.1)


def _finalize_process(process: subprocess.Popen) -> None:
    if process.poll() is None:
        process.kill()
        process.wait(timeout=10)


def _command_process(
    command: str,
    tmp_path: Path,
    config: str = "{}",
    host: str = "",
    input_file: Path | None = None,
) -> subprocess.Popen:
    if command == "call":
        profile = _alpha_profile(tmp_path, config=config, host=host)
        args: list[str] = ["call", "--plugin", "alpha", "--contract", CONTRACT]
    else:
        profile = _entry_alpha_profile(tmp_path, config=config, host=host)
        args = ["run"]
    if input_file is None:
        input_file = tmp_path / "input.json"
        input_file.write_text("{}", encoding="utf-8")
    return _cli_process(
        profile, tmp_path / "data", *args, "--input-file", str(input_file)
    )


def _lifecycle_manifest_file(tmp_path: Path) -> Path:
    identity = identify_package("k4fix-lifecycle", "k4fix_lifecycle.plugin")
    manifest = {
        "manifest_version": 1,
        "packages": [
            {
                "distribution": "k4fix-lifecycle",
                "version": identity.version,
                "wheel_filename": "k4fix_lifecycle-0.1.0-py3-none-any.whl",
                "wheel_sha256": "a" * 64,
                "code_sha256": identity.code_sha256,
            }
        ],
    }
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    return path


def test_call_with_artifact_manifest(tmp_path, fixtures, capsys):
    lifecycle_module()
    profile = _alpha_profile(tmp_path)
    data_dir = tmp_path / "call-data"
    input_file = tmp_path / "input.json"
    input_file.write_text("{}", encoding="utf-8")
    manifest = _lifecycle_manifest_file(tmp_path)
    assert (
        main(
            [
                "call",
                "--profile",
                str(profile),
                "--data-dir",
                str(data_dir),
                "--artifact-manifest",
                str(manifest),
                "--plugin",
                "alpha",
                "--contract",
                CONTRACT,
                "--input-file",
                str(input_file),
            ]
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["result"] == {"echo": {}, "instance": "alpha"}
    store = read_trace(data_dir)
    epoch = store.read_last_epoch()
    store.close()
    snapshot = json.loads(epoch["snapshot"])
    artifact = snapshot["instances"][0]["artifact"]
    assert artifact["wheel_sha256"] == "a" * 64


def test_call_broken_manifest_exits_two(tmp_path, fixtures, capsys):
    lifecycle_module()
    profile = _alpha_profile(tmp_path)
    input_file = tmp_path / "input.json"
    input_file.write_text("{}", encoding="utf-8")
    manifest = tmp_path / "manifest.json"
    manifest.write_text("{oops", encoding="utf-8")
    assert (
        main(
            [
                "call",
                "--profile",
                str(profile),
                "--data-dir",
                str(tmp_path / "data"),
                "--artifact-manifest",
                str(manifest),
                "--plugin",
                "alpha",
                "--contract",
                CONTRACT,
                "--input-file",
                str(input_file),
            ]
        )
        == 2
    )
    captured = capsys.readouterr()
    assert "ошибка конфигурации" in captured.err
    payload = json.loads(captured.out)
    assert payload["run_id"] is None and payload["call_id"] is None
    assert payload["error"]["code"] == "config"


def test_serve_with_artifact_manifest(tmp_path, fixtures):
    lifecycle_module()
    profile = _alpha_profile(tmp_path)
    manifest = _lifecycle_manifest_file(tmp_path)
    process = _cli_process(
        profile, tmp_path / "data", "serve", "--artifact-manifest", str(manifest)
    )
    try:
        deadline = time.monotonic() + 30
        while True:
            if time.monotonic() > deadline:
                raise RuntimeError("serve не поднял runtime за 30 секунд")
            if process.poll() is not None:
                raise RuntimeError(
                    f"serve завершился рано: {process.returncode} "
                    f"{process.stderr.read().decode()}"
                )
            if (tmp_path / "data" / "host.sqlite3").is_file():
                store = read_trace(tmp_path / "data")
                epoch = store.read_last_epoch()
                store.close()
                if epoch is not None and epoch.get("snapshot"):
                    break
            time.sleep(0.1)
        process.send_signal(signal.SIGTERM)
        assert process.wait(timeout=30) == 143
        snapshot = json.loads(epoch["snapshot"])
        assert snapshot["instances"][0]["artifact"]["wheel_sha256"] == "a" * 64
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=10)


def test_serve_http_rejects_broken_manifest(tmp_path, fixtures):
    lifecycle_module()
    profile = _alpha_profile(tmp_path)
    manifest = tmp_path / "manifest.json"
    manifest.write_text("{oops", encoding="utf-8")
    process = _http_process_extra(
        profile, tmp_path / "data", ["--artifact-manifest", str(manifest)]
    )
    try:
        assert process.wait(timeout=30) == 2
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=10)
    assert "ошибка конфигурации" in process.stderr.read().decode()


def test_serve_stops_on_sigterm_with_drain(tmp_path, fixtures):
    lifecycle_module()
    profile = _alpha_profile(tmp_path)
    process = _cli_process(profile, tmp_path / "data", "serve")
    try:
        deadline = time.monotonic() + 30
        while True:
            if time.monotonic() > deadline:
                raise RuntimeError("serve не поднял runtime за 30 секунд")
            if process.poll() is not None:
                raise RuntimeError(
                    f"serve завершился рано: {process.returncode} "
                    f"{process.stderr.read().decode()}"
                )
            trace_file = tmp_path / "data" / "host.sqlite3"
            if trace_file.is_file():
                store = read_trace(tmp_path / "data")
                epoch = store.read_last_epoch()
                store.close()
                if epoch is not None and epoch.get("snapshot"):
                    break
            time.sleep(0.1)
        process.send_signal(signal.SIGTERM)
        assert process.wait(timeout=30) == 143
        store = read_trace(tmp_path / "data")
        epoch = store.read_last_epoch()
        store.close()
        assert epoch["finished_at"]
        assert epoch["fatal_cause"] is None
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=10)


def test_call_interrupted_by_sigint_exits_130(tmp_path, fixtures):
    lifecycle_module()
    profile = _alpha_profile(
        tmp_path,
        config="{behavior = 'wait_release'}",
        host="[host]\ngrace_seconds = 1.0\ncancel_seconds = 1.0\nclose_seconds = 1.0\n",
    )
    data_dir = tmp_path / "data"
    input_file = tmp_path / "input.json"
    input_file.write_text("{}", encoding="utf-8")
    process = _cli_process(
        profile,
        data_dir,
        "call",
        "--plugin",
        "alpha",
        "--contract",
        CONTRACT,
        "--input-file",
        str(input_file),
    )
    try:
        _wait_call_started(data_dir)
        process.send_signal(signal.SIGINT)
        assert process.wait(timeout=30) == 130
        payload = json.loads(process.stdout.read().decode())
        assert payload["error"]["code"] == "interrupted"
        store = read_trace(data_dir)
        calls = store.read_calls()
        epoch = store.read_last_epoch()
        events = store.read_events()
        store.close()
        assert calls[0]["state"] == "cancelled"
        assert epoch["finished_at"]
        kinds = [event["kind"] for event in events]
        assert "call_started" in kinds and "call_finished" in kinds
    finally:
        _finalize_process(process)


def _entry_alpha_profile(
    tmp_path, config: str = "{}", contract: str = CONTRACT, host: str = ""
) -> Path:
    write_profile(
        tmp_path,
        profile_toml(
            plugin_table(
                "alpha",
                "k4fix-lifecycle",
                "k4fix_lifecycle.plugin:create",
                config=config,
            ),
            host=host,
            entry=("entry_plugin = 'alpha'\n" f"entry_contract = '{contract}'\n"),
        ),
    )
    return tmp_path / "profile.toml"


def _run_args(profile: Path, data_dir: Path, input_file: Path) -> list[str]:
    return [
        "run",
        "--profile",
        str(profile),
        "--data-dir",
        str(data_dir),
        "--input-file",
        str(input_file),
    ]


def test_run_invokes_entry_and_exits_zero(tmp_path, fixtures, capsys):
    lifecycle_module()
    profile = _entry_alpha_profile(tmp_path)
    input_file = tmp_path / "input.json"
    input_file.write_text('{"n": 7}', encoding="utf-8")
    data_dir = tmp_path / "data"
    assert main(_run_args(profile, data_dir, input_file)) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["run_id"] and payload["call_id"]
    assert payload["run_id"] != payload["call_id"]
    assert payload["result"] == {"echo": {"n": 7}, "instance": "alpha"}
    store = read_trace(data_dir)
    calls = store.read_calls()
    epoch = store.read_last_epoch()
    events = store.read_events()
    store.close()
    assert calls[0]["state"] == "succeeded"
    assert calls[0]["call_id"] == payload["call_id"]
    assert calls[0]["run_id"] == payload["run_id"]
    assert epoch["finished_at"]
    assert epoch["fatal_cause"] is None
    assert {event["call_id"] for event in events if event["call_id"]} == {
        payload["call_id"]
    }


def test_run_execution_error_exits_one(tmp_path, fixtures, capsys):
    lifecycle_module()
    profile = _entry_alpha_profile(tmp_path, config="{behavior = 'fail_call'}")
    input_file = tmp_path / "input.json"
    input_file.write_text("{}", encoding="utf-8")
    assert main(_run_args(profile, tmp_path / "data", input_file)) == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["run_id"] and payload["call_id"]
    assert payload["error"]["code"] == "boom"
    store = read_trace(tmp_path / "data")
    calls = store.read_calls()
    epoch = store.read_last_epoch()
    store.close()
    assert calls[0]["state"] == "failed"
    assert calls[0]["call_id"] == payload["call_id"]
    assert epoch["finished_at"]


def test_run_without_entry_exits_two_before_bootstrap(tmp_path, fixtures, capsys):
    lifecycle_module()
    profile = _alpha_profile(tmp_path)
    input_file = tmp_path / "input.json"
    input_file.write_text("{}", encoding="utf-8")
    data_dir = tmp_path / "data"
    assert main(_run_args(profile, data_dir, input_file)) == 2
    captured = capsys.readouterr()
    payload = json.loads(captured.out)
    assert payload["run_id"] is None and payload["call_id"] is None
    assert payload["error"]["code"] == "config"
    assert "ошибка конфигурации" in captured.err
    assert not (data_dir / "host.sqlite3").exists()


def test_run_rejects_entry_contract_not_provided(tmp_path, fixtures, capsys):
    lifecycle_module()
    profile = _entry_alpha_profile(tmp_path, contract="fixture.other.v0")
    input_file = tmp_path / "input.json"
    input_file.write_text("{}", encoding="utf-8")
    data_dir = tmp_path / "data"
    assert main(_run_args(profile, data_dir, input_file)) == 2
    payload = json.loads(capsys.readouterr().out)
    assert payload["run_id"] is None and payload["call_id"] is None
    assert payload["error"]["code"] == "config"
    store = read_trace(data_dir)
    calls = store.read_calls()
    epoch = store.read_last_epoch()
    store.close()
    assert calls == []
    assert epoch["finished_at"]


@pytest.mark.parametrize("command", ["call", "run"])
def test_subprocess_success_exit_zero(tmp_path, fixtures, command):
    lifecycle_module()
    process = _command_process(command, tmp_path)
    try:
        assert process.wait(timeout=60) == 0
    finally:
        _finalize_process(process)
    payload = json.loads(process.stdout.read().decode())
    assert set(payload) == {"run_id", "call_id", "result"}
    assert payload["result"] == {"echo": {}, "instance": "alpha"}
    store = read_trace(tmp_path / "data")
    epoch = store.read_last_epoch()
    store.close()
    assert epoch["finished_at"]
    assert epoch["fatal_cause"] is None


@pytest.mark.parametrize("command", ["call", "run"])
def test_subprocess_execution_error_exits_one(tmp_path, fixtures, command):
    lifecycle_module()
    process = _command_process(command, tmp_path, config="{behavior = 'fail_call'}")
    try:
        assert process.wait(timeout=60) == 1
    finally:
        _finalize_process(process)
    payload = json.loads(process.stdout.read().decode())
    assert set(payload) == {"run_id", "call_id", "error"}
    assert payload["error"]["code"] == "boom"


@pytest.mark.parametrize("command", ["call", "run"])
def test_subprocess_config_error_exits_two(tmp_path, fixtures, command):
    lifecycle_module()
    process = _command_process(command, tmp_path, input_file=tmp_path / "missing.json")
    try:
        assert process.wait(timeout=60) == 2
    finally:
        _finalize_process(process)
    payload = json.loads(process.stdout.read().decode())
    assert set(payload) == {"run_id", "call_id", "error"}
    assert payload["run_id"] is None and payload["call_id"] is None
    assert payload["error"]["code"] == "config"
    assert "ошибка конфигурации" in process.stderr.read().decode()


@pytest.mark.parametrize(
    ("command", "sig", "code"),
    [
        ("call", signal.SIGINT, 130),
        ("call", signal.SIGTERM, 143),
        ("run", signal.SIGINT, 130),
        ("run", signal.SIGTERM, 143),
    ],
)
def test_subprocess_interrupt_exits_signal_code(tmp_path, fixtures, command, sig, code):
    lifecycle_module()
    host = "[host]\ngrace_seconds = 1.0\ncancel_seconds = 1.0\nclose_seconds = 1.0\n"
    process = _command_process(
        command, tmp_path, config="{behavior = 'wait_release'}", host=host
    )
    try:
        _wait_call_started(tmp_path / "data")
        process.send_signal(sig)
        assert process.wait(timeout=30) == code
        payload = json.loads(process.stdout.read().decode())
        assert payload["error"]["code"] == "interrupted"
        store = read_trace(tmp_path / "data")
        calls = store.read_calls()
        epoch = store.read_last_epoch()
        store.close()
        assert calls[0]["state"] == "cancelled"
        assert epoch["finished_at"]
    finally:
        _finalize_process(process)


@pytest.mark.parametrize("command", ["call", "run"])
def test_subprocess_shutdown_fatal_success_not_exit_zero(tmp_path, fixtures, command):
    lifecycle_module()
    host = "[host]\ngrace_seconds = 1.0\ncancel_seconds = 1.0\nclose_seconds = 0.5\n"
    process = _command_process(
        command, tmp_path, config="{behavior = 'close_hang'}", host=host
    )
    try:
        assert process.wait(timeout=60) == 1
    finally:
        _finalize_process(process)
    payload = json.loads(process.stdout.read().decode())
    assert set(payload) == {"run_id", "call_id", "result"}
    assert payload["result"] == {"echo": {}, "instance": "alpha"}
    assert "ошибка остановки runtime:" in process.stderr.read().decode()


@pytest.mark.parametrize(
    ("sig", "code"),
    [(signal.SIGINT, 130), (signal.SIGTERM, 143)],
)
def test_subprocess_signal_overrides_shutdown_fatal(tmp_path, fixtures, sig, code):
    lifecycle_module()
    host = "[host]\ngrace_seconds = 1.0\ncancel_seconds = 1.0\nclose_seconds = 0.5\n"
    profile_path = tmp_path / "profile.toml"
    write_profile(
        tmp_path,
        profile_toml(
            plugin_table(
                "alpha",
                "k4fix-lifecycle",
                "k4fix_lifecycle.plugin:create",
                config="{behavior = 'wait_release'}",
            ),
            plugin_table(
                "beta",
                "k4fix-lifecycle",
                "k4fix_lifecycle.plugin:create",
                config="{behavior = 'close_hang'}",
            ),
            host=host,
        ),
    )
    input_file = tmp_path / "input.json"
    input_file.write_text("{}", encoding="utf-8")
    process = _cli_process(
        profile_path,
        tmp_path / "data",
        "call",
        "--plugin",
        "alpha",
        "--contract",
        CONTRACT,
        "--input-file",
        str(input_file),
    )
    try:
        _wait_call_started(tmp_path / "data")
        process.send_signal(sig)
        assert process.wait(timeout=30) == code
        payload = json.loads(process.stdout.read().decode())
        assert payload["error"]["code"] == "interrupted"
        assert "ошибка остановки runtime:" in process.stderr.read().decode()
    finally:
        _finalize_process(process)


def test_stop_defer_keeps_resources_until_real_cleanup(tmp_path, fixtures):
    module = lifecycle_module()
    profile = write_profile(
        tmp_path,
        profile_toml(
            plugin_table(
                "alpha",
                "k4fix-lifecycle",
                "k4fix_lifecycle.plugin:create",
                config="{behavior = 'close_hang'}",
            ),
            host="[host]\nclose_seconds = 0.5\n",
        ),
    )
    data_dir = tmp_path / "data"

    async def _scenario():
        runtime = NoRunTasksRuntime(profile=profile, data_dir=data_dir)
        await runtime.open()
        run_id, call_id, result, error = await runtime.invoke_root(
            "alpha", CONTRACT, {"n": 1}
        )
        assert error is None
        assert result == {"echo": {"n": 1}, "instance": "alpha"}
        await runtime.stop()
        cause = runtime.fatal_cause
        assert cause is not None and "close превысил close_seconds" in cause
        store = read_trace(data_dir)
        epoch = store.read_last_epoch()
        store.close()
        assert epoch["finished_at"] is None
        with pytest.raises(RuntimeError, match="каталог данных занят"):
            RuntimeLock(data_dir).acquire()
        module.CLOSE_RELEASE["alpha"].set()
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            store = read_trace(data_dir)
            epoch = store.read_last_epoch()
            store.close()
            if epoch["finished_at"]:
                break
            await asyncio.sleep(0.05)
        assert epoch["finished_at"]
        lock = RuntimeLock(data_dir)
        lock.acquire()
        lock.release()

    asyncio.run(_scenario())
