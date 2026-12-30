#!/usr/bin/env bash
set -euo pipefail

export PATH="/opt/homebrew/bin:/usr/local/bin:${PATH}"

SCRIPT_REALPATH="$(readlink -f "${BASH_SOURCE[0]}" 2>/dev/null || python3 -c 'import os,sys; print(os.path.realpath(sys.argv[1]))' "${BASH_SOURCE[0]}")"
ROOT="$(cd "$(dirname "${SCRIPT_REALPATH}")/../.." && pwd)"
PY="${ROOT}/product/.venv/bin/python"
if [[ -d /opt/homebrew/bin ]]; then
  export PATH="/opt/homebrew/bin:/opt/homebrew/opt/rustup/bin:${PATH}"
fi

if [[ ! -x "${PY}" ]]; then
  echo "Не найден ${PY}" >&2
  exit 1
fi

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

SDK_SRCS=(
  platform/sdk/packages/plugin-sdk/src/serafima_plugin_sdk/contracts/_primitives.py
  platform/sdk/packages/plugin-sdk/src/serafima_plugin_sdk/contracts/action_gate.py
  platform/sdk/packages/plugin-sdk/src/serafima_plugin_sdk/contracts/memory.py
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
  platform/sdk/packages/plugin-sdk/tests/test_round3_sdk.py
)

FULL_PLUGIN_PACKAGES=(
  memory-ledger
  memory-engine-fts
  company-context
  suggestions
  procedures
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
  ops/check-public-hygiene.py
  ops/run-personal-assistant-demo.py
)

PRODUCT_TESTS=(
  tests/pa_ws_helpers.py
  tests/sc_common.py
  tests/text_common.py
  tests/test_architecture_invariants.py
  tests/test_personal_assistant_composition.py
  tests/test_personal_assistant_wss.py
  tests/test_personal_assistant_jira_wss.py
  tests/test_personal_assistant_e2e_v2.py
  tests/test_personal_assistant_memory.py
  tests/test_personal_assistant_work_sources_wss.py
  tests/test_personal_connector_discovery.py
  tests/test_upgrade_connections.py
)

echo "=== 0. Проверка публичной гигиены монорепо ==="
"${PY}" "${ROOT}/product/ops/check-public-hygiene.py"

echo "=== 1. Тесты SDK и плагинов personal-assistant ==="
"${PY}" -m pytest \
  "${ROOT}/platform/sdk/packages/plugin-sdk/tests/test_action_gate.py" \
  "${ROOT}/platform/sdk/packages/plugin-sdk/tests/test_citations.py" \
  "${ROOT}/platform/sdk/packages/plugin-sdk/tests/test_connection_store.py" \
  "${ROOT}/platform/sdk/packages/plugin-sdk/tests/test_cross_platform_fs.py" \
  "${ROOT}/platform/sdk/packages/plugin-sdk/tests/test_harness.py" \
  "${ROOT}/platform/sdk/packages/plugin-sdk/tests/test_memory_contracts.py" \
  "${ROOT}/platform/sdk/packages/plugin-sdk/tests/test_round3_sdk.py"
for pkg in "${FULL_PLUGIN_PACKAGES[@]}"; do
  (cd "${ROOT}/plugins/${pkg}" && "${PY}" -m pytest tests)
done
(cd "${ROOT}/plugins/integration-gitlab" && "${PY}" -m pytest tests)
(cd "${ROOT}/plugins/client-gateway" && "${PY}" -m pytest tests)
(cd "${ROOT}/plugins/assistant" && "${PY}" -m pytest tests)

echo "=== 2. Архитектурные инварианты, композиция и WSS на настоящем Host ==="
(
  cd "${ROOT}/product"
  "${PY}" -m pytest \
    tests/test_architecture_invariants.py \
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

echo "=== 3. Проверка типов и стиля Python ==="
if MYPY="$(find_tool mypy)"; then
  (cd "${ROOT}" && "${MYPY}" --config-file platform/sdk/pyproject.toml "${SDK_SRCS[@]}")
  (cd "${ROOT}/plugins" && "${MYPY}" --config-file pyproject.toml "${PLUGIN_LINT_TARGETS[@]}")
  (cd "${ROOT}/product" && "${MYPY}" --config-file pyproject.toml "${PRODUCT_SRCS[@]}")
else
  echo "mypy не найден, пропуск"
fi

if FLAKE8="$(find_tool pflake8)"; then
  FLAKE8_ARGS=(--config pyproject.toml)
elif FLAKE8="$(find_tool flake8)"; then
  if [[ -f "${ROOT}/plugins/.flake8" ]]; then
    FLAKE8_ARGS=(--config .flake8)
  else
    FLAKE8_ARGS=(--max-line-length=140 --extend-ignore=E203,W503,E402,B903)
  fi
else
  FLAKE8=""
fi

if [[ -n "${FLAKE8}" ]]; then
  (cd "${ROOT}/platform/sdk" && "${FLAKE8}" "${FLAKE8_ARGS[@]}" packages/plugin-sdk/src)
  (cd "${ROOT}/plugins" && "${FLAKE8}" "${FLAKE8_ARGS[@]}" "${PLUGIN_LINT_TARGETS[@]}")
  (cd "${ROOT}/product" && "${FLAKE8}" "${FLAKE8_ARGS[@]}" "${PRODUCT_SRCS[@]}")
else
  echo "flake8 не найден, пропуск"
fi

if BLACK="$(find_tool black)"; then
  BLACK_TARGETS=(
    "${SDK_SRCS[@]}"
    "${SDK_TESTS[@]}"
    "${FULL_PLUGIN_PACKAGES[@]/#/plugins/}"
    "${PARTIAL_PLUGIN_SRCS[@]/#/plugins/}"
    plugins/integration-gitlab/tests/test_assistant_bridges.py
    plugins/client-gateway/tests/test_ui_push.py
    "${PRODUCT_SRCS[@]/#/product/}"
    "${PRODUCT_TESTS[@]/#/product/}"
  )
  (cd "${ROOT}" && "${BLACK}" --check "${BLACK_TARGETS[@]}")
else
  echo "black не найден, пропуск"
fi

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
