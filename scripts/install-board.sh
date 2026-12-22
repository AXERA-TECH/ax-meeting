#!/usr/bin/env bash
# One-shot board installation: venv + deps + self-signed HTTPS cert + systemd.
#
# Usage:
#   cd <project-dir> && bash scripts/install-board.sh
#
# Optional:
#   AX_PUBLIC_IP=<BOARD_IP> bash scripts/install-board.sh
#   PIP_INDEX_URL=https://pypi.org/simple bash scripts/install-board.sh
#   TORCH_VERSION=2.9.1 bash scripts/install-board.sh
set -euo pipefail
cd "$(dirname "$0")/.."

TORCH_VERSION="${TORCH_VERSION:-2.9.1}"
PIP_INDEX_URL="${PIP_INDEX_URL:-https://pypi.tuna.tsinghua.edu.cn/simple}"
PIP_INDEX_ARGS=()
if [ -n "$PIP_INDEX_URL" ]; then
  PIP_INDEX_ARGS=(-i "$PIP_INDEX_URL")
fi

python3 -m venv .venv
.venv/bin/pip install -U pip "${PIP_INDEX_ARGS[@]}" --timeout 60

# CPU-only torch for the board (the default PyPI wheel pulls CUDA packages).
.venv/bin/pip install --no-deps "torch==${TORCH_VERSION}+cpu" "torchaudio==${TORCH_VERSION}" \
  --index-url https://download.pytorch.org/whl/cpu --timeout 60
.venv/bin/pip install sympy networkx jinja2 fsspec filelock typing-extensions \
  "${PIP_INDEX_ARGS[@]}" --timeout 60
.venv/bin/pip install -r requirements.txt \
  "${PIP_INDEX_ARGS[@]}" --timeout 60

if [ ! -f models/campplus/campplus_cn_common.bin ]; then
  bash scripts/fetch-models.sh
fi

mkdir -p certs
PUBLIC_IP="${AX_PUBLIC_IP:-$(hostname -I | awk '{print $1}')}"
if [ ! -f certs/cert.pem ] || [ ! -f certs/key.pem ]; then
  openssl req -x509 -newkey rsa:2048 -nodes \
    -keyout certs/key.pem -out certs/cert.pem -days 365 \
    -subj "/CN=ax-meeting" \
    -addext "subjectAltName=IP:${PUBLIC_IP},DNS:localhost"
  echo "generated self-signed certificate for ${PUBLIC_IP}"
fi

cp deploy/ax-meeting.service deploy/ax-meeting-https.service /etc/systemd/system/
if [ "$PWD" != "/opt/ax-meeting" ]; then
  mkdir -p /opt
  ln -sfn "$PWD" /opt/ax-meeting
fi
systemctl daemon-reload
systemctl enable --now ax-meeting.service ax-meeting-https.service
systemctl --no-pager --lines=0 status ax-meeting.service ax-meeting-https.service || true

echo
echo "AX Meeting:"
echo "  HTTP : http://${PUBLIC_IP}:8095/"
echo "  HTTPS: https://${PUBLIC_IP}:8096/"
