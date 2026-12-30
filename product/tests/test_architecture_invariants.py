"""Automated architectural invariants for live Serafima layers and boundaries."""

from __future__ import annotations

import ast
import json
import re
import tomllib
from pathlib import Path

from packaging.version import Version

from composition._types import Provider
from composition.personal_assistant import (
    FORBIDDEN_PERSONAL_DISTRIBUTIONS,
    build_personal_assistant_profile,
)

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

    assert not (PRODUCT_ROOT / "ops" / "build-public-release.sh").exists()
    assert not (DESKTOP_ROOT / "src" / "main.rs").exists()
    assert not (DESKTOP_ROOT / "src" / "bin" / "serafima-remote.rs").exists()
    assert not (DESKTOP_ROOT / "src" / "distribution").exists()
    assert not (DESKTOP_ROOT / "front" / "src" / "cabinet").exists()
    assert not (DESKTOP_ROOT / "tests" / "ui-shell").exists()


def test_product_and_desktop_versions_stay_synchronized() -> None:
    raw_version = (PRODUCT_ROOT / "VERSION").read_text(encoding="utf-8").strip()
    tauri_conf = json.loads(
        (DESKTOP_ROOT / "tray-tauri" / "tauri.conf.json").read_text(encoding="utf-8")
    )
    product_toml = tomllib.loads(
        (PRODUCT_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    )
    cargo_toml = tomllib.loads(
        (DESKTOP_ROOT / "Cargo.toml").read_text(encoding="utf-8")
    )
    pyproject_version = product_toml["project"]["version"]
    cargo_version = cargo_toml["package"]["version"]

    assert tauri_conf["version"] == raw_version
    assert cargo_version == raw_version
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


def _strip_fenced_code(text: str) -> str:
    lines: list[str] = []
    in_fence = False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
            continue
        if not in_fence:
            lines.append(line)
    return "\n".join(lines)


def test_every_plugin_package_is_covered_by_dev_check_and_ci() -> None:
    dev_check = (PRODUCT_ROOT / "ops" / "dev-check.sh").read_text(encoding="utf-8")
    ci_yml = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(
        encoding="utf-8"
    )
    plugin_tomls = sorted(PLUGINS_ROOT.rglob("pyproject.toml"))
    missing_dev: list[str] = []
    missing_ci: list[str] = []
    for toml_path in plugin_tomls:
        pkg_dir = toml_path.parent
        if pkg_dir == PLUGINS_ROOT:
            continue
        rel = pkg_dir.relative_to(PLUGINS_ROOT).as_posix()
        if rel not in dev_check:
            missing_dev.append(rel)
        if rel not in ci_yml:
            missing_ci.append(rel)
    assert not missing_dev, f"Plugins missing from dev-check.sh: {missing_dev}"
    assert not missing_ci, f"Plugins missing from ci.yml: {missing_ci}"


def test_public_docs_evals_and_makefile_hygiene() -> None:
    makefile_path = REPO_ROOT / "Makefile"
    assert makefile_path.is_file(), "Root Makefile is required"
    makefile_text = makefile_path.read_text(encoding="utf-8")
    for target in (
        "hygiene:",
        "invariants:",
        "eval-offline:",
        "test-pkg:",
        "check-fast:",
        "check:",
    ):
        assert target in makefile_text, f"Makefile missing target {target}"

    required_docs = (
        REPO_ROOT / "README.md",
        REPO_ROOT / "ARCHITECTURE.md",
        REPO_ROOT / "CONTRIBUTING.md",
        REPO_ROOT / "ROADMAP.md",
        REPO_ROOT / "CHANGELOG.md",
        REPO_ROOT / "docs" / "experiments" / "README.md",
        REPO_ROOT / "docs" / "architecture" / "requirements.toml",
        REPO_ROOT / "docs" / "architecture" / "capabilities.toml",
    )
    for doc_path in required_docs:
        assert doc_path.is_file(), f"Missing public doc: {doc_path}"

    scan_paths = [
        *required_docs,
        *sorted((REPO_ROOT / "docs").rglob("*.md")),
        *sorted((REPO_ROOT / "docs").rglob("*.toml")),
        *sorted((REPO_ROOT / "evals").rglob("*.py")),
        *sorted(PLUGINS_ROOT.glob("**/resources/docs/**/*.md")),
        *sorted((PRODUCT_ROOT / "data").rglob("*.md")),
    ]
    em_dash_hits: list[str] = []
    seen: set[Path] = set()
    for path in scan_paths:
        if path in seen:
            continue
        seen.add(path)
        body = _strip_fenced_code(path.read_text(encoding="utf-8"))
        if "\u2014" in body:
            em_dash_hits.append(path.relative_to(REPO_ROOT).as_posix())
    assert not em_dash_hits, f"Em-dash found in public docs/evals: {em_dash_hits}"


def _load_dual_graph() -> tuple[dict[str, object], dict[str, object]]:
    req_path = REPO_ROOT / "docs" / "architecture" / "requirements.toml"
    cap_path = REPO_ROOT / "docs" / "architecture" / "capabilities.toml"
    req_data = tomllib.loads(req_path.read_text(encoding="utf-8"))
    cap_data = tomllib.loads(cap_path.read_text(encoding="utf-8"))
    return req_data, cap_data


def test_dual_graph_every_plugin_maps_to_valid_requirement() -> None:
    req_data, cap_data = _load_dual_graph()
    requirements = req_data.get("requirements", {})
    anti_requirements = req_data.get("anti_requirements", {})
    capabilities = cap_data.get("capabilities", {})
    assert isinstance(requirements, dict) and requirements
    assert isinstance(anti_requirements, dict) and anti_requirements
    assert isinstance(capabilities, dict) and capabilities

    allowed_wiring = {
        "prod",
        "opt_in_prod",
        "eval_only",
        "test_fixture",
        "dead_scheduled_removal",
    }
    covered_packages: set[str] = set()
    for cap_id, meta in capabilities.items():
        pkg = meta["package"]
        covered_packages.add(pkg)
        wiring = meta["wiring"]
        assert wiring in allowed_wiring, f"{cap_id}: invalid wiring {wiring!r}"
        satisfies = meta.get("satisfies", [])
        if wiring in ("prod", "opt_in_prod"):
            assert satisfies, f"{cap_id}: active wiring requires non-empty satisfies"
        for req_id in satisfies:
            assert (
                req_id not in anti_requirements
            ), f"{cap_id} satisfies forbidden anti-requirement {req_id}"
            assert req_id in requirements, f"{cap_id} references unknown {req_id}"

    for toml_path in sorted(PLUGINS_ROOT.rglob("pyproject.toml")):
        pkg_dir = toml_path.parent
        if pkg_dir == PLUGINS_ROOT:
            continue
        rel = pkg_dir.relative_to(REPO_ROOT).as_posix()
        assert rel in covered_packages, f"Plugin {rel} missing from capabilities.toml"


def test_dual_graph_prod_wiring_matches_personal_assistant_composition() -> None:
    _, cap_data = _load_dual_graph()
    capabilities = cap_data["capabilities"]
    assert isinstance(capabilities, dict)

    profile = build_personal_assistant_profile(
        model=Provider(
            "serafima-model-openai-compat",
            "serafima_model_openai_compat.plugin:create",
            {},
        ),
        gitlab_config={"connection_dir_env": "SERAFIMA_GITLAB_CONN_DIR"},
        jira_config={"connection_dir_env": "SERAFIMA_JIRA_CONN_DIR"},
        confluence_config={"connection_dir_env": "SERAFIMA_CONFLUENCE_CONN_DIR"},
        voice_bridge_config={
            "ws_enabled": False,
            "connection_dir_env": "SERAFIMA_VOICE_CONN_DIR",
        },
        sentry_config={"connection_dir_env": "SERAFIMA_SENTRY_CONN_DIR"},
        mail_calendar_config={"connection_dir_env": "SERAFIMA_MAIL_CALENDAR_CONN_DIR"},
        telegram_config={"connection_dir_env": "SERAFIMA_TELEGRAM_CONN_DIR"},
        gateway_config={"server_id_env": "SERAFIMA_PERSONAL_SERVER_ID"},
        company_context_config={"knowledge_dir": "/tmp/knowledge"},
    )
    plugins = profile["plugins"]
    present_dists = {str(row["distribution"]) for row in plugins}
    dist_to_ids: dict[str, set[str]] = {}
    for row in plugins:
        dist_to_ids.setdefault(str(row["distribution"]), set()).add(str(row["id"]))

    failure_areas = profile["failure_areas"]
    areas = {area["area_id"]: area for area in failure_areas["areas"]}
    core_ids = set(areas["core"]["instance_ids"])

    for cap_id, meta in capabilities.items():
        if meta["wiring"] != "prod":
            continue
        dist = meta["distribution"]
        if dist and meta["package"].startswith("plugins/"):
            assert dist in present_dists, f"{cap_id} ({dist}) not wired in prod profile"
        if meta.get("connector"):
            inst_ids = dist_to_ids.get(dist, set())
            assert inst_ids, f"{cap_id} connector missing instance id"
            for inst_id in inst_ids:
                assert (
                    inst_id not in core_ids
                ), f"Connector {cap_id} ({inst_id}) leaked into core failure_area"
                assert inst_id in areas, f"Connector {cap_id} missing isolated area"

    declared_active_dists = {
        str(meta["distribution"])
        for meta in capabilities.values()
        if meta["wiring"] in ("prod", "opt_in_prod") and meta.get("distribution")
    }
    undocumented_dists = sorted(present_dists - declared_active_dists)
    assert not undocumented_dists, (
        "Production profile wires distributions not declared active in "
        f"capabilities.toml: {undocumented_dists}"
    )


def test_dual_graph_rule_domains_have_single_canonical_owner() -> None:
    _, cap_data = _load_dual_graph()
    capabilities = cap_data["capabilities"]
    assert isinstance(capabilities, dict)

    canonical_owners: dict[str, list[str]] = {}
    for cap_id, meta in capabilities.items():
        domain = meta.get("rule_domain")
        if not domain:
            continue
        if meta.get("canonical"):
            canonical_owners.setdefault(domain, []).append(cap_id)
        else:
            dup_target = meta.get("legacy_duplicate_of")
            wave = meta.get("remediation_wave")
            assert (
                dup_target in capabilities
            ), f"{cap_id}: non-canonical owner must set valid legacy_duplicate_of"
            assert wave, f"{cap_id}: non-canonical owner must set remediation_wave"

    duplicates = {k: v for k, v in canonical_owners.items() if len(v) > 1}
    assert not duplicates, f"Multiple canonical owners for rule_domain: {duplicates}"


def test_deploy_manifests_cover_entrypoint_imports_and_active_plugins() -> None:
    _, cap_data = _load_dual_graph()
    capabilities = cap_data["capabilities"]
    assert isinstance(capabilities, dict)

    entrypoint = PRODUCT_ROOT / "serve_personal_assistant.py"
    seen_files: set[Path] = set()
    queue: list[Path] = [entrypoint]
    local_modules: set[str] = set()
    while queue:
        current = queue.pop()
        if current in seen_files or not current.is_file():
            continue
        seen_files.add(current)
        tree = ast.parse(current.read_text(encoding="utf-8"), filename=str(current))
        for node in ast.walk(tree):
            modules: list[str] = []
            if isinstance(node, ast.ImportFrom) and node.module:
                modules.append(node.module)
            elif isinstance(node, ast.Import):
                modules.extend(alias.name for alias in node.names)
            for mod_name in modules:
                top = _top_module(mod_name)
                candidate = PRODUCT_ROOT / f"{top}.py"
                if candidate.is_file() and candidate != entrypoint:
                    local_modules.add(f"{top}.py")
                    queue.append(candidate)

    dockerfile = (REPO_ROOT / "Dockerfile").read_text(encoding="utf-8")
    deploy_pi = (PRODUCT_ROOT / "ops" / "deploy-personal-pi.sh").read_text(
        encoding="utf-8"
    )
    pi_plugins_match = re.search(
        r"PERSONAL_PLUGINS=\((.*?)\)", deploy_pi, flags=re.DOTALL
    )
    assert (
        pi_plugins_match is not None
    ), "PERSONAL_PLUGINS array missing in deploy script"
    pi_plugins_block = pi_plugins_match.group(1)

    for mod_file in sorted(local_modules):
        assert re.search(
            rf"^COPY\s+product/{re.escape(mod_file)}\s+",
            dockerfile,
            flags=re.MULTILINE,
        ), f"Dockerfile missing COPY product/{mod_file}"
        assert re.search(
            rf"\bproduct/{re.escape(mod_file)}\b", deploy_pi
        ), f"deploy-personal-pi.sh missing product/{mod_file}"

    for cap_id, meta in capabilities.items():
        if meta["wiring"] not in ("prod", "opt_in_prod"):
            continue
        pkg = str(meta["package"])
        if not pkg.startswith("plugins/"):
            continue
        plugin_name = pkg.removeprefix("plugins/")
        assert re.search(
            rf"(?:-e|--editable)\s+/app/plugins/{re.escape(plugin_name)}(?:\s|\\|$)",
            dockerfile,
        ), f"Dockerfile missing editable install for {cap_id} ({plugin_name})"
        assert re.search(
            rf'(?m)^\s*(?:")?{re.escape(plugin_name)}(?:")?\s*$',
            pi_plugins_block,
        ), f"deploy-personal-pi.sh PERSONAL_PLUGINS missing {cap_id} ({plugin_name})"
