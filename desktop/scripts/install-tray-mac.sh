#!/usr/bin/env bash
set -euo pipefail

ALLOW_DIRTY=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --allow-dirty)
      ALLOW_DIRTY=1
      shift
      ;;
    *)
      echo "Unknown option: $1" >&2
      exit 2
      ;;
  esac
done

SCRIPT_REALPATH="$(readlink -f "${BASH_SOURCE[0]}" 2>/dev/null || python3 -c 'import os,sys; print(os.path.realpath(sys.argv[1]))' "${BASH_SOURCE[0]}")"
ROOT="$(cd "$(dirname "${SCRIPT_REALPATH}")/../.." && pwd)"
DESKTOP="${ROOT}/desktop"
APP_PATH="/Applications/Серафима.app"

DIRTY_STATUS="$(git -C "${ROOT}" status --porcelain 2>/dev/null || true)"
if [[ -n "${DIRTY_STATUS}" && "${ALLOW_DIRTY}" -ne 1 ]]; then
  echo "Refusing to build from dirty git tree in ${ROOT} (pass --allow-dirty to override)" >&2
  exit 1
fi

APP_VERSION="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["version"])' "${DESKTOP}/tray-tauri/tauri.conf.json")"
if [[ -f "${ROOT}/product/VERSION" ]]; then
  PRODUCT_VERSION="$(tr -d '[:space:]' < "${ROOT}/product/VERSION")"
  if [[ "${PRODUCT_VERSION}" != "${APP_VERSION}" ]]; then
    echo "Version mismatch: tray-tauri/tauri.conf.json=${APP_VERSION} vs product/VERSION=${PRODUCT_VERSION}" >&2
    exit 1
  fi
fi

SHORT_SHA="$(git -C "${ROOT}" rev-parse --short HEAD 2>/dev/null || echo 'nogit')"
if [[ -n "${DIRTY_STATUS}" ]]; then
  SHORT_SHA="${SHORT_SHA}+dirty"
fi
export SERAFIMA_APP_VERSION="${APP_VERSION} (${SHORT_SHA})"

echo "=== Building tray frontend (${SERAFIMA_APP_VERSION}) ==="
(cd "${DESKTOP}" && npm run tray:build)

CARGO_BIN="/opt/homebrew/opt/rustup/bin/cargo"
if [[ ! -x "${CARGO_BIN}" ]]; then
  CARGO_BIN="$(command -v cargo)"
fi

echo "=== Building release serafima-tray ==="
(cd "${DESKTOP}" && CARGO_INCREMENTAL=0 "${CARGO_BIN}" build --release --offline --bin serafima-tray)

pkill -x serafima-tray || true
sleep 0.3

echo "=== Packaging ${APP_PATH} ==="
STAGE="$(mktemp -d)"
trap 'rm -rf "${STAGE}"' EXIT

BUNDLE="${STAGE}/Серафима.app"
mkdir -p "${BUNDLE}/Contents/MacOS" "${BUNDLE}/Contents/Resources"
cp "${DESKTOP}/target/release/serafima-tray" "${BUNDLE}/Contents/MacOS/serafima-tray"
chmod 0755 "${BUNDLE}/Contents/MacOS/serafima-tray"
cp "${DESKTOP}/icons/icon.icns" "${BUNDLE}/Contents/Resources/icon.icns"

cat > "${BUNDLE}/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleDevelopmentRegion</key>
  <string>ru</string>
  <key>CFBundleDisplayName</key>
  <string>Серафима</string>
  <key>CFBundleExecutable</key>
  <string>serafima-tray</string>
  <key>CFBundleIconFile</key>
  <string>icon.icns</string>
  <key>CFBundleIdentifier</key>
  <string>dev.serafima.tray</string>
  <key>CFBundleInfoDictionaryVersion</key>
  <string>6.0</string>
  <key>CFBundleName</key>
  <string>Серафима</string>
  <key>CFBundlePackageType</key>
  <string>APPL</string>
  <key>CFBundleShortVersionString</key>
  <string>${APP_VERSION}</string>
  <key>CFBundleVersion</key>
  <string>${APP_VERSION}</string>
  <key>LSMinimumSystemVersion</key>
  <string>13.0</string>
  <key>LSUIElement</key>
  <true/>
  <key>NSHighResolutionCapable</key>
  <true/>
  <key>NSLocalNetworkUsageDescription</key>
  <string>Серафима подключается к своему серверу в домашней сети.</string>
  <key>NSMicrophoneUsageDescription</key>
  <string>Серафима записывает голос, пока удерживается кнопка микрофона.</string>
</dict>
</plist>
PLIST

codesign --force --deep --sign - --identifier dev.serafima.tray -r='designated => identifier "dev.serafima.tray"' "${BUNDLE}"
codesign --verify --strict "${BUNDLE}"
rm -rf "${APP_PATH}"
ditto "${BUNDLE}" "${APP_PATH}"

if ! "${APP_PATH}/Contents/MacOS/serafima-tray" --check-config; then
  echo "Notice: remote.json not found yet; configure remote server before launch"
fi
echo "Installed ${APP_PATH}"
