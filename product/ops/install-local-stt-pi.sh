#!/usr/bin/env bash
set -euo pipefail

PI_HOST="${1:-rpi}"
SCRIPT_REALPATH="$(readlink -f "${BASH_SOURCE[0]}" 2>/dev/null || python3 -c 'import os,sys; print(os.path.realpath(sys.argv[1]))' "${BASH_SOURCE[0]}")"
ROOT="$(cd "$(dirname "${SCRIPT_REALPATH}")/../.." && pwd)"
STAGE="/tmp/serafima-stt-stage"

echo "=== Installing local Whisper STT service on ${PI_HOST} ==="
ssh "${PI_HOST}" "rm -rf '${STAGE}' && mkdir -p '${STAGE}'"
rsync -az "${ROOT}/product/ops/local_stt_server.py" "${PI_HOST}:${STAGE}/local_stt_server.py"

ssh "${PI_HOST}" "bash -s" <<'REMOTE'
set -euo pipefail

APP_ROOT="/opt/serafima-stt"
VENV_DIR="${APP_ROOT}/.venv"
CACHE_DIR="/var/lib/serafima-stt/cache"
STAGE="/tmp/serafima-stt-stage"

sudo mkdir -p "${APP_ROOT}" "${CACHE_DIR}"
sudo mv "${STAGE}/local_stt_server.py" "${APP_ROOT}/local_stt_server.py"
sudo rmdir "${STAGE}" 2>/dev/null || true
sudo chown -R root:serafima "${APP_ROOT}"
sudo chown -R serafima:serafima "${CACHE_DIR}"
sudo chmod 0755 "${APP_ROOT}" "${APP_ROOT}/local_stt_server.py"

if [[ ! -x "${VENV_DIR}/bin/python" ]]; then
  sudo /usr/bin/python3.13 -m venv --system-site-packages "${VENV_DIR}"
fi

if ! sudo "${VENV_DIR}/bin/python" -c "import faster_whisper, fastapi, uvicorn, multipart" >/dev/null 2>&1; then
  sudo "${VENV_DIR}/bin/pip" install --quiet faster-whisper fastapi uvicorn python-multipart
fi
sudo chmod -R a+rX "${VENV_DIR}"

sudo tee /etc/systemd/system/serafima-stt.service >/dev/null <<'UNIT'
[Unit]
Description=Serafima Local Faster-Whisper STT
After=network-online.target

[Service]
Type=simple
User=serafima
UMask=0077
WorkingDirectory=/opt/serafima-stt
Environment=HF_HOME=/var/lib/serafima-stt/cache
Environment=SERAFIMA_WHISPER_MODEL=tiny
Environment=SERAFIMA_WHISPER_COMPUTE=int8
Environment=SERAFIMA_WHISPER_THREADS=2
Environment=SERAFIMA_STT_BIND_HOST=127.0.0.1
Environment=SERAFIMA_STT_PORT=8791
ExecStart=/opt/serafima-stt/.venv/bin/python -B /opt/serafima-stt/local_stt_server.py
Restart=on-failure
RestartSec=5
MemoryMax=1500M

[Install]
WantedBy=multi-user.target
UNIT

sudo systemctl daemon-reload
sudo systemctl enable serafima-stt.service >/dev/null
sudo systemctl restart serafima-stt.service

for _ in $(seq 1 40); do
  if systemctl is-active --quiet serafima-stt.service && curl -fsS http://127.0.0.1:8791/health >/dev/null 2>&1; then
    break
  fi
  sleep 0.5
done

systemctl is-active --quiet serafima-stt.service
curl -fsS http://127.0.0.1:8791/health
echo ""

"${VENV_DIR}/bin/python" - <<'PY'
import io
import struct
import time
import urllib.request

samples = 8000
data_size = samples * 2
header = struct.pack(
    "<4sI4s4sIHHIIHH4sI",
    b"RIFF", 36 + data_size, b"WAVE", b"fmt ", 16, 1, 1, 16000, 32000, 2, 16, b"data", data_size
)
wav = header + (b"\x00\x00" * samples)
boundary = "----serafimaboundary"
body = (
    f"--{boundary}\r\nContent-Disposition: form-data; name=\"model\"\r\n\r\nwhisper-1\r\n"
    f"--{boundary}\r\nContent-Disposition: form-data; name=\"language\"\r\n\r\nru\r\n"
    f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"probe.wav\"\r\nContent-Type: audio/wav\r\n\r\n"
).encode("utf-8") + wav + f"\r\n--{boundary}--\r\n".encode("utf-8")
req = urllib.request.Request(
    "http://127.0.0.1:8791/v1/audio/transcriptions",
    data=body,
    headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
)
t0 = time.monotonic()
with urllib.request.urlopen(req, timeout=120) as resp:
    out = resp.read().decode("utf-8")
print(f"STT smoke OK in {time.monotonic() - t0:.2f}s: {out}")
PY
REMOTE
