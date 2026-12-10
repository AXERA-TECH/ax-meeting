#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
source .venv/bin/activate
mkdir -p certs
PUBLIC_IP="${AX_PUBLIC_IP:-$(hostname -I | awk '{print $1}')}"
if [ ! -f certs/cert.pem ] || [ ! -f certs/key.pem ]; then
  openssl req -x509 -newkey rsa:2048 -nodes \
    -keyout certs/key.pem -out certs/cert.pem -days 365 \
    -subj "/CN=ax-meeting" \
    -addext "subjectAltName=IP:${PUBLIC_IP},DNS:localhost"
fi
export OMP_NUM_THREADS="${OMP_NUM_THREADS:-4}"
export MKL_NUM_THREADS="${MKL_NUM_THREADS:-4}"
export OPENBLAS_NUM_THREADS="${OPENBLAS_NUM_THREADS:-4}"
export AX_ASR_CHUNK_SECONDS="${AX_ASR_CHUNK_SECONDS:-5}"
export AX_ASR_BASE="${AX_ASR_BASE:-http://127.0.0.1:18081}"
export AX_LLM_BASE="${AX_LLM_BASE:-http://127.0.0.1:18082}"
export AX_MOSS_BASE="${AX_MOSS_BASE:-http://127.0.0.1:18085}"
export AX_USE_MOSS="${AX_USE_MOSS:-1}"
export AX_LIVE_CHUNK_SECONDS="${AX_LIVE_CHUNK_SECONDS:-2}"
export AX_LIVE_DIARIZE_INTERVAL="${AX_LIVE_DIARIZE_INTERVAL:-15}"
exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8096}" \
  --ssl-certfile certs/cert.pem --ssl-keyfile certs/key.pem
