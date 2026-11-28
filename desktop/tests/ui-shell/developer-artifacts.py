from __future__ import annotations

import argparse
import ast
import json
import re
import shutil
import sys
import zipfile
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("product", type=Path)
    parser.add_argument("evidence", type=Path)
    parser.add_argument("consumer", type=Path)
    args = parser.parse_args()
    sys.path.insert(0, str(args.product))
    from distribution.remote import frontend
    from distribution.remote.files import inventory, sha256, verify_inventory

    wheel = next(args.evidence.glob("serafima_external_consumer-*.whl"))
    with zipfile.ZipFile(wheel) as archive:
        source = archive.read("serafima_external_consumer/plugin.py").decode()
    tree = ast.parse(source)
    imports = sorted(
        {
            name
            for node in ast.walk(tree)
            for name in (
                [alias.name for alias in node.names]
                if isinstance(node, ast.Import)
                else [node.module or ""] if isinstance(node, ast.ImportFrom) else []
            )
        }
    )
    allowed = {
        "__future__",
        "json",
        "os",
        "services",
        "serafima_plugin_api",
        "serafima_plugin_sdk",
    }
    if any(name.split(".")[0] not in allowed for name in imports):
        raise AssertionError(imports)
    package = args.consumer / "node_modules/@serafima/serafima-external-consumer-ui"
    javascript = (package / "dist/index.js").read_text()
    frontend_imports = sorted(
        set(re.findall(r"\bfrom\s*['\"]([^'\"]+)['\"]", javascript))
    )
    if set(frontend_imports) - {"vue", "@serafima/ui-sdk"}:
        raise AssertionError(frontend_imports)
    files = inventory(package)
    verify_inventory(package, files)
    archive = next(args.evidence.glob("serafima-serafima-external-consumer-ui-*.tgz"))
    artifacts = json.loads((args.evidence / "artifacts.json").read_text())
    if sha256(archive) != artifacts[archive.name]["sha256"]:
        raise AssertionError("selected tgz mismatch")
    negative = args.consumer / "digest-negative"
    negative.mkdir()
    selected = negative / "selected.tgz"
    shutil.copyfile(archive, selected)
    root = negative / "package"
    shutil.copytree(package, root)
    metadata = {
        "archive": "selected.tgz",
        "sha256": sha256(selected),
        "root": "package",
        "files": files,
    }
    rejected = {}
    original = selected.read_bytes()
    selected.write_bytes(original + b"tampered")
    try:
        frontend.build(negative, {}, {"external": metadata})
    except ValueError as error:
        if str(error) != "Изменён selected tarball":
            raise
        rejected["archive"] = str(error)
    else:
        raise AssertionError("tampered tgz accepted")
    selected.write_bytes(original)
    entry = root / "dist/index.js"
    entry.write_bytes(entry.read_bytes() + b"\nchanged\n")
    try:
        frontend.build(negative, {}, {"external": metadata})
    except ValueError as error:
        if not str(error).startswith("Файл изменён:"):
            raise
        rejected["extracted_entry"] = str(error)
    else:
        raise AssertionError("tampered extracted entry accepted")
    (args.evidence / "public-imports-and-hash-guards.json").write_text(
        json.dumps(
            {
                "python_imports": imports,
                "frontend_imports": frontend_imports,
                "normal_inventory": files,
                "rejected": rejected,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    main()
