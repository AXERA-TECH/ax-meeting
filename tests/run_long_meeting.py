from __future__ import annotations

"""Upload a long meeting, poll the job, and sample device memory/NPU.

Usage:
    python tests/run_long_meeting.py tests/data/meeting_30min.wav [num_speakers]
"""

import json
import os
import sys
import time
from pathlib import Path

import requests

BASE = os.environ.get("AX_MEETING_BASE", "http://127.0.0.1:8095")


def main() -> None:
    path = Path(sys.argv[1] if len(sys.argv) > 1 else "tests/data/meeting_30min.wav")
    speakers = int(sys.argv[2]) if len(sys.argv) > 2 else 2
    with path.open("rb") as handle:
        resp = requests.post(
            f"{BASE}/api/meetings",
            files={"file": (path.name, handle, "audio/wav")},
            data={"num_speakers": speakers},
            timeout=300,
        )
    resp.raise_for_status()
    job = resp.json()
    print("job:", job, flush=True)

    peak = {"cmm_kb": 0, "os_kb": 0, "npu": 0.0, "cpu_load": 0.0}
    started = time.time()
    last_status = ""
    while True:
        try:
            dev = requests.get(f"{BASE}/api/device", timeout=3).json()
            peak["cmm_kb"] = max(peak["cmm_kb"], (dev.get("cmm") or {}).get("used_kb", 0))
            peak["os_kb"] = max(peak["os_kb"], (dev.get("mem") or {}).get("used_kb", 0))
            peak["npu"] = max(peak["npu"], (dev.get("npu") or {}).get("util_avg") or 0.0)
            peak["cpu_load"] = max(peak["cpu_load"], (dev.get("load") or {}).get("1") or 0.0)
        except Exception:
            pass
        job_state = requests.get(f"{BASE}/api/meetings/{job['job_id']}", timeout=10).json()
        status = job_state.get("status")
        line = f"{status} {job_state.get('progress')}% {job_state.get('message')}"
        if line != last_status:
            print(f"[{time.time()-started:6.1f}s] {line}", flush=True)
            last_status = line
        if status in ("done", "error"):
            break
        time.sleep(2)

    result = job_state.get("result") or {}
    report = {
        "file": path.name,
        "duration": result.get("duration"),
        "speakers": result.get("speakers"),
        "turns": len(result.get("transcript") or []),
        "timings": result.get("timings"),
        "status": status,
        "error": job_state.get("error"),
        "wall_seconds": round(time.time() - started, 2),
        "peak_cmm_gib": round(peak["cmm_kb"] / 1024 / 1024, 2),
        "peak_os_gib": round(peak["os_kb"] / 1024 / 1024, 2),
        "peak_npu_util": peak["npu"],
        "peak_cpu_load1": peak["cpu_load"],
    }
    out = Path("tests") / f"long_{path.stem}.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    main()
