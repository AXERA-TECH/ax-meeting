from __future__ import annotations

import base64
import io
import re
from dataclasses import dataclass

import numpy as np
import requests
import soundfile as sf

from .config import settings

_PROMPT = (
    "\n请将音频转写为文本，每一段需以起始时间戳和说话人编号（[S01]、[S02]、[S03]…）开头，"
    "正文为对应的语音内容，并在段末标注结束时间戳，以清晰标明该段语音范围。"
)
_SYSTEM = "You are a helpful assistant."
_SEGMENT_RE = re.compile(
    r"\[(\d+(?:\.\d+)?)\]\[(S\d+)\](.*?)\[(\d+(?:\.\d+)?)\]",
    re.S,
)


@dataclass
class MossSegment:
    start: float
    end: float
    speaker: str
    text: str
    chunk: int = 0

    def as_dict(self) -> dict:
        return {
            "start": self.start,
            "end": self.end,
            "speaker": self.speaker,
            "text": self.text,
        }


class MossClient:
    """Client for the AX8860 MOSS-Transcribe-Diarize llama.cpp server.

    MOSS returns one string of segments:
        [0.29][S01]content[5.32][5.32][S01]content[8.21]...

    Long audio is split into chunks (default 8 min).  MOSS speaker labels
    are local to each chunk; cross-chunk labels are matched with CAM++
    embeddings from the SpeakerDiarizer.
    """

    def __init__(self, base_url: str | None = None, timeout: float = 900.0,
                 speaker_encoder=None):
        self.base_url = (base_url or settings.moss_base).rstrip("/")
        self.timeout = timeout
        self.speaker_encoder = speaker_encoder
        self._session = requests.Session()
        self._available: bool | None = None

    def available(self) -> bool:
        if self._available is None:
            try:
                resp = self._session.get(f"{self.base_url}/health", timeout=3)
                self._available = resp.status_code == 200
            except Exception:
                self._available = False
        return bool(self._available)

    @staticmethod
    def _wav_base64(audio: np.ndarray, sr: int) -> str:
        pcm16 = (np.clip(audio, -1.0, 1.0) * 32767.0).astype(np.int16)
        buf = io.BytesIO()
        sf.write(buf, pcm16, sr, format="WAV", subtype="PCM_16")
        return base64.b64encode(buf.getvalue()).decode("ascii")

    @staticmethod
    def parse(content: str) -> list[MossSegment]:
        segments: list[MossSegment] = []
        for match in _SEGMENT_RE.finditer(content or ""):
            start, speaker, text, end = match.groups()
            text = (text or "").strip()
            if text:
                segments.append(
                    MossSegment(float(start), float(end), speaker, text)
                )
        if not segments:
            text = (content or "").strip()
            if text:
                segments.append(MossSegment(0.0, 0.0, "S01", text))
        return segments

    def transcribe(self, audio: np.ndarray, sr: int) -> list[MossSegment]:
        payload = {
            "temperature": 0,
            "top_k": 1,
            "max_tokens": 6000,
            "messages": [
                {"role": "system", "content": _SYSTEM},
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "input_audio",
                            "input_audio": {
                                "data": self._wav_base64(audio, sr),
                                "format": "wav",
                            },
                        },
                        {"type": "text", "text": _PROMPT},
                    ],
                },
            ],
        }
        resp = self._session.post(
            f"{self.base_url}/v1/chat/completions", json=payload, timeout=self.timeout
        )
        resp.raise_for_status()
        content = resp.json()["choices"][0]["message"]["content"]
        return self.parse(content)

    def transcribe_audio(self, audio: np.ndarray, sr: int) -> list[MossSegment]:
        """Transcribe arbitrary-length audio, chunking at MOSS's limit."""
        duration = len(audio) / sr
        if duration <= settings.moss_max_seconds:
            return self.transcribe(audio, sr)

        chunk_samples = max(1, int(settings.moss_chunk_seconds * sr))
        all_segments: list[MossSegment] = []
        chunk_index = 0
        start = 0
        while start < len(audio):
            end = min(len(audio), start + chunk_samples)
            if end - start < int(1.0 * sr):
                break
            for seg in self.transcribe(audio[start:end], sr):
                all_segments.append(
                    MossSegment(
                        seg.start + start / sr,
                        seg.end + start / sr,
                        seg.speaker,
                        seg.text,
                        chunk_index,
                    )
                )
            chunk_index += 1
            start = end

        if self.speaker_encoder is not None and len(all_segments) > 1:
            all_segments = self._match_speakers(all_segments, audio, sr)
        return all_segments

    def match_segments(self, segments: list[MossSegment], audio: np.ndarray,
                       sr: int, centroids: list[np.ndarray],
                       labels: list[str]) -> tuple[list[MossSegment], list[np.ndarray], list[str]]:
        """Match per-window MOSS speaker labels to existing global speakers."""
        if not segments or self.speaker_encoder is None:
            return segments, centroids, labels
        wavs: list[np.ndarray] = []
        for seg in segments:
            s = int(seg.start * sr)
            e = int(seg.end * sr)
            if e - s > int(3.0 * sr):
                mid = (s + e) // 2
                s = max(0, mid - int(1.5 * sr))
                e = min(len(audio), mid + int(1.5 * sr))
            if e - s < int(0.3 * sr):
                e = min(len(audio), s + int(0.3 * sr))
            wavs.append(audio[s:e].astype(np.float32))

        X = self.speaker_encoder.embed(wavs)
        groups: dict[str, list[int]] = {}
        for i, seg in enumerate(segments):
            groups.setdefault(seg.speaker, []).append(i)

        mapping: dict[str, str] = {}
        for local, idxs in groups.items():
            centroid = X[idxs].mean(axis=0)
            centroid /= max(float(np.linalg.norm(centroid)), 1e-9)
            best_sim = -1.0
            best_j = -1
            for j, gc in enumerate(centroids):
                sim = float(centroid @ gc)
                if sim > best_sim:
                    best_sim = sim
                    best_j = j
            if best_j >= 0 and best_sim >= settings.moss_speaker_match_threshold:
                label = labels[best_j]
                centroids[best_j] = centroids[best_j] + centroid
                centroids[best_j] /= max(float(np.linalg.norm(centroids[best_j])), 1e-9)
            else:
                label = f"S{len(labels) + 1:02d}"
                centroids.append(centroid)
                labels.append(label)
            mapping[local] = label

        for seg in segments:
            seg.speaker = mapping[seg.speaker]
        return segments, centroids, labels

    def _match_speakers(self, segments: list[MossSegment],
                        audio: np.ndarray, sr: int) -> list[MossSegment]:
        """Map per-chunk MOSS speaker labels to global speaker labels."""
        groups: dict[tuple[int, str], list[int]] = {}
        for i, seg in enumerate(segments):
            groups.setdefault((seg.chunk, seg.speaker), []).append(i)

        # Embedding every turn is expensive on the board's ARM CPU.  A handful
        # of samples per (chunk, local speaker) is enough to build a stable
        # centroid for cross-chunk matching.
        max_samples = max(1, int(settings.moss_speaker_match_samples))
        sampled: list[int] = []
        group_samples: dict[tuple[int, str], list[int]] = {}
        for key, idxs in groups.items():
            step = max(1, len(idxs) // max_samples)
            chosen = idxs[::step][:max_samples]
            group_samples[key] = chosen
            sampled.extend(chosen)

        wavs: list[np.ndarray] = []
        for i in sampled:
            seg = segments[i]
            s = int(seg.start * sr)
            e = int(seg.end * sr)
            if e - s > int(3.0 * sr):
                mid = (s + e) // 2
                s = max(0, mid - int(1.5 * sr))
                e = min(len(audio), mid + int(1.5 * sr))
            if e - s < int(0.3 * sr):
                e = min(len(audio), s + int(0.3 * sr))
            wavs.append(audio[s:e].astype(np.float32))

        X = self.speaker_encoder.embed(wavs)
        embedding_by_index = {seg_index: X[pos] for pos, seg_index in enumerate(sampled)}

        global_centroids: list[np.ndarray] = []
        global_labels: list[str] = []
        mapping: dict[tuple[int, str], str] = {}

        for chunk, local in sorted(groups.keys()):
            idxs = group_samples[(chunk, local)]
            centroid = np.mean([embedding_by_index[i] for i in idxs], axis=0)
            centroid /= max(float(np.linalg.norm(centroid)), 1e-9)

            best_sim = -1.0
            best_j = -1
            for j, gc in enumerate(global_centroids):
                sim = float(centroid @ gc)
                if sim > best_sim:
                    best_sim = sim
                    best_j = j

            if best_j >= 0 and best_sim >= settings.moss_speaker_match_threshold:
                label = global_labels[best_j]
                global_centroids[best_j] = global_centroids[best_j] + centroid
                global_centroids[best_j] /= max(
                    float(np.linalg.norm(global_centroids[best_j])), 1e-9
                )
            else:
                label = f"S{len(global_labels) + 1:02d}"
                global_centroids.append(centroid)
                global_labels.append(label)
            mapping[(chunk, local)] = label

        for seg in segments:
            seg.speaker = mapping[(seg.chunk, seg.speaker)]
        return segments
