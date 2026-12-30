#!/usr/bin/env bash
set -euo pipefail

export PATH="/opt/homebrew/bin:/usr/local/bin:${PATH}"

SCRIPT_REALPATH="$(readlink -f "${BASH_SOURCE[0]}" 2>/dev/null || python3 -c 'import os,sys; print(os.path.realpath(sys.argv[1]))' "${BASH_SOURCE[0]}")"
ROOT="$(cd "$(dirname "${SCRIPT_REALPATH}")/../.." && pwd)"
PY="${ROOT}/product/.venv/bin/python"
if [[ ! -x "${PY}" && -x "${ROOT}/product/.venv/Scripts/python.exe" ]]; then
  PY="${ROOT}/product/.venv/Scripts/python.exe"
fi
if [[ -d /opt/homebrew/bin ]]; then
  export PATH="/opt/homebrew/bin:/opt/homebrew/opt/rustup/bin:${PATH}"
fi

if [[ ! -x "${PY}" ]]; then
  echo "Не найден ${PY}" >&2
  exit 1
fi

MODE="full"
PKG_TARGET=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --invariants)
      MODE="invariants"
      shift
      ;;
    --fast)
      MODE="fast"
      shift
      ;;
    --pkg)
      MODE="pkg"
      PKG_TARGET="${2:-}"
      if [[ -z "${PKG_TARGET}" ]]; then
        echo "Использование: $0 --pkg <name>" >&2
        exit 2
      fi
      shift 2
      ;;
    *)
      echo "Неизвестный аргумент: $1" >&2
      exit 2
      ;;
  esac
done

find_tool() {
  local name="$1"
  if [[ "${name}" == "black" ]]; then
    local cand repo_dir
    for cand in "${HOME}/.cache/pre-commit"/repo*/py_env-*/bin/black; do
      [[ -x "${cand}" ]] || continue
      repo_dir="$(dirname "$(dirname "$(dirname "${cand}")")")"
      if "${cand}" --version 2>/dev/null | grep -q "24\.4\.2"; then
        echo "${cand}"
        return 0
      fi
      if head -n 10 "${repo_dir}/CHANGES.md" 2>/dev/null | grep -q "## 24\.4\.2"; then
        echo "${cand}"
        return 0
      fi
    done
  fi
  if [[ -x "${ROOT}/product/.venv/bin/${name}" ]]; then
    echo "${ROOT}/product/.venv/bin/${name}"
    return 0
  fi
  local cached
  cached="$(find "${HOME}/.cache/pre-commit" -maxdepth 4 -type f -name "${name}" 2>/dev/null | head -n 1 || true)"
  if [[ -n "${cached}" && -x "${cached}" ]]; then
    echo "${cached}"
    return 0
  fi
  if command -v "${name}" >/dev/null 2>&1; then
    command -v "${name}"
    return 0
  fi
  return 1
}

require_tool() {
  local name="$1"
  local found=""
  if found="$(find_tool "${name}")"; then
    echo "${found}"
    return 0
  fi
  echo "ОШИБКА: ${name} не найден (fail-closed проверка)" >&2
  return 1
}

resolve_flake8() {
  if FLAKE8_BIN="$(find_tool pflake8)"; then
    echo "${FLAKE8_BIN}|pyproject"
    return 0
  fi
  if FLAKE8_BIN="$(find_tool flake8)"; then
    if [[ -f "${ROOT}/plugins/.flake8" ]]; then
      echo "${FLAKE8_BIN}|dotfile"
    else
      echo "${FLAKE8_BIN}|inline"
    fi
    return 0
  fi
  echo "ОШИБКА: flake8/pflake8 не найден (fail-closed проверка)" >&2
  return 1
}

run_flake8() {
  local spec="$1"
  shift
  local bin="${spec%%|*}"
  local kind="${spec#*|}"
  case "${kind}" in
    pyproject) "${bin}" --config pyproject.toml "$@" ;;
    dotfile) "${bin}" --config .flake8 "$@" ;;
    inline) "${bin}" --max-line-length=140 --extend-ignore=E203,W503,E402,B903 "$@" ;;
  esac
}

