#!/usr/bin/env bash
set -euo pipefail

PI_HOST="rpi"
ALLOW_DIRTY=0
for arg in "$@"; do
  case "${arg}" in
    --allow-dirty)
      ALLOW_DIRTY=1
      ;;
    -h|--help)
      echo "Usage: [SERAFIMA_OVERLAY_DIR=/path/to/overlay] $0 [pi_host] [--allow-dirty]" >&2
      exit 0
      ;;
    -*)
      echo "Unknown option: ${arg}" >&2
      exit 2
      ;;
    *)
      PI_HOST="${arg}"
      ;;
  esac
done

SCRIPT_REALPATH="$(readlink -f "${BASH_SOURCE[0]}" 2>/dev/null || python3 -c 'import os,sys; print(os.path.realpath(sys.argv[1]))' "${BASH_SOURCE[0]}")"
ROOT="$(cd "$(dirname "${SCRIPT_REALPATH}")/../.." && pwd)"
STAGE="/tmp/serafima-personal-stage"
APP_VERSION="$(tr -d '[:space:]' < "${ROOT}/product/VERSION")"
OVERLAY_DIR="${SERAFIMA_OVERLAY_DIR:-}"

DIRTY_REPOS=()
MONO_DIRTY=0
OVERLAY_DIRTY=0

if [[ -n "$(git -C "${ROOT}" status --porcelain --untracked-files=normal 2>/dev/null)" ]]; then
  DIRTY_REPOS+=("serafima")
  MONO_DIRTY=1
fi

if [[ -n "${OVERLAY_DIR}" ]]; then
  if [[ ! -d "${OVERLAY_DIR}" ]]; then
    echo "SERAFIMA_OVERLAY_DIR does not exist: ${OVERLAY_DIR}" >&2
    exit 1
  fi
  OVERLAY_DIR="$(cd "${OVERLAY_DIR}" && pwd)"
  if [[ -d "${OVERLAY_DIR}/.git" ]] && [[ -n "$(git -C "${OVERLAY_DIR}" status --porcelain --untracked-files=normal 2>/dev/null)" ]]; then
    DIRTY_REPOS+=("overlay")
    OVERLAY_DIRTY=1
  fi
fi

