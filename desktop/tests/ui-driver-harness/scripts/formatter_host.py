from __future__ import annotations

import argparse
import asyncio
import json
import sqlite3
import sys
import tomllib
from pathlib import Path


def _trace_calls(data_dir: Path) -> list[dict]:
    from infrastructure.runtime.trace import TraceStore

    store = TraceStore.open_inspect(data_dir / "host.sqlite3")
    try:
        return store.read_calls()
    finally:
        store.close()


def _formatter_state(data_dir: Path) -> dict:
    db = data_dir / "state" / "formatter_a" / "formatter.sqlite3"
    conn = sqlite3.connect(db)
    try:
        receipts = [
            {"request_id": row[0], "receipt": json.loads(row[1])}
            for row in conn.execute(
                "SELECT request_id, receipt_json FROM receipts ORDER BY request_id"
            )
        ]
        history = [
            {"revision": row[0], "request_id": row[1]}
            for row in conn.execute(
                "SELECT revision, request_id FROM history ORDER BY revision"
            )
        ]
        settings = [
            {"case": row[0], "revision": row[1]}
            for row in conn.execute('SELECT "case", revision FROM settings')
        ]
    finally:
        conn.close()
    return {"receipts": receipts, "history": history, "settings": settings}


def _emit(payload: dict) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


TRIGGERS = {
    "update": (
        "CREATE TRIGGER probe_trap BEFORE UPDATE ON calls"
        " BEGIN SELECT RAISE(ABORT, 'probe trap'); END;"
    ),
    "insert": (
        "CREATE TRIGGER probe_trap BEFORE INSERT ON calls"
        " BEGIN SELECT RAISE(ABORT, 'probe trap'); END;"
    ),
}


def _trap(data_dir: Path, sql: str) -> None:
    conn = sqlite3.connect(data_dir / "host.sqlite3")
    try:
        conn.executescript(sql)
        conn.commit()
    finally:
        conn.close()


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--backend", required=True)
    parser.add_argument("--profile", required=True)
    parser.add_argument("--data-dir", required=True)
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--clear-trap", action="store_true")
    args = parser.parse_args()

    sys.path.insert(0, args.backend)
    from infrastructure.container.runtime import Runtime
    from infrastructure.runtime.profile import build_profile

    data_dir = Path(args.data_dir)
    if args.clear_trap:
        _trap(data_dir, "DROP TRIGGER IF EXISTS probe_trap")

    raw = tomllib.loads(Path(args.profile).read_text())
    for plugin in raw["plugins"]:
        if plugin["id"] == "ui_gateway":
            plugin["config"]["port"] = args.port
    runtime = Runtime(profile=build_profile(raw), data_dir=data_dir)
    await runtime.start()
    status = await runtime.invoke("ui_gateway", "ui.gateway.status.v0", {})
    _emit(
        {
            "event": "ready",
            "port": status["port"],
            "server_id": status["server_id"],
            "epoch": runtime.epoch,
            "revision": runtime.snapshot.revision,
        }
    )

    try:
        while True:
            line = await asyncio.get_running_loop().run_in_executor(
                None, sys.stdin.readline
            )
            if not line:
                break
            request = json.loads(line)
            op = request["op"]
            if op == "plant_trigger":
                _trap(data_dir, TRIGGERS[request.get("kind", "update")])
                _emit({"event": "ack", "op": op})
            elif op == "drop_trigger":
                _trap(data_dir, "DROP TRIGGER IF EXISTS probe_trap")
                _emit({"event": "ack", "op": op})
            elif op == "state":
                _emit(
                    {
                        "event": "state",
                        "formatter": _formatter_state(data_dir),
                        "trace_calls": _trace_calls(data_dir),
                        "fatal": runtime.fatal_cause,
                    }
                )
            elif op == "stop":
                break
    finally:
        try:
            await asyncio.wait_for(runtime.stop(), timeout=15)
        except BaseException:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