SDK_SRCS=(
  platform/sdk/packages/plugin-sdk/src/serafima_plugin_sdk/contracts/_primitives.py
  platform/sdk/packages/plugin-sdk/src/serafima_plugin_sdk/contracts/action_gate.py
  platform/sdk/packages/plugin-sdk/src/serafima_plugin_sdk/contracts/memory.py
  platform/sdk/packages/plugin-sdk/src/serafima_plugin_sdk/contracts/schemas.py
  platform/sdk/packages/plugin-sdk/src/serafima_plugin_sdk/clients/memory.py
  platform/sdk/packages/plugin-sdk/src/serafima_plugin_sdk/action_gate.py
  platform/sdk/packages/plugin-sdk/src/serafima_plugin_sdk/bindings.py
  platform/sdk/packages/plugin-sdk/src/serafima_plugin_sdk/citations.py
  platform/sdk/packages/plugin-sdk/src/serafima_plugin_sdk/connection_store.py
  platform/sdk/packages/plugin-sdk/src/serafima_plugin_sdk/credential_v2.py
  platform/sdk/packages/plugin-sdk/src/serafima_plugin_sdk/file_lock.py
  platform/sdk/packages/plugin-sdk/src/serafima_plugin_sdk/fs_security.py
  platform/sdk/packages/plugin-sdk/src/serafima_plugin_sdk/sqlite_store.py
  platform/sdk/packages/plugin-sdk/src/serafima_plugin_sdk/http_pool.py
  platform/sdk/packages/plugin-sdk/src/serafima_plugin_sdk/tools_provider.py
  platform/sdk/packages/plugin-sdk/src/serafima_plugin_sdk/skills.py
)

SDK_TESTS=(
  platform/sdk/packages/plugin-sdk/tests/test_action_gate.py
  platform/sdk/packages/plugin-sdk/tests/test_citations.py
  platform/sdk/packages/plugin-sdk/tests/test_connection_store.py
  platform/sdk/packages/plugin-sdk/tests/test_cross_platform_fs.py
  platform/sdk/packages/plugin-sdk/tests/test_harness.py
  platform/sdk/packages/plugin-sdk/tests/test_memory_contracts.py
  platform/sdk/packages/plugin-sdk/tests/test_pydantic_contracts.py
  platform/sdk/packages/plugin-sdk/tests/test_round3_sdk.py
)

FULL_PLUGIN_PACKAGES=(
  memory-ledger
  memory-engine-fts
  company-context
  suggestions
  bridge-stackchan
  integration-confluence
  integration-jira
  integration-sentry
  integration-mail-calendar
  integration-telegram
  agent-basic
  agent-langgraph
  tools-router
  ui-catalog
  model-openai-compat
  examples/formatter
)

PARTIAL_PLUGIN_SRCS=(
  integration-gitlab/src/serafima_gitlab/connection.py
  integration-gitlab/src/serafima_gitlab/plugin.py
  integration-gitlab/src/serafima_gitlab/managed.py
  integration-gitlab/src/serafima_gitlab/watcher.py
  integration-gitlab/src/serafima_gitlab/watch_store.py
  integration-gitlab/src/serafima_gitlab/watch_contracts.py
  integration-gitlab/src/serafima_gitlab/watch_reader.py
  integration-gitlab/src/serafima_gitlab/watch_baseline.py
  integration-gitlab/src/serafima_gitlab/watch_publication.py
  integration-gitlab/src/serafima_gitlab/application/review.py
  integration-gitlab/src/serafima_gitlab/application/snapshot.py
  integration-gitlab/src/serafima_gitlab/domain/models.py
  integration-gitlab/src/serafima_gitlab/infrastructure/dto.py
  integration-gitlab/src/serafima_gitlab/infrastructure/http.py
  integration-gitlab/src/serafima_gitlab/infrastructure/reader.py
  client-gateway/src/serafima_client_gateway/assistant_gateway.py
  client-gateway/src/serafima_client_gateway/credential_v2.py
  client-gateway/src/serafima_client_gateway/ui_wire.py
  client-gateway/src/serafima_client_gateway/ui_server.py
  client-gateway/src/serafima_client_gateway/config.py
  assistant/src/serafima_assistant/plugin.py
  assistant/src/serafima_assistant/store.py
)

PRODUCT_SRCS=(
  composition/_types.py
  composition/personal_assistant.py
  serve_personal_assistant.py
  settings.py
  ops/_demo_transport.py
  ops/check-public-hygiene.py
  ops/run-personal-assistant-demo.py
)

