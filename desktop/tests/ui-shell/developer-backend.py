from __future__ import annotations

import argparse
import asyncio
import importlib
import importlib.metadata
import json
import sys
from pathlib import Path


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--product", type=Path, required=True)
    parser.add_argument("--backend", type=Path, required=True)
    parser.add_argument("--installed", type=Path, required=True)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--client-profile", type=Path, required=True)
    args = parser.parse_args()
    sys.path[:0] = [str(args.product), str(args.backend)]
    from distribution.remote.entry_fixture import EntryFixture

    origins = {}
    for name, distribution in (
        ("serafima_plugin_api", "serafima-plugin-api"),
        ("serafima_plugin_sdk", "serafima-plugin-sdk"),
        ("serafima_external_consumer", "serafima-external-consumer"),
        ("serafima_workspace", "serafima-workspace"),
        ("serafima_client_gateway", "serafima-client-gateway"),
    ):
        module = importlib.import_module(name)
        origin = Path(module.__file__).resolve()
        if not origin.is_relative_to(args.installed.resolve()):
            raise AssertionError(f"{name} загружен вне installed wheels")
        origins[name] = {
            "path": str(origin),
            "version": importlib.metadata.version(distribution),
        }

    class Fixture(EntryFixture):
        enabled = True
        incompatible = False

        def profile(self, credentials: bool = True) -> dict:
            profile = super().profile(credentials)
            if self.enabled:
                profile["plugins"].append(
                    {
                        "id": "external",
                        "distribution": "serafima-external-consumer",
                        "factory": "serafima_external_consumer.plugin:"
                        + ("create_incompatible" if self.incompatible else "create"),
                        "config": {},
                        "bindings": {},
                    }
                )
                catalog = next(
                    row for row in profile["plugins"] if row["id"] == "ui_catalog"
                )
                catalog["config"]["instance_ids"].append("external")
            return profile

    fixture = Fixture(args.state, args.client_profile)

    async def catalog() -> dict:
        reply = await fixture.wire("catalog.get", {})
        if not reply["ok"]:
            raise AssertionError(reply)
        return reply["result"]

    try:
        await fixture.start()
        print(
            json.dumps(
                {
                    "ready": True,
                    "origins": origins,
                    "config": str(fixture.directory / "native-config.json"),
                }
            ),
            flush=True,
        )
        while line := await asyncio.to_thread(sys.stdin.readline):
            request = json.loads(line)
            try:
                method = request["method"]
                values = request.get("args", {})
                if method == "restart":
                    await fixture.stop()
                    fixture.enabled = values.get("enabled", True)
                    await fixture.start()
                    result = await catalog()
                elif method == "incompatible":
                    await fixture.stop()
                    fixture.enabled = True
                    fixture.incompatible = True
                    try:
                        await fixture.start()
                    except Exception as error:
                        result = {"message": str(error), "type": type(error).__name__}
                    else:
                        raise AssertionError("несовместимый Python API принят")
                    finally:
                        await fixture.stop()
                        fixture.incompatible = False
                        await fixture.start()
                elif method == "report":
                    result = {
                        "origins": origins,
                        "catalog": await catalog(),
                        "model_called": (fixture.directory / "model.jsonl").exists(),
                        "submits": fixture.submits,
                    }
                else:
                    raise ValueError(f"unknown method {method}")
                response = {"id": request["id"], "ok": True, "result": result}
            except Exception as error:
                response = {
                    "id": request["id"],
                    "ok": False,
                    "error": {"code": type(error).__name__, "message": str(error)},
                }
            print(json.dumps(response, ensure_ascii=False), flush=True)
    finally:
        await fixture.stop()


if __name__ == "__main__":
    asyncio.run(main())
