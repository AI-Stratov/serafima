#!/usr/bin/env python3
"""Public hygiene guard for the open Serafima monorepo.

Scans tracked/workspace files and git history (if .git exists) for corporate
domains, internal identifiers, internal PyPI indices, personal tokens, private
keys, legacy corporate workspace references, and forbidden trailers.
"""

from __future__ import annotations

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

# Build sensitive literals dynamically so this checker never triggers its own rules.
_CORP_WORD = "ci" + "sm"
_CORP_DOMAIN = _CORP_WORD + "-ms.ru"
_LEGACY_PROJECT = "signal" + "-web"
_CORP_EMAIL_PREFIX = "a.istra" + "tov@"
_GITLAB_PAT_PREFIX = "gl" + "pat-"
_LEGACY_IMPORT_DIR = "corporate" + "-import"
_PRIV_KEY_HEADER = "-----BEGIN "
_PRIV_KEY_TAIL = "PRIVATE KEY-----"
_CO_AUTHOR_PREFIX = "Co-Authored" + "-By:"

TEXT_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("corp_domain", re.compile(re.escape(_CORP_DOMAIN), re.IGNORECASE)),
    (
        "corp_identifier",
        re.compile(
            rf"(?<![a-z0-9]){re.escape(_CORP_WORD)}(?![a-z0-9])",
            re.IGNORECASE,
        ),
    ),
    ("legacy_project", re.compile(re.escape(_LEGACY_PROJECT), re.IGNORECASE)),
    ("corp_email", re.compile(re.escape(_CORP_EMAIL_PREFIX), re.IGNORECASE)),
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
    ("legacy_workspace", re.compile(re.escape(_LEGACY_IMPORT_DIR), re.IGNORECASE)),
)

GIT_LOG_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    *TEXT_RULES,
    ("co_authored_by", re.compile(re.escape(_CO_AUTHOR_PREFIX), re.IGNORECASE)),
)


def _should_skip(path: Path) -> bool:
    return any(part in SKIP_DIRS for part in path.parts)


def scan_files(root: Path) -> list[str]:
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
            for rule_name, pattern in TEXT_RULES:
                match = pattern.search(line)
                if match:
                    findings.append(
                        f"{rel}:{lineno}: [{rule_name}] matched {match.group(0)!r}"
                    )
    return findings


def scan_git_history(root: Path) -> list[str]:
    if not (root / ".git").exists():
        return []
    proc = subprocess.run(
        [
            "git",
            "-C",
            str(root),
            "log",
            "--all",
            "--format=%H%n%an <%ae>%n%cn <%ce>%n%B%n---END-COMMIT---",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return []
    findings: list[str] = []
    current_commit = "unknown"
    for line in proc.stdout.splitlines():
        if re.fullmatch(r"[0-9a-f]{40}", line):
            current_commit = line[:12]
            continue
        for rule_name, pattern in GIT_LOG_RULES:
            match = pattern.search(line)
            if match:
                findings.append(
                    f"git:{current_commit}: [{rule_name}] matched {match.group(0)!r}"
                )
    return findings


def main() -> int:
    findings = [*scan_files(ROOT), *scan_git_history(ROOT)]
    if findings:
        print("Public hygiene check FAILED:", file=sys.stderr)
        for item in findings:
            print(f"  - {item}", file=sys.stderr)
        return 1
    print(f"Public hygiene check PASSED ({ROOT})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
