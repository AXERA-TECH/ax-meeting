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
    print("\n=== RESULT SUMMARY ===")
    print("speakers:", result["speakers"])
    print("turns:", len(result["transcript"]))
    print("timings:", result["timings"])
    print("warnings:", result["warnings"])
    print("summary chars:", len(result["summary"] or ""))
    print("first:", result["transcript"][0] if result["transcript"] else None)
    print("last:", result["transcript"][-1] if result["transcript"] else None)
    print("summary head:", (result["summary"] or "")[:600])


if __name__ == "__main__":
    main()
