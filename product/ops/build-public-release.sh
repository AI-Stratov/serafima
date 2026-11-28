#!/usr/bin/env bash
set -euo pipefail

SCRIPT_REALPATH="$(readlink -f "${BASH_SOURCE[0]}" 2>/dev/null || python3 -c 'import os,sys; print(os.path.realpath(sys.argv[1]))' "${BASH_SOURCE[0]}")"
ROOT="$(cd "$(dirname "${SCRIPT_REALPATH}")/../.." && pwd)"
TARGET="${1:-}"
VERIFY=0

if [[ -z "${TARGET}" || "${TARGET}" == -* ]]; then
  echo "Использование: $0 <target_dir> [--verify]" >&2
  exit 2
fi
if [[ "${2:-}" == "--verify" ]]; then
  VERIFY=1
elif [[ -n "${2:-}" ]]; then
  echo "Неизвестный аргумент: ${2}" >&2
  exit 2
fi

TARGET="$("${ROOT}/product/.venv/bin/python" - "${ROOT}" "${TARGET}" <<'PY'
import pathlib, sys

root = pathlib.Path(sys.argv[1]).resolve()
target = pathlib.Path(sys.argv[2]).resolve()
if target == pathlib.Path("/") or target == root or root.is_relative_to(target) or target.is_relative_to(root):
    raise SystemExit(f"Недопустимый каталог экспорта: {target}")
print(target)
PY
)"

CORE_PLUGINS=(
  agent-basic
  tools-router
  ui-catalog
  memory-ledger
  memory-engine-fts
  company-context
  suggestions
  procedures
  bridge-stackchan
  examples/formatter
)

RSYNC_EXCLUDES=(
  --exclude '.git' --exclude '.venv' --exclude '__pycache__' --exclude '*.pyc'
  --exclude '.pytest_cache' --exclude '.mypy_cache' --exclude '.hypothesis'
  --exclude 'poetry.lock' --exclude '*.key' --exclude '*.pem' --exclude '*.crt'
  --exclude '*.sqlite3' --exclude '*.db' --exclude '.env' --exclude '.env.*'
  --exclude '.DS_Store' --exclude 'node_modules'
)

rm -rf "${TARGET}"
mkdir -p "${TARGET}/platform" "${TARGET}/plugins/examples"

rsync -a "${RSYNC_EXCLUDES[@]}" \
  "${ROOT}/platform/host" "${ROOT}/platform/sdk" "${TARGET}/platform/"

for pkg in "${CORE_PLUGINS[@]}"; do
  dest_parent="$(dirname "${TARGET}/plugins/${pkg}")"
  mkdir -p "${dest_parent}"
  rsync -a "${RSYNC_EXCLUDES[@]}" "${ROOT}/plugins/${pkg}" "${dest_parent}/"
done

"${ROOT}/product/.venv/bin/python" - "${TARGET}" "${CORE_PLUGINS[@]}" <<'PY'
import pathlib
import re
import sys
import tomllib

target = pathlib.Path(sys.argv[1])
core_plugins = sys.argv[2:]

for path in list(target.rglob("pyproject.toml")) + list(target.rglob("package.json")):
    text = path.read_text(encoding="utf-8")
    text = re.sub(r"\[\[tool\.poetry\.source\]\].*?(?=\n\[|\Z)", "", text, flags=re.DOTALL)
    text = text.replace("Андрей Истратов", "Serafima maintainers")
    text = text.replace("Andrey Istratov", "Serafima maintainers")
    text = text.replace(
        r"\u0410\u043d\u0434\u0440\u0435\u0439 \u0418\u0441\u0442\u0440\u0430\u0442\u043e\u0432",
        "Serafima maintainers",
    )
    text = re.sub(r"a\.istratov@[^\s\"']+", "maintainers@example.org", text)
            path.write_text(text.strip() + "\n", encoding="utf-8")

fmt_toml = target / "plugins" / "examples" / "formatter" / "pyproject.toml"
fmt_data = tomllib.loads(fmt_toml.read_text(encoding="utf-8"))
deps = fmt_data.get("project", {}).get("dependencies", [])
assert any(d.startswith("serafima-plugin-api") for d in deps), f"formatter missing api dep: {deps}"
assert any(d.startswith("serafima-plugin-sdk") for d in deps), f"formatter missing sdk dep: {deps}"

