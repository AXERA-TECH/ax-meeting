from __future__ import annotations

import json
import sys

from app.pipeline import MeetingPipeline


def main() -> None:
    path = sys.argv[1] if len(sys.argv) > 1 else "tests/data/meeting_2spk.wav"
    speakers = int(sys.argv[2]) if len(sys.argv) > 2 else 2
    pipeline = MeetingPipeline()
    result = pipeline.process(
        path,
        speakers,
        progress_cb=lambda stage, progress, message: print(f"[{progress:3d}%] {stage}: {message}", flush=True),
    )
    print("\n=== RESULT ===")
    print(json.dumps(result, ensure_ascii=False, indent=2)[:12000])


if __name__ == "__main__":
    main()
