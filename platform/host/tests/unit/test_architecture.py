import ast
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[2] / "src" / "backend"


def test_dependency_direction() -> None:
    violations = []
    for layer, forbidden in (
        ("domain", {"application", "infrastructure"}),
        ("application", {"infrastructure"}),
    ):
        for path in sorted((BACKEND_DIR / layer).rglob("*.py")):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if not isinstance(node, (ast.Import, ast.ImportFrom)):
                    continue
                modules = []
                if isinstance(node, ast.Import):
                    modules = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom):
                    if node.level:
                        relative = path.relative_to(BACKEND_DIR).parts[:-1]
                        base = relative[: len(relative) - node.level + 1]
                        modules = [".".join((*base, node.module or ""))]
                    else:
                        modules = [node.module or ""]
                for module in modules:
                    if module.split(".")[0] in forbidden:
                        violations.append(
                            f"{path.relative_to(BACKEND_DIR)}:{node.lineno}: {module}"
                        )
    assert not violations, "\n".join(violations)
