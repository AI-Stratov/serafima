"""Automated architectural invariants for live Serafima layers and boundaries."""

from __future__ import annotations

import ast
import json
import re
import tomllib
from pathlib import Path

from packaging.version import Version

from composition.personal_assistant import FORBIDDEN_PERSONAL_DISTRIBUTIONS

REPO_ROOT = Path(__file__).resolve().parents[2]
PLATFORM_ROOT = REPO_ROOT / "platform"
PLUGINS_ROOT = REPO_ROOT / "plugins"
PRODUCT_ROOT = REPO_ROOT / "product"
DESKTOP_ROOT = REPO_ROOT / "desktop"

FORBIDDEN_INWARD_IMPORTS = frozenset(
    {
        "serafima_gitlab",
        "serafima_jira",
        "serafima_confluence",
        "serafima_sentry",
        "serafima_mail_calendar",
        "serafima_telegram",
        "serafima_bridge_stackchan",
        "serafima_work",
        "serafima_workspace",
        "serafima_orchestration_change",
        "serafima_orchestration_single",
        "serafima_runner_bridge",
        "serafima_verify_change",
        "serafima_verify_repo",
        "serafima_tools_work_change",
        "serafima_tools_work_report",
    }
)


def _top_module(name: str) -> str:
    return name.split(".", 1)[0]


def _imported_top_modules(py_file: Path) -> set[str]:
    tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found.add(_top_module(alias.name))
        elif isinstance(node, ast.ImportFrom) and node.module:
            found.add(_top_module(node.module))
    return found


def test_platform_and_client_gateway_never_import_concrete_integrations() -> None:
    scan_roots = (
        PLATFORM_ROOT / "host" / "src",
        PLATFORM_ROOT / "sdk" / "packages" / "plugin-api" / "src",
        PLATFORM_ROOT / "sdk" / "packages" / "plugin-sdk" / "src",
        PLUGINS_ROOT / "client-gateway" / "src",
    )
    violations: list[str] = []
    for root in scan_roots:
        for py_file in sorted(root.rglob("*.py")):
            imports = _imported_top_modules(py_file)
            bad = sorted(imports & FORBIDDEN_INWARD_IMPORTS)
            if bad:
                violations.append(f"{py_file.relative_to(REPO_ROOT)}: {bad}")
    assert not violations, "Inward dependency inversion:\n" + "\n".join(violations)

    for toml_path in (
        PLATFORM_ROOT / "sdk" / "packages" / "plugin-api" / "pyproject.toml",
        PLATFORM_ROOT / "sdk" / "packages" / "plugin-sdk" / "pyproject.toml",
        PLUGINS_ROOT / "client-gateway" / "pyproject.toml",
    ):
        data = tomllib.loads(toml_path.read_text(encoding="utf-8"))
        deps = data.get("project", {}).get("dependencies", [])
        for dep in deps:
            dist = re.split(r"[<>=!~;\s\[]", dep, maxsplit=1)[0]
            assert dist not in {
                "serafima-integration-gitlab",
                "serafima-integration-jira",
                "serafima-integration-confluence",
                "serafima-integration-sentry",
                "serafima-integration-mail-calendar",
                "serafima-integration-telegram",
                "serafima-bridge-stackchan",
                *FORBIDDEN_PERSONAL_DISTRIBUTIONS,
            }, f"{toml_path.relative_to(REPO_ROOT)} depends on {dist}"


def test_personal_and_public_scripts_respect_scope_boundaries() -> None:
    personal_files = (
        PRODUCT_ROOT / "composition" / "personal_assistant.py",
        PRODUCT_ROOT / "serve_personal_assistant.py",
        PRODUCT_ROOT / "ops" / "deploy-personal-pi.sh",
        PRODUCT_ROOT / "ops" / "build-public-release.sh",
    )
    for path in personal_files:
        text = path.read_text(encoding="utf-8")
        assert (
            "composition.report" not in text
        ), f"{path.name} imports composition.report"
        assert (
            "agent-runtime" not in text
        ), f"{path.name} references unused agent-runtime"
        assert "serafima_agent_runtime" not in text

    deploy_text = (PRODUCT_ROOT / "ops" / "deploy-personal-pi.sh").read_text(
        encoding="utf-8"
    )
    for forbidden_dist in FORBIDDEN_PERSONAL_DISTRIBUTIONS:
        short_pkg = forbidden_dist.removeprefix("serafima-")
        assert (
            f"\n  {short_pkg}\n" not in deploy_text
        ), f"deploy-personal-pi.sh ships forbidden {short_pkg}"

    public_text = (PRODUCT_ROOT / "ops" / "build-public-release.sh").read_text(
        encoding="utf-8"
    )
    core_match = re.search(
        r"CORE_PLUGINS=\(\s*(.*?)\s*\)", public_text, flags=re.DOTALL
    )
    assert core_match is not None
    core_entries = set(core_match.group(1).split())
    assert not (
        core_entries
        & {
            "integration-gitlab",
            "integration-jira",
            "integration-confluence",
            "integration-sentry",
            "integration-mail-calendar",
            "integration-telegram",
            "client-gateway",
            "model-glm",
            "work",
            "workspace",
        }
    )


def test_product_and_desktop_versions_stay_synchronized() -> None:
    raw_version = (PRODUCT_ROOT / "VERSION").read_text(encoding="utf-8").strip()
    tauri_conf = json.loads(
        (DESKTOP_ROOT / "tray-tauri" / "tauri.conf.json").read_text(encoding="utf-8")
    )
    product_toml = tomllib.loads(
        (PRODUCT_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    )
    pyproject_version = product_toml["project"]["version"]

    assert tauri_conf["version"] == raw_version
    assert Version(raw_version) == Version(pyproject_version)


def test_tray_modules_stay_decomposed_and_use_canonical_design_tokens() -> None:
    rust_tray_dir = DESKTOP_ROOT / "src" / "ui" / "tray"
    assert rust_tray_dir.is_dir()
    assert not (DESKTOP_ROOT / "src" / "ui" / "tray.rs").exists()

    for rs_file in sorted(rust_tray_dir.glob("*.rs")):
        line_count = len(rs_file.read_text(encoding="utf-8").splitlines())
        assert line_count <= 900, f"{rs_file.name} grew back to {line_count} lines"

    vue_tray_dir = DESKTOP_ROOT / "front" / "src" / "tray"
    for front_file in sorted([*vue_tray_dir.glob("*.ts"), *vue_tray_dir.glob("*.vue")]):
        line_count = len(front_file.read_text(encoding="utf-8").splitlines())
        assert line_count <= 900, f"{front_file.name} grew back to {line_count} lines"

    for entry_name in ("main.ts", "widget-main.ts"):
        entry_src = (vue_tray_dir / entry_name).read_text(encoding="utf-8")
        assert "virtual:serafima-tokens.css" in entry_src

    tray_css = (vue_tray_dir / "tray.css").read_text(encoding="utf-8")
    assert "--s-ink" not in tray_css
