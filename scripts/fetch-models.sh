#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
source .venv/bin/activate
python - <<'PY'
import os
import shutil
from modelscope.hub.snapshot_download import snapshot_download

src = snapshot_download("iic/speech_campplus_sv_zh-cn_16k-common")
dst = "models/campplus"
os.makedirs(dst, exist_ok=True)
for name in ("campplus_cn_common.bin", "config.yaml", "configuration.json", "README.md"):
    shutil.copyfile(os.path.join(src, name), os.path.join(dst, name))
print("CAM++ model ready:", os.path.abspath(dst))
PY
