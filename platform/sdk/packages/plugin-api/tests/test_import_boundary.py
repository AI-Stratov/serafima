import ast
import sys
from pathlib import Path

import serafima_plugin_api


def test_api_imports_only_stdlib_and_itself() -> None:
    root = Path(serafima_plugin_api.__file__).resolve().parent
    allowed = set(sys.stdlib_module_names) | {"serafima_plugin_api"}
    seen: set[str] = set()
    for path in sorted(root.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                seen.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                seen.add(node.module.split(".")[0])
    assert seen <= allowed, sorted(seen - allowed)