editable_lines_readme = " \\\n".join(
    [
        "  --editable ./platform/sdk/packages/plugin-api",
        "  --editable ./platform/sdk/packages/plugin-sdk",
        *[f"  --editable ./plugins/{pkg}" for pkg in core_plugins],
    ]
)
editable_lines_ci = " \\\n".join(
    [
        "            --editable ./platform/sdk/packages/plugin-api",
        "            --editable ./platform/sdk/packages/plugin-sdk",
        *[f"            --editable ./plugins/{pkg}" for pkg in core_plugins],
    ]
)
pytest_plugin_lines_ci = " \\\n".join(
    f"                 plugins/{pkg}/tests" for pkg in core_plugins
)

(target / "LICENSE").write_text(
    """MIT License

Copyright (c) 2026 Serafima Contributors

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
""",
    encoding="utf-8",
)

(target / "ARCHITECTURE.md").write_text(
    """# Архитектура ядра Серафимы

- `platform/sdk`: контракты (`serafima-plugin-api`) и вспомогательная обвязка (`serafima-plugin-sdk`).
- `platform/host`: локальный Host, проверка профиля композиции, изоляция вызовов и управление жизненным циклом плагинов.
- `plugins/memory-ledger`: канонический append-only журнал памяти (SQLite WAL).
- `plugins/memory-engine-fts`: детерминированный движок памяти A (SQLite FTS5 + сущности + правила) с полным replay.
- `plugins/company-context`: резолв правил владельца и базы знаний в markdown.
- `plugins/suggestions`: лента карточек, порог тишины и журнал фидбека.
- `plugins/procedures`: переиспользуемые процедуры/навыки (skills).
- `plugins/agent-basic`: базовый цикл модели и инструментов с учётом доступности.
- `plugins/tools-router`, `plugins/ui-catalog`: маршрутизация инструментов и декларативный каталог UI.
- `plugins/bridge-stackchan`: голосовой вход и WebSocket-мост для устройства.
- `plugins/examples/formatter`: минимальный пример плагина на SDK.
""",
    encoding="utf-8",
)

(target / "README.md").write_text(
    f"""# Serafima Core

Нейтральный открытый срез платформы Серафима: локальный Host, SDK плагинов, контекст правил, лента саджешенов, процедуры и пример плагина.

## Быстрый старт (Python 3.13)

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install poetry-core -r requirements.txt
pip install --no-deps --no-build-isolation \\
{editable_lines_readme}
python demo.py
```

См. также [ARCHITECTURE.md](ARCHITECTURE.md) и [LICENSE](LICENSE).
""",
    encoding="utf-8",
)

(target / "requirements.txt").write_text(
    """pydantic==2.12.5
httpx==0.28.1
wsproto==1.2.0
""",
    encoding="utf-8",
)

gh_dir = target / ".github" / "workflows"
gh_dir.mkdir(parents=True, exist_ok=True)
(gh_dir / "ci.yml").write_text(
    f"""name: Serafima Core CI

on:
  push:
    branches: [main]
  pull_request:

jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.13"
      - name: Install dependencies and core packages
        run: |
          python -m pip install --upgrade pip
          pip install pytest pytest-asyncio poetry-core -r requirements.txt
          pip install --no-deps --no-build-isolation \\
{editable_lines_ci}
      - name: Run demo scenario
        run: python demo.py
      - name: Run platform and plugin tests
        run: |
          pytest platform/sdk/packages/plugin-api/tests
          pytest platform/sdk/packages/plugin-sdk/tests
          pytest -c platform/host/pytest.ini -o addopts="" platform/host/tests/unit/runtime \\
            --ignore=platform/host/tests/unit/runtime/test_cli.py \\
            --ignore=platform/host/tests/unit/runtime/test_startup_ownership.py
          pytest \\
{pytest_plugin_lines_ci}
""",
    encoding="utf-8",
)

