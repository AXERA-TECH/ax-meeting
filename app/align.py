from __future__ import annotations

from typing import Iterable


def align_segments(asr_segments: Iterable, speaker_segments: Iterable) -> list[dict]:
    """Assign each ASR segment to the speaker with the largest time overlap."""
    speakers = list(speaker_segments)
    result: list[dict] = []
    for seg in asr_segments:
        best = None
        best_overlap = 0.0
        for spk in speakers:
            overlap = min(seg.end, spk.end) - max(seg.start, spk.start)
            if overlap > best_overlap:
                best_overlap = overlap
                best = spk
        if best is not None and best_overlap > 0:
            speaker = best.speaker
        elif speakers:
            # ASR chunk falls in a short gap between diarization turns:
            # inherit the nearest speaker instead of dropping it to UNKNOWN.
            nearest = min(
                speakers,
                key=lambda spk: min(abs(seg.start - spk.end), abs(spk.start - seg.end)),
            )
            speaker = nearest.speaker
        else:
            speaker = "UNKNOWN"
        result.append({
            "start": float(seg.start),
            "end": float(seg.end),
            "speaker": speaker,
            "text": seg.text.strip(),
        })
    return result


def merge_turns(transcript: Iterable[dict], max_gap: float = 0.5) -> list[dict]:
    """Merge consecutive turns from the same speaker separated by a short gap."""
    merged: list[dict] = []
    for turn in transcript:
        if not turn.get("text"):
            continue
        if (merged and turn["speaker"] == merged[-1]["speaker"]
                and turn["start"] - merged[-1]["end"] <= max_gap):
            merged[-1]["end"] = turn["end"]
            merged[-1]["text"] = (merged[-1]["text"] + " " + turn["text"]).strip()
        else:
            merged.append(dict(turn))
    return merged
