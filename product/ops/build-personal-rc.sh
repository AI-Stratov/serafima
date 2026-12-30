#!/usr/bin/env bash
set -euo pipefail

if [[ $# -ne 2 ]]; then
  echo "Usage: $0 <git revision or tree> <release directory>" >&2
  exit 2
fi
ROOT="$(git rev-parse --show-toplevel)"
TREE="$(git -C "${ROOT}" rev-parse --verify --end-of-options "$1^{tree}")"
VERSION="$(git -C "${ROOT}" show "${TREE}:product/VERSION")"
[[ "${VERSION}" =~ ^[0-9]+\.[0-9]+\.[0-9]+(-rc\.[1-9][0-9]*)?$ ]] || { echo "Expected a semver release or RC version" >&2; exit 1; }
mkdir -p "$2"
OUT="$(cd "$2" && pwd -P)"
DEST="${OUT}/${VERSION}"
[[ ! -e "${DEST}" ]] || { echo "Release already exists: ${DEST}" >&2; exit 1; }
WORK="$(mktemp -d "${TMPDIR:-/tmp}/serafima-build.XXXXXXXX")"
STAGE="$(mktemp -d "${OUT}/.serafima-release.XXXXXXXX")"
trap 'rm -rf "${WORK}" "${STAGE}"' EXIT

SRC="${WORK}/serafima"
mkdir "${SRC}"
git -C "${ROOT}" archive "${TREE}" | tar -xf - -C "${SRC}"
printf '%s\n' "${TREE}" > "${SRC}/product/SOURCE_TREE"
# Minutes since 2020-01-01 leave room for the macOS four-digit major build number.
printf '%s\n' "$(( ($(date -u +%s) - 1577836800) / 60 ))" > "${SRC}/product/SOURCE_BUILD"
python3 "${SRC}/product/ops/check-public-hygiene.py"
PREFIX="serafima-${VERSION}"
COPYFILE_DISABLE=1 tar -czf "${STAGE}/${PREFIX}-source.tar.gz" -C "${WORK}" serafima
(cd "${SRC}/desktop" && npm ci --prefer-offline --no-audit --no-fund)
bash "${SRC}/desktop/scripts/install-tray-mac.sh" --build-only "${WORK}/Серафима.app"
ARCH="$(lipo -archs "${WORK}/Серафима.app/Contents/MacOS/serafima-tray" | tr ' ' '-')"
ZIP="${PREFIX}-macos-${ARCH}.zip"
ditto -c -k --sequesterRsrc --keepParent "${WORK}/Серафима.app" "${STAGE}/${ZIP}"
ditto -x -k "${STAGE}/${ZIP}" "${WORK}/unpacked"
codesign --verify --deep --strict "${WORK}/unpacked/Серафима.app"
cmp "${WORK}/Серафима.app/Contents/MacOS/serafima-tray" "${WORK}/unpacked/Серафима.app/Contents/MacOS/serafima-tray"
(cd "${STAGE}" && shasum -a 256 "${ZIP}" "${PREFIX}-source.tar.gz" > SHA256SUMS && shasum -a 256 -c SHA256SUMS)
# rename(2) publishes the completed directory and rejects an existing non-empty release.
python3 -c 'import os, sys; os.rename(sys.argv[1], sys.argv[2])' "${STAGE}" "${DEST}"
echo "Built ${DEST} from ${TREE}"
