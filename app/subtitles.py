from __future__ import annotations

from typing import Iterable


def srt_timestamp(seconds: float) -> str:
    """Format seconds as SRT HH:MM:SS,mmm."""
    ms = max(0, int(round(float(seconds or 0) * 1000)))
    hours, rem = divmod(ms, 3600000)
    minutes, rem = divmod(rem, 60000)
    secs, millis = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


def build_srt(transcript: Iterable[dict]) -> str:
    """Build a speaker-labelled SRT subtitle document from transcript turns."""
    blocks: list[str] = []
    for index, turn in enumerate(transcript or [], start=1):
        start = float(turn.get("start") or 0)
        end = float(turn.get("end") or 0)
        if end <= start:
            end = start + 3.0
        speaker = turn.get("speaker")
        prefix = f"{speaker}: " if speaker else ""
        text = (turn.get("text") or "").strip()
        if not text:
            continue
        blocks.append(
            f"{len(blocks) + 1}\n"
            f"{srt_timestamp(start)} --> {srt_timestamp(end)}\n"
            f"{prefix}{text}\n"
        )
    return "\n".join(blocks)