(target / "demo.py").write_text(
    """\"\"\"Minimal neutral runnable scenario for Serafima core plugins.\"\"\"

from __future__ import annotations

import asyncio
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
HOST_BACKEND = ROOT / "platform" / "host" / "src" / "backend"
if str(HOST_BACKEND) not in sys.path:
    sys.path.insert(0, str(HOST_BACKEND))

from infrastructure.container.runtime import Runtime  # noqa: E402
from infrastructure.runtime.profile import build_profile  # noqa: E402


async def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        data_dir = Path(tmp) / "host-data"
        knowledge = Path(tmp) / "knowledge"
        (knowledge / "company").mkdir(parents=True)
        (knowledge / "company" / "rules.md").write_text(
            "Всегда подтверждай изменения тестами.", encoding="utf-8"
        )
        raw_profile = {
            "profile_version": 1,
            "host": {"grace_seconds": 30, "cancel_seconds": 5, "close_seconds": 5},
            "entry_plugin": None,
            "entry_contract": None,
            "plugins": [
                {
                    "id": "procedures",
                    "distribution": "serafima-procedures",
                    "factory": "serafima_procedures.plugin:create_assistant",
                    "config": {},
                    "bindings": {},
                },
                {
                    "id": "company_context",
                    "distribution": "serafima-company-context",
                    "factory": "serafima_company_context.plugin:create_with_procedures",
                    "config": {"knowledge_dir": str(knowledge)},
                    "bindings": {"procedures_skills": "procedures"},
                },
                {
                    "id": "suggestions",
                    "distribution": "serafima-suggestions",
                    "factory": "serafima_suggestions.plugin:create_with_context_rules",
                    "config": {},
                    "bindings": {"company_context_upsert": "company_context"},
                },
            ],
        }
        profile = build_profile(raw_profile)
        runtime = Runtime(profile=profile, data_dir=data_dir)
        await runtime.start()
        try:
            _, _, pub, err = await runtime.invoke_root(
                "suggestions",
                "suggestions.publish.v1",
                {
                    "dedupe_key": "demo:1",
                    "revision_key": "rev-1",
                    "source_kind": "demo",
                    "urgency": "normal",
                    "title": "Проверить демо",
                    "summary": "Карточка создана внутри локального Host.",
                    "why_now": "Запуск demo.py",
                },
            )
            assert err is None, err
            _, _, feed, err2 = await runtime.invoke_root(
                "suggestions", "suggestions.feed.v1", {"limit": 5}
            )
            assert err2 is None, err2
            _, _, ctx, err3 = await runtime.invoke_root(
                "company_context",
                "assistant.context.collect.v1",
                {
                    "conversation_ref": {
                        "provider_instance_id": "demo",
                        "conversation_id": "default",
                    },
                    "turn_id": "t-1",
                    "query": "Покажи правила и процедуры",
                    "max_chars": 4000,
                },
            )
            assert err3 is None, err3
            print(
                f"Demo OK: presence={feed['presence_state']} "
                f"cards={len(feed['cards'])} blocks={len(ctx['blocks'])}"
            )
        finally:
            await runtime.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
""",
    encoding="utf-8",
)

forbidden = re.compile(
    r"nexus\.|serafima-work|serafima-workspace"
    r"|192\.168\."
    r"|(?<![\d.])10\.\d{1,3}\.\d{1,3}\.\d{1,3}(?![\d.])"
    r"|(?<![\d.])172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}(?![\d.])"
    r"|Истратов|Istratov|\\u0418\\u0441\\u0442\\u0440\\u0430\\u0442\\u043e\\u0432",
    re.IGNORECASE,
)
leaks: list[str] = []
for p in target.rglob("*"):
    if not p.is_file():
        continue
    if p.suffix == ".key":
        leaks.append(f"forbidden key file: {p}")
        continue
    try:
        content = p.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        continue
    if forbidden.search(content):
        leaks.append(f"forbidden corporate ref in {p}")
assert not leaks, "Corporate leak check failed:\n" + "\n".join(leaks)
print(f"Public release export clean at {target}")
PY

if [[ "${VERIFY}" -eq 1 ]]; then
  VENV_TMP="/tmp/serafima-public-venv-$$"
  WHEEL_TMP="/tmp/serafima-public-wheels-$$"
  CACHE_WHEEL_TMP="/tmp/serafima-public-cache-wheels-$$"
  trap 'rm -rf "${VENV_TMP}" "${WHEEL_TMP}" "${CACHE_WHEEL_TMP}"' EXIT
  mkdir -p "${WHEEL_TMP}" "${CACHE_WHEEL_TMP}"
  PY_BIN="$("${ROOT}/product/.venv/bin/python" -c 'import sys; print(sys.executable)')"
  if command -v python3.13 >/dev/null 2>&1; then
    PY_BIN="$(command -v python3.13)"
  fi
  if command -v uv >/dev/null 2>&1; then
    uv venv --seed "${VENV_TMP}" --python "${PY_BIN}" >/dev/null
    if ! uv pip install --offline --python "${VENV_TMP}/bin/python" -r "${TARGET}/requirements.txt" pytest==8.3.5 pytest-asyncio==0.26.0 poetry-core >/dev/null 2>&1; then
      "${PY_BIN}" - "${CACHE_WHEEL_TMP}" <<'PY'
