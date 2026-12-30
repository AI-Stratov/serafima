#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="${ROOT}/product/.venv/bin/python"
if [[ ! -x "${PY}" && -x "${ROOT}/product/.venv/Scripts/python.exe" ]]; then
  PY="${ROOT}/product/.venv/Scripts/python.exe"
fi

if [[ ! -x "${PY}" ]]; then
  echo "Не найден ${PY}" >&2
  exit 1
fi

cd "${ROOT}"
exec "${PY}" -m evals.run_all "$@"