PRODUCT_TESTS=(
  tests/pa_ws_helpers.py
  tests/sc_common.py
  tests/text_common.py
  tests/test_architecture_invariants.py
  tests/test_chaos_proxy.py
  tests/test_settings.py
  tests/test_personal_assistant_composition.py
  tests/test_personal_assistant_wss.py
  tests/test_personal_assistant_jira_wss.py
  tests/test_personal_assistant_e2e_v2.py
  tests/test_personal_assistant_memory.py
  tests/test_personal_assistant_work_sources_wss.py
  tests/test_personal_connector_discovery.py
  tests/test_upgrade_connections.py
)

if [[ "${MODE}" == "invariants" ]]; then
  echo "=== Гигиена и архитектурные инварианты ==="
  "${PY}" "${ROOT}/product/ops/check-public-hygiene.py"
  (cd "${ROOT}/product" && "${PY}" -m pytest tests/test_architecture_invariants.py)
  exit 0
fi

if [[ "${MODE}" == "fast" ]]; then
  echo "=== Быстрая L0-проверка (гигиена, инварианты, SDK, evals) ==="
  "${PY}" "${ROOT}/product/ops/check-public-hygiene.py"
  (cd "${ROOT}/product" && "${PY}" -m pytest tests/test_architecture_invariants.py tests/test_chaos_proxy.py)
  "${PY}" -m pytest "${SDK_TESTS[@]/#/${ROOT}/}"
  bash "${ROOT}/scripts/run-evals.sh"
  echo "=== fast-check завершён успешно ==="
  exit 0
fi

if [[ "${MODE}" == "pkg" ]]; then
  MYPY="$(require_tool mypy)"
  FLAKE8_SPEC="$(resolve_flake8)"
  echo "=== Прицельная проверка пакета: ${PKG_TARGET} ==="
  if [[ -d "${ROOT}/plugins/${PKG_TARGET}" ]]; then
    (cd "${ROOT}/plugins/${PKG_TARGET}" && "${PY}" -m pytest tests)
    (cd "${ROOT}/plugins" && "${MYPY}" --config-file pyproject.toml "${PKG_TARGET}/src")
    (cd "${ROOT}/plugins" && run_flake8 "${FLAKE8_SPEC}" "${PKG_TARGET}/src")
  elif [[ "${PKG_TARGET}" == "platform/sdk" ]]; then
    "${PY}" -m pytest "${SDK_TESTS[@]/#/${ROOT}/}"
    (cd "${ROOT}" && "${MYPY}" --config-file platform/sdk/pyproject.toml "${SDK_SRCS[@]}")
    (cd "${ROOT}/platform/sdk" && run_flake8 "${FLAKE8_SPEC}" packages/plugin-sdk/src)
  elif [[ "${PKG_TARGET}" == "platform/host" ]]; then
    (cd "${ROOT}/platform/host" && "${PY}" -m pytest -o addopts="" tests/unit/runtime)
  elif [[ "${PKG_TARGET}" == "product" ]]; then
    (cd "${ROOT}/product" && "${PY}" -m pytest tests/test_architecture_invariants.py tests/test_chaos_proxy.py tests/test_settings.py tests/test_personal_assistant_composition.py)
    (cd "${ROOT}/product" && "${MYPY}" --config-file pyproject.toml "${PRODUCT_SRCS[@]}")
    (cd "${ROOT}/product" && run_flake8 "${FLAKE8_SPEC}" "${PRODUCT_SRCS[@]}")
  else
    echo "ОШИБКА: неизвестный пакет '${PKG_TARGET}' (ожидается имя из plugins/, platform/sdk, platform/host или product)" >&2
    exit 1
  fi
  echo "=== Проверка ${PKG_TARGET} завершена успешно ==="
  exit 0
fi

echo "=== 0. Проверка публичной гигиены монорепо ==="
"${PY}" "${ROOT}/product/ops/check-public-hygiene.py"

echo "=== 1. Тесты SDK и плагинов personal-assistant ==="
"${PY}" -m pytest "${SDK_TESTS[@]/#/${ROOT}/}"
for pkg in "${FULL_PLUGIN_PACKAGES[@]}"; do
  (cd "${ROOT}/plugins/${pkg}" && "${PY}" -m pytest tests)
done
(cd "${ROOT}/plugins/integration-gitlab" && "${PY}" -m pytest tests)
(cd "${ROOT}/plugins/client-gateway" && "${PY}" -m pytest tests)
(cd "${ROOT}/plugins/assistant" && "${PY}" -m pytest tests)

