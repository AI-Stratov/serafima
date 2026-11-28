#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
exec bash tests/ui-shell/external-consumer-check.sh --generated
