#!/usr/bin/env bash
set -euo pipefail

ALLOW_DIRTY=0
BUILD_ONLY=0
INSTALL_PATH="/Applications/Серафима.app"
APP_PATH="${INSTALL_PATH}"
while [[ $# -gt 0 ]]; do
  case "$1" in
    --build-only)
      if [[ $# -lt 2 || "$2" != *.app ]]; then
        echo "Usage: $0 [--allow-dirty] --build-only <output.app>" >&2
        exit 2
      fi
      APP_PATH="$2"
      BUILD_ONLY=1
      shift 2
      ;;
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
mkdir -p "$(dirname "${APP_PATH}")"
APP_PARENT="$(cd "$(dirname "${APP_PATH}")" && pwd -P)"
APP_PATH="${APP_PARENT}/$(basename "${APP_PATH}")"
if [[ -L "${APP_PATH}" || ( "${BUILD_ONLY}" -eq 1 && ( "${APP_PATH}" == "${INSTALL_PATH}" || "${APP_PATH}" -ef "${INSTALL_PATH}" ) ) ]]; then
  echo "Invalid build destination: ${APP_PATH}" >&2
  exit 2
fi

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

if [[ ! -e "${ROOT}/.git" && -f "${ROOT}/product/SOURCE_TREE" ]]; then
  SHORT_SHA="$(cut -c1-12 "${ROOT}/product/SOURCE_TREE")"
else
  SHORT_SHA="$(git -C "${ROOT}" rev-parse --short HEAD 2>/dev/null || echo 'nogit')"
fi
RELEASE_VERSION="${APP_VERSION%%[-+]*}"
if [[ ! -e "${ROOT}/.git" && -f "${ROOT}/product/SOURCE_BUILD" ]]; then
  REVISION_COUNT="$(cat "${ROOT}/product/SOURCE_BUILD")"
else
  REVISION_COUNT="$(git -C "${ROOT}" rev-list --count HEAD 2>/dev/null || echo 0)"
fi
BUILD_VERSION="$(python3 - "${REVISION_COUNT}" "${APP_PATH}/Contents/Info.plist" <<'PY'
import plistlib
import re
import sys
from pathlib import Path

serial = 10000 + int(sys.argv[1])
installed = Path(sys.argv[2])
if installed.is_file():
    current = plistlib.loads(installed.read_bytes()).get("CFBundleVersion", "")
    if isinstance(current, str) and re.fullmatch(r"[0-9]{1,4}(?:\.[0-9]{1,2}){0,2}", current):
        major, minor, patch = (list(map(int, current.split("."))) + [0, 0])[:3]
        serial = max(serial, major * 10000 + minor * 100 + patch + 1)
major, remainder = divmod(serial, 10000)
minor, patch = divmod(remainder, 100)
if major > 9999:
    sys.exit("Build number exceeds the CFBundleVersion range.")
print(f"{major}.{minor}.{patch}")
PY
)"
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
(cd "${DESKTOP}" && CARGO_INCREMENTAL=0 "${CARGO_BIN}" build --locked --release --offline --bin serafima-tray)
CARGO_ARTIFACTS="$(cd "${DESKTOP}" && "${CARGO_BIN}" metadata --locked --offline --no-deps --format-version 1 | python3 -c 'import json,sys; print(json.load(sys.stdin)["target_directory"])')"

echo "=== Packaging ${APP_PATH} ==="
STAGE="$(mktemp -d "${APP_PARENT}/.serafima-tray.XXXXXXXX")"
trap 'rm -rf "${STAGE}"' EXIT

BUNDLE="${STAGE}/Серафима.app"
mkdir -p "${BUNDLE}/Contents/MacOS" "${BUNDLE}/Contents/Resources"
cp "${CARGO_ARTIFACTS}/release/serafima-tray" "${BUNDLE}/Contents/MacOS/serafima-tray"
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
  <string>${RELEASE_VERSION}</string>
  <key>CFBundleVersion</key>
  <string>${BUILD_VERSION}</string>
  <key>CFBundleURLTypes</key>
  <array>
    <dict>
      <key>CFBundleTypeRole</key>
      <string>Editor</string>
      <key>CFBundleURLName</key>
      <string>dev.serafima.tray</string>
      <key>CFBundleURLSchemes</key>
      <array><string>serafima-tray</string></array>
    </dict>
  </array>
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

WIDGET_SOURCE="${DESKTOP}/native-widget"
WIDGET="${BUNDLE}/Contents/PlugIns/SerafimaWidget.appex"
mkdir -p "${WIDGET}/Contents/MacOS" "${WIDGET}/Contents/Resources"
cp "${DESKTOP}/front/src/tray/sourceLabels.json" "${WIDGET}/Contents/Resources/sourceLabels.json"
cp -R "${DESKTOP}/front/src/tray/source-icons" "${WIDGET}/Contents/Resources/source-icons"
cp "${WIDGET_SOURCE}/Info.plist" "${WIDGET}/Contents/Info.plist"
plutil -insert CFBundleShortVersionString -string "${RELEASE_VERSION}" "${WIDGET}/Contents/Info.plist"
plutil -insert CFBundleVersion -string "${BUILD_VERSION}" "${WIDGET}/Contents/Info.plist"

WIDGET_EXEC="$(plutil -extract CFBundleExecutable raw "${WIDGET}/Contents/Info.plist")"
WIDGET_MIN_OS="$(plutil -extract LSMinimumSystemVersion raw "${WIDGET}/Contents/Info.plist")"
SDK="$(xcrun --sdk macosx --show-sdk-path)"
WIDGET_BINARIES=()
for arch in $(xcrun lipo -archs "${BUNDLE}/Contents/MacOS/serafima-tray"); do
  arch_binary="${STAGE}/${WIDGET_EXEC}-${arch}"
  xcrun --sdk macosx swiftc -O -parse-as-library -application-extension -module-name SerafimaWidget \
    -sdk "${SDK}" -target "${arch}-apple-macosx${WIDGET_MIN_OS}" \
    -Xlinker -e -Xlinker _NSExtensionMain -Xlinker -u -Xlinker _main \
    "${WIDGET_SOURCE}/shared/WidgetContract.swift" "${WIDGET_SOURCE}"/*.swift -o "${arch_binary}"
  WIDGET_BINARIES+=("${arch_binary}")
done
if [[ "${#WIDGET_BINARIES[@]}" -eq 1 ]]; then
  mv "${WIDGET_BINARIES[0]}" "${WIDGET}/Contents/MacOS/${WIDGET_EXEC}"
else
  xcrun lipo -create "${WIDGET_BINARIES[@]}" -output "${WIDGET}/Contents/MacOS/${WIDGET_EXEC}"
fi

sign_bundle() {
  local path="$1" identity="${CODE_SIGN_IDENTITY:--}"
  shift
  local args=(--force --sign "${identity}")
  if [[ "${identity}" == "-" ]]; then
    local identifier
    identifier="$(plutil -extract CFBundleIdentifier raw "${path}/Contents/Info.plist")"
    args+=("-r=designated => identifier \"${identifier}\"")
  fi
  codesign "${args[@]}" "$@" "${path}"
}
sign_bundle "${WIDGET}" --entitlements "${WIDGET_SOURCE}/Widget.entitlements"
sign_bundle "${BUNDLE}"
codesign --verify --deep --strict "${BUNDLE}"

if [[ "${BUILD_ONLY}" -eq 1 ]]; then
  xcrun --sdk macosx swift "${DESKTOP}/scripts/replace-tray-bundle.swift" "${BUNDLE}" "${APP_PATH}" build
  echo "Built ${APP_PATH}"
  exit 0
fi
xcrun --sdk macosx swift "${DESKTOP}/scripts/replace-tray-bundle.swift" "${BUNDLE}" "${APP_PATH}" install

if ! "${APP_PATH}/Contents/MacOS/serafima-tray" --check-config; then
  echo "Notice: remote.json not found yet; configure remote server before launch"
fi
echo "Installed ${APP_PATH}"
