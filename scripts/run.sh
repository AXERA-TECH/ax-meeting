#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
source .venv/bin/activate
export OMP_NUM_THREADS="${OMP_NUM_THREADS:-4}"
export MKL_NUM_THREADS="${MKL_NUM_THREADS:-4}"
export OPENBLAS_NUM_THREADS="${OPENBLAS_NUM_THREADS:-4}"
export AX_ASR_CHUNK_SECONDS="${AX_ASR_CHUNK_SECONDS:-5}"
exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8095}"