if (( ${#DIRTY_REPOS[@]} > 0 )) && [[ "${ALLOW_DIRTY}" -ne 1 ]]; then
  echo "Refusing deploy from dirty git tree(s): ${DIRTY_REPOS[*]}. Commit/clean or pass --allow-dirty." >&2
  exit 1
fi

if [[ ! -e "${ROOT}/.git" && -f "${ROOT}/product/SOURCE_TREE" ]]; then
  MONO_SHA="$(cut -c1-12 "${ROOT}/product/SOURCE_TREE")"
else
  MONO_SHA="$(git -C "${ROOT}" rev-parse --short HEAD 2>/dev/null || echo 'nogit')"
fi
if [[ "${MONO_DIRTY}" -eq 1 ]]; then
  MONO_SHA="${MONO_SHA}-dirty"
fi
RELEASE_LABEL="${APP_VERSION} (serafima:${MONO_SHA})"
if [[ -n "${OVERLAY_DIR}" ]]; then
  OVERLAY_SHA="$(git -C "${OVERLAY_DIR}" rev-parse --short HEAD 2>/dev/null || echo 'nogit')"
  if [[ "${OVERLAY_DIRTY}" -eq 1 ]]; then
    OVERLAY_SHA="${OVERLAY_SHA}-dirty"
  fi
  RELEASE_LABEL="${APP_VERSION} (serafima:${MONO_SHA}, overlay:${OVERLAY_SHA})"
fi

PERSONAL_PLUGINS=(
  memory-ledger
  memory-engine-fts
  company-context
  suggestions
  bridge-stackchan
  tools-router
  ui-catalog
  agent-basic
  agent-langgraph
  model-openai-compat
  assistant
  client-gateway
  integration-gitlab
  integration-jira
  integration-confluence
  integration-sentry
  integration-mail-calendar
  integration-telegram
)
PERSONAL_PLUGINS_STR="${PERSONAL_PLUGINS[*]}"

echo "=== Syncing personal-assistant source to ${PI_HOST} ==="
ssh "${PI_HOST}" "rm -rf '${STAGE}' && mkdir -p '${STAGE}/platform' '${STAGE}/plugins' '${STAGE}/product/data'"

rsync -az --delete \
  --exclude '.git' --exclude '.venv' --exclude '__pycache__' --exclude '*.pyc' \
  --exclude '.pytest_cache' --exclude '.mypy_cache' --exclude '.hypothesis' \
  --exclude 'tests' \
  "${ROOT}/platform/host" "${ROOT}/platform/sdk" "${PI_HOST}:${STAGE}/platform/"

for pkg in "${PERSONAL_PLUGINS[@]}"; do
  rsync -az --delete \
    --exclude '.git' --exclude '.venv' --exclude '__pycache__' --exclude '*.pyc' \
    --exclude '.pytest_cache' --exclude '.mypy_cache' --exclude '.hypothesis' \
    --exclude 'tests' \
    "${ROOT}/plugins/${pkg}" "${PI_HOST}:${STAGE}/plugins/"
done

rsync -az --delete \
  --exclude '__pycache__' --exclude '*.pyc' \
  "${ROOT}/product/composition" "${PI_HOST}:${STAGE}/product/"
rsync -az --delete \
  --exclude '__pycache__' --exclude '*.pyc' \
  "${ROOT}/product/data/personal-assistant-knowledge" "${PI_HOST}:${STAGE}/product/data/"
rsync -az "${ROOT}/product/serve_personal_assistant.py" "${ROOT}/product/settings.py" "${ROOT}/product/VERSION" "${PI_HOST}:${STAGE}/product/"

if [[ -n "${OVERLAY_DIR}" ]]; then
  echo "=== Syncing overlay from ${OVERLAY_DIR} to ${PI_HOST} ==="
  ssh "${PI_HOST}" "mkdir -p '${STAGE}/overlay'"
  rsync -az --delete \
    --exclude '.git' --exclude '.venv' --exclude '__pycache__' --exclude '*.pyc' \
    --exclude '.pytest_cache' --exclude '.mypy_cache' --exclude '.hypothesis' \
    --exclude 'tests' --exclude '.DS_Store' \
    --exclude '*.key' --exclude '*.pem' --exclude '.env*' \
    "${OVERLAY_DIR}/" "${PI_HOST}:${STAGE}/overlay/"
fi

echo "=== Installing ${RELEASE_LABEL} on ${PI_HOST} ==="
REMOTE_CMD="$(printf 'RELEASE_LABEL=%q PERSONAL_PLUGINS_STR=%q bash -s' "${RELEASE_LABEL}" "${PERSONAL_PLUGINS_STR}")"
ssh "${PI_HOST}" "${REMOTE_CMD}" <<'REMOTE'
set -euo pipefail

APP_ROOT="/opt/serafima-personal"
SRC_DIR="${APP_ROOT}/src"
SRC_NEXT="${APP_ROOT}/src.next"
SRC_PREV="${APP_ROOT}/src.prev"
RELEASE_PREV="${APP_ROOT}/RELEASE.prev"
VENV_DIR="${APP_ROOT}/.venv"
STATE_ROOT="/var/lib/serafima-personal"
STAGE="/tmp/serafima-personal-stage"
ENV_DIR="/etc/serafima-personal"
ENV_FILE="${ENV_DIR}/service.environment"

reinstall_editable_pkgs() {
  local base_dir="$1"
  local args=(
    --editable "${base_dir}/platform/sdk/packages/plugin-api"
    --editable "${base_dir}/platform/sdk/packages/plugin-sdk"
  )
  for pkg_name in ${PERSONAL_PLUGINS_STR}; do
    if [[ -d "${base_dir}/plugins/${pkg_name}" ]]; then
      args+=(--editable "${base_dir}/plugins/${pkg_name}")
    fi
  done
  if [[ -f "${base_dir}/overlay/pyproject.toml" ]]; then
    args+=(--editable "${base_dir}/overlay")
  fi
  sudo "${VENV_DIR}/bin/pip" install --quiet --no-deps --no-build-isolation "${args[@]}"
}

rollback_src() {
  if [[ -d "${SRC_PREV}" ]]; then
    sudo rm -rf "${SRC_DIR}"
    sudo mv "${SRC_PREV}" "${SRC_DIR}"
    if [[ -x "${VENV_DIR}/bin/pip" ]]; then
      reinstall_editable_pkgs "${SRC_DIR}" || true
    fi
  fi
  if [[ -f "${RELEASE_PREV}" ]]; then
    sudo mv "${RELEASE_PREV}" "${APP_ROOT}/RELEASE"
  fi
  sudo rm -rf "${SRC_NEXT}"
  if [[ -f /etc/systemd/system/serafima-personal.service ]]; then
    sudo systemctl daemon-reload || true
    sudo systemctl restart serafima-personal.service || true
  fi
}
trap rollback_src ERR

sudo mkdir -p "${APP_ROOT}" "${STATE_ROOT}/host-data" "${STATE_ROOT}/gitlab-conn" "${STATE_ROOT}/jira-conn" "${STATE_ROOT}/confluence-conn" "${STATE_ROOT}/voice-conn" "${STATE_ROOT}/sentry-conn" "${STATE_ROOT}/mail-calendar-conn" "${STATE_ROOT}/telegram-conn" "${STATE_ROOT}/knowledge"
sudo rm -rf "${SRC_NEXT}" "${SRC_PREV}"
sudo mv "${STAGE}" "${SRC_NEXT}"
if [[ -d "${SRC_DIR}/overlay" && ! -e "${SRC_NEXT}/overlay" ]]; then
  sudo cp -a "${SRC_DIR}/overlay" "${SRC_NEXT}/overlay"
  RELEASE_LABEL="${RELEASE_LABEL%)}; existing overlay)"
fi
sudo chown -R root:serafima "${SRC_NEXT}"
sudo chmod -R a+rX "${SRC_NEXT}"

if [[ -d "${SRC_DIR}" ]]; then
  sudo mv "${SRC_DIR}" "${SRC_PREV}"
fi
sudo mv "${SRC_NEXT}" "${SRC_DIR}"

if [[ -d "${SRC_DIR}/product/data/personal-assistant-knowledge" ]]; then
  sudo cp -rn "${SRC_DIR}/product/data/personal-assistant-knowledge/." "${STATE_ROOT}/knowledge/"
fi
if [[ -d "${SRC_DIR}/overlay/knowledge" ]]; then
  sudo cp -rn "${SRC_DIR}/overlay/knowledge/." "${STATE_ROOT}/knowledge/"
fi
sudo chown -R serafima:serafima "${STATE_ROOT}"
sudo chmod 0700 "${STATE_ROOT}/gitlab-conn" "${STATE_ROOT}/jira-conn" "${STATE_ROOT}/confluence-conn" "${STATE_ROOT}/voice-conn" "${STATE_ROOT}/sentry-conn" "${STATE_ROOT}/mail-calendar-conn" "${STATE_ROOT}/telegram-conn"

if [[ ! -x "${VENV_DIR}/bin/python" ]]; then
  sudo /usr/bin/python3.13 -m venv --system-site-packages "${VENV_DIR}"
fi

TARGET_SITE="${VENV_DIR}/lib/python3.13/site-packages"
if ! sudo "${VENV_DIR}/bin/python" -c "import fastapi, uvicorn, wsproto, httpx, pydantic, pydantic_settings, openai, mcp, langgraph" >/dev/null 2>&1; then
  SEED_SITE=""
  for cand in /opt/serafima-next/*/.venv/lib/python3.13/site-packages /opt/serafima-next/*/lib/python3.13/site-packages; do
    if [[ -d "${cand}" ]]; then
      SEED_SITE="${cand}"
      break
    fi
  done
  if [[ -n "${SEED_SITE}" ]]; then
    for entry in "${SEED_SITE}"/*; do
      base="$(basename "${entry}")"
      case "${base}" in
        serafima*|__pycache__|_virtualenv*) continue ;;
      esac
      if [[ ! -e "${TARGET_SITE}/${base}" ]]; then
        sudo cp -a "${entry}" "${TARGET_SITE}/"
      fi
    done
  else
    sudo "${VENV_DIR}/bin/pip" install --quiet \
      fastapi==0.115.12 uvicorn==0.34.2 wsproto==1.2.0 httpx==0.28.1 \
      pydantic==2.12.5 pydantic-settings==2.9.1 "openai>=1.60,<3" "mcp>=1.9,<2" \
      "langgraph>=1.0,<2" "langgraph-checkpoint-sqlite>=3.0,<4"
  fi
fi

sudo rm -f "${TARGET_SITE}/serafima-src.pth"
if ! sudo "${VENV_DIR}/bin/python" -c "import poetry.core" >/dev/null 2>&1; then
  sudo "${VENV_DIR}/bin/pip" install --quiet poetry-core
fi

reinstall_editable_pkgs "${SRC_DIR}"
sudo "${VENV_DIR}/bin/pip" install --quiet --no-build-isolation --editable "${SRC_DIR}/plugins/integration-telegram[telethon]"
sudo chmod -R a+rX "${VENV_DIR}"

sudo mkdir -p "${ENV_DIR}"
if [[ ! -f "${ENV_FILE}" ]]; then
  sudo touch "${ENV_FILE}"
  sudo chown root:serafima "${ENV_FILE}"
  sudo chmod 0640 "${ENV_FILE}"
fi
if ! sudo grep -qE '^SERAFIMA_NEXT_SERVER_ID=.+' "${ENV_FILE}"; then
  EXISTING_UNIT_ID="$(sudo sed -n 's/^Environment=SERAFIMA_NEXT_SERVER_ID=//p' /etc/systemd/system/serafima-personal.service 2>/dev/null | head -n 1 || true)"
  NEW_SERVER_ID="${EXISTING_UNIT_ID:-${SERAFIMA_NEXT_SERVER_ID:-$(python3 -c 'import uuid; print(uuid.uuid4())')}}"
  printf 'SERAFIMA_NEXT_SERVER_ID=%s\n' "${NEW_SERVER_ID}" | sudo tee -a "${ENV_FILE}" >/dev/null
fi

if [[ -f "${APP_ROOT}/RELEASE" ]]; then
  sudo cp -a "${APP_ROOT}/RELEASE" "${RELEASE_PREV}"
fi
printf '%s\n' "${RELEASE_LABEL}" | sudo tee "${APP_ROOT}/RELEASE" >/dev/null
sudo chown root:serafima "${APP_ROOT}/RELEASE"
sudo chmod 0644 "${APP_ROOT}/RELEASE"

sudo tee /etc/systemd/system/serafima-personal.service >/dev/null <<'UNIT'
[Unit]
Description=Serafima Personal Assistant
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=serafima
UMask=0077
WorkingDirectory=/opt/serafima-personal/src/product
EnvironmentFile=/etc/serafima-personal/service.environment
Environment=SERAFIMA_HOST_TRACE_PAYLOADS=0
Environment=SERAFIMA_DATA_DIR=/var/lib/serafima-personal/host-data
Environment=SERAFIMA_KNOWLEDGE_DIR=/var/lib/serafima-personal/knowledge
Environment=SERAFIMA_GITLAB_CONNECTION_DIR=/var/lib/serafima-personal/gitlab-conn
Environment=SERAFIMA_JIRA_CONNECTION_DIR=/var/lib/serafima-personal/jira-conn
Environment=SERAFIMA_CONFLUENCE_CONNECTION_DIR=/var/lib/serafima-personal/confluence-conn
Environment=SERAFIMA_VOICE_CONNECTION_DIR=/var/lib/serafima-personal/voice-conn
Environment=SERAFIMA_SENTRY_CONNECTION_DIR=/var/lib/serafima-personal/sentry-conn
Environment=SERAFIMA_MAIL_CALENDAR_CONNECTION_DIR=/var/lib/serafima-personal/mail-calendar-conn
Environment=SERAFIMA_TELEGRAM_CONNECTION_DIR=/var/lib/serafima-personal/telegram-conn
Environment=PYTHONPATH=/opt/serafima-personal/src/product:/opt/serafima-personal/src/platform/host/src/backend
ExecStart=/opt/serafima-personal/.venv/bin/python -B /opt/serafima-personal/src/product/serve_personal_assistant.py
Restart=on-failure
RestartSec=3

[Install]
WantedBy=multi-user.target
UNIT

sudo systemctl daemon-reload
sudo systemctl enable serafima-personal.service >/dev/null
sudo systemctl restart serafima-personal.service

LISTEN_PORT="$(sudo awk -F= '/^SERAFIMA_GATEWAY_PORT=/{val=$2} END{gsub(/["'\''[:space:]]/, "", val); print val}' "${ENV_FILE}" 2>/dev/null || true)"
LISTEN_PORT="${LISTEN_PORT:-8787}"

for _ in $(seq 1 30); do
  if systemctl is-active --quiet serafima-personal.service && ss -tln | grep -q ":${LISTEN_PORT} "; then
    sudo rm -rf "${SRC_PREV}" "${RELEASE_PREV}"
    trap - ERR
    echo "serafima-personal.service is active and listening on :${LISTEN_PORT}"
    exit 0
  fi
  sleep 0.5
done

echo "serafima-personal.service failed health check; rolling back:" >&2
sudo journalctl -u serafima-personal.service -n 40 --no-pager >&2
trap - ERR
rollback_src
exit 1
REMOTE