import pathlib, sys, zipfile

out = pathlib.Path(sys.argv[1])
uv_cache = pathlib.Path.home() / ".cache" / "uv" / "wheels-v5"
wanted = {
    "pydantic", "pydantic-core", "annotated-types", "typing-extensions", "typing-inspection",
    "httpx", "httpcore", "h11", "anyio", "idna", "certifi",
    "wsproto",
    "pytest", "iniconfig", "packaging", "pluggy", "pygments",
    "pytest-asyncio",
    "poetry-core",
}
for pkg in wanted:
    for base in [uv_cache / "pypi" / pkg, *uv_cache.glob(f"index/*/{pkg}")]:
        if not base.is_dir():
            continue
        for entry in base.iterdir():
            if not entry.is_dir():
                continue
            whl = out / f"{pkg.replace('-', '_')}-{entry.name}.whl"
            if whl.exists():
                continue
            with zipfile.ZipFile(whl, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                for f in entry.rglob("*"):
                    if f.is_file():
                        zf.write(f, f.relative_to(entry))
PY
      uv pip install --offline --no-index --find-links "${CACHE_WHEEL_TMP}" \
        --python "${VENV_TMP}/bin/python" \
        -r "${TARGET}/requirements.txt" pytest==8.3.5 pytest-asyncio==0.26.0 poetry-core >/dev/null
    fi
  else
    "${PY_BIN}" -m venv "${VENV_TMP}"
    "${VENV_TMP}/bin/pip" install --quiet -r "${TARGET}/requirements.txt" pytest==8.3.5 pytest-asyncio==0.26.0 poetry-core
  fi

  EDITABLE_PKGS=(
    "${TARGET}/platform/sdk/packages/plugin-api"
    "${TARGET}/platform/sdk/packages/plugin-sdk"
    "${CORE_PLUGINS[@]/#/${TARGET}/plugins/}"
  )
  for pkg_dir in "${EDITABLE_PKGS[@]}"; do
    if command -v uv >/dev/null 2>&1; then
      uv build --wheel --offline --no-build-isolation --python "${VENV_TMP}/bin/python" --out-dir "${WHEEL_TMP}" "${pkg_dir}" >/dev/null
    else
      "${VENV_TMP}/bin/python" -m pip wheel --no-deps --no-build-isolation --wheel-dir "${WHEEL_TMP}" "${pkg_dir}" >/dev/null
    fi
  done
  if command -v uv >/dev/null 2>&1; then
    uv pip install --python "${VENV_TMP}/bin/python" --offline --no-deps --no-build-isolation "${EDITABLE_PKGS[@]/#/--editable=}" >/dev/null
  else
    PIP_EDITABLE_ARGS=()
    for pkg_dir in "${EDITABLE_PKGS[@]}"; do
      PIP_EDITABLE_ARGS+=(--editable "${pkg_dir}")
    done
    "${VENV_TMP}/bin/python" -m pip install --no-deps --no-build-isolation "${PIP_EDITABLE_ARGS[@]}" >/dev/null
  fi
  "${VENV_TMP}/bin/python" -c "from serafima_example_formatter.plugin import create; assert callable(create)"
  (cd "${TARGET}" && "${VENV_TMP}/bin/python" demo.py)
  (cd "${TARGET}/platform/sdk/packages/plugin-api" && "${VENV_TMP}/bin/python" -m pytest tests)
  (cd "${TARGET}/platform/sdk/packages/plugin-sdk" && "${VENV_TMP}/bin/python" -m pytest tests)
  (cd "${TARGET}/platform/host" && "${VENV_TMP}/bin/python" -m pytest -o addopts="" tests/unit/runtime --ignore=tests/unit/runtime/test_cli.py --ignore=tests/unit/runtime/test_startup_ownership.py)
  for plugin_name in "${CORE_PLUGINS[@]}"; do
    (cd "${TARGET}/plugins/${plugin_name}" && "${VENV_TMP}/bin/python" -m pytest tests)
  done
  echo "Public release verification passed"
fi
