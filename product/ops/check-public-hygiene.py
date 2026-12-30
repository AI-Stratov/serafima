#!/usr/bin/env python3
"""Public hygiene guard for the open Serafima monorepo.

Scans tracked/workspace files and git history (if .git exists) for internal
PyPI indices, personal tokens, private keys, and forbidden trailers. Optional
private organization rules may be loaded from SERAFIMA_PRIVATE_HYGIENE_RULES.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

SKIP_DIRS = frozenset(
    {
        ".git",
        ".venv",
        "node_modules",
        "target",
        "__pycache__",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".hypothesis",
        "dist",
    }
)

FORBIDDEN_SUFFIXES = frozenset({".key", ".pem"})

_GITLAB_PAT_PREFIX = "gl" + "pat-"
_PRIV_KEY_HEADER = "-----BEGIN "
_PRIV_KEY_TAIL = "PRIVATE KEY-----"
_CO_AUTHOR_PREFIX = "Co-Authored" + "-By:"

BASE_TEXT_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "internal_pypi",
        re.compile(
            r"\[\[tool\.poetry\.source\]\]|pypi-server\.|nexus\.[a-z0-9.-]+",
            re.IGNORECASE,
        ),
    ),
    ("gitlab_pat", re.compile(re.escape(_GITLAB_PAT_PREFIX), re.IGNORECASE)),
    (
        "private_key_block",
        re.compile(
            re.escape(_PRIV_KEY_HEADER) + r"[A-Z0-9 ]*" + re.escape(_PRIV_KEY_TAIL)
        ),
    ),
)


def load_private_rules() -> tuple[tuple[str, re.Pattern[str]], ...]:
    rules_path_raw = os.environ.get("SERAFIMA_PRIVATE_HYGIENE_RULES", "").strip()
    if not rules_path_raw:
        return ()
    rules_path = Path(rules_path_raw)
    if not rules_path.is_file():
        raise RuntimeError(
            f"SERAFIMA_PRIVATE_HYGIENE_RULES points to missing file: {rules_path}"
        )
    data = json.loads(rules_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("rules"), list):
        raise RuntimeError(
            f"SERAFIMA_PRIVATE_HYGIENE_RULES must be a JSON object with a 'rules' list: {rules_path}"
        )
    compiled: list[tuple[str, re.Pattern[str]]] = []
    for idx, item in enumerate(data["rules"]):
        if not isinstance(item, dict):
            raise RuntimeError(f"Invalid rule entry #{idx} in {rules_path}")
        name = item.get("name")
        pattern = item.get("pattern")
        if not (
            isinstance(name, str) and name and isinstance(pattern, str) and pattern
        ):
            raise RuntimeError(
                f"Rule entry #{idx} in {rules_path} requires non-empty 'name' and 'pattern'"
            )
        compiled.append((name, re.compile(pattern, re.IGNORECASE)))
    return tuple(compiled)


def _should_skip(path: Path) -> bool:
    return any(part in SKIP_DIRS for part in path.parts)


def scan_files(
    root: Path, text_rules: tuple[tuple[str, re.Pattern[str]], ...]
) -> list[str]:
    findings: list[str] = []
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root)
        if _should_skip(rel) or not path.is_file() or path.is_symlink():
            continue
        if path.suffix.lower() in FORBIDDEN_SUFFIXES:
            findings.append(f"{rel}: forbidden key/certificate file extension")
            continue
        try:
            content = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for lineno, line in enumerate(content.splitlines(), 1):
            for rule_name, pattern in text_rules:
                match = pattern.search(line)
                if match:
                    findings.append(
                        f"{rel}:{lineno}: [{rule_name}] matched {match.group(0)!r}"
                    )
    return findings


def scan_git_history(
    root: Path, git_rules: tuple[tuple[str, re.Pattern[str]], ...]
) -> list[str]:
    if not (root / ".git").exists():
        return []
    proc = subprocess.run(
        [
            "git",
            "-C",
            str(root),
            "log",
            "--all",
            "--format=SERAFIMA-COMMIT:%H%n%an <%ae>%n%cn <%ce>%n%B%n---END-COMMIT---",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"git log failed with exit code {proc.returncode}")
    findings: list[str] = []
    current_commit = "unknown"
    for line in proc.stdout.splitlines():
        if line.startswith("SERAFIMA-COMMIT:"):
            current_commit = line.removeprefix("SERAFIMA-COMMIT:")[:12]
            continue
        for rule_name, pattern in git_rules:
            match = pattern.search(line)
            if match:
                findings.append(
                    f"git:{current_commit}: [{rule_name}] matched {match.group(0)!r}"
                )
    return findings


def main() -> int:
    try:
        text_rules = (*BASE_TEXT_RULES, *load_private_rules())
        git_rules = (
            *text_rules,
            ("co_authored_by", re.compile(re.escape(_CO_AUTHOR_PREFIX), re.IGNORECASE)),
        )
        findings = [*scan_files(ROOT, text_rules), *scan_git_history(ROOT, git_rules)]
    except (RuntimeError, ValueError, OSError, re.error) as exc:
        print(f"Public hygiene check ERROR: {exc}", file=sys.stderr)
        return 2
    if findings:
        print("Public hygiene check FAILED:", file=sys.stderr)
        for item in findings:
            print(f"  - {item}", file=sys.stderr)
        return 1
    print(f"Public hygiene check PASSED ({ROOT})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