echo "=== 2. Архитектурные инварианты, композиция, WSS на настоящем Host и evals ==="
(
  cd "${ROOT}/product"
  "${PY}" -m pytest \
    tests/test_architecture_invariants.py \
    tests/test_chaos_proxy.py \
    tests/test_personal_assistant_composition.py \
    tests/test_personal_assistant_wss.py \
    tests/test_personal_assistant_jira_wss.py \
    tests/test_personal_assistant_e2e_v2.py \
    tests/test_personal_assistant_memory.py \
    tests/test_personal_assistant_work_sources_wss.py \
    tests/test_personal_connector_discovery.py \
    tests/test_upgrade_connections.py \
    --require-host-backend
)

PLUGIN_LINT_TARGETS=("${FULL_PLUGIN_PACKAGES[@]/%//src}" "${PARTIAL_PLUGIN_SRCS[@]}")

SERAFIMA_MODEL_ENDPOINT_URL= SERAFIMA_MODEL_BASE_URL= SERAFIMA_AGENT_ENGINE=basic "${PY}" "${ROOT}/product/ops/run-personal-assistant-demo.py" --smoke
SERAFIMA_MODEL_ENDPOINT_URL= SERAFIMA_MODEL_BASE_URL= SERAFIMA_AGENT_ENGINE=langgraph "${PY}" "${ROOT}/product/ops/run-personal-assistant-demo.py" --smoke
bash "${ROOT}/scripts/run-evals.sh"

echo "=== 3. Проверка типов и стиля Python (fail-closed) ==="
MYPY="$(require_tool mypy)"
(cd "${ROOT}" && "${MYPY}" --config-file platform/sdk/pyproject.toml "${SDK_SRCS[@]}")
(cd "${ROOT}/plugins" && "${MYPY}" --config-file pyproject.toml "${PLUGIN_LINT_TARGETS[@]}")
(cd "${ROOT}/product" && "${MYPY}" --config-file pyproject.toml "${PRODUCT_SRCS[@]}")

FLAKE8_SPEC="$(resolve_flake8)"
(cd "${ROOT}/platform/sdk" && run_flake8 "${FLAKE8_SPEC}" packages/plugin-sdk/src)
(cd "${ROOT}/plugins" && run_flake8 "${FLAKE8_SPEC}" "${PLUGIN_LINT_TARGETS[@]}")
(cd "${ROOT}/product" && run_flake8 "${FLAKE8_SPEC}" "${PRODUCT_SRCS[@]}")
(cd "${ROOT}/product" && run_flake8 "${FLAKE8_SPEC}" ../evals)

BLACK="$(require_tool black)"
BLACK_TARGETS=(
  "${SDK_SRCS[@]}"
  "${SDK_TESTS[@]}"
  "${FULL_PLUGIN_PACKAGES[@]/#/plugins/}"
  "${PARTIAL_PLUGIN_SRCS[@]/#/plugins/}"
  plugins/integration-gitlab/tests/test_assistant_bridges.py
  plugins/client-gateway/tests/test_ui_push.py
  "${PRODUCT_SRCS[@]/#/product/}"
  "${PRODUCT_TESTS[@]/#/product/}"
  evals
)
(cd "${ROOT}" && "${BLACK}" --check "${BLACK_TARGETS[@]}")

if [[ -d "${ROOT}/desktop/node_modules" ]] && command -v npm >/dev/null 2>&1; then
  echo "=== 4. Проверка desktop tray (TypeScript / Vitest / Rust) ==="
  (
    cd "${ROOT}/desktop"
    npm run tray:typecheck
    npm run tray:test
    npm run tray:build
  )
  CARGO_BIN="/opt/homebrew/opt/rustup/bin/cargo"
  if [[ ! -x "${CARGO_BIN}" ]]; then
    CARGO_BIN="$(command -v cargo || true)"
  fi
  if [[ -n "${CARGO_BIN}" ]]; then
    (
      cd "${ROOT}/desktop"
      "${CARGO_BIN}" clippy --offline --bin serafima-tray --lib --tests -- -D warnings
      "${CARGO_BIN}" test --offline --lib ui::tray
      "${CARGO_BIN}" test --offline --bin serafima-tray
    )
  fi
fi

echo "=== dev-check завершён успешно ==="
