from __future__ import annotations

import base64
import io
import re
import threading
import time
from dataclasses import dataclass
from typing import Callable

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
                 speaker_encoder=None, health_ttl: float | None = None):
        self.base_url = (base_url or settings.moss_base).rstrip("/")
        self.timeout = timeout
        self.speaker_encoder = speaker_encoder
        self.health_ttl = settings.moss_health_ttl if health_ttl is None else float(health_ttl)
        self._local = threading.local()
        self._avail_lock = threading.Lock()
        self._available: bool = False
        self._available_at: float = 0.0

    def _get_session(self) -> requests.Session:
        session = getattr(self._local, "session", None)
        if session is None:
            session = requests.Session()
            self._local.session = session
        return session

    def available(self, force: bool = False) -> bool:
        now = time.time()
        if not force and self._available_at and (now - self._available_at) < self.health_ttl:
            return self._available
        with self._avail_lock:
            now = time.time()
            if not force and self._available_at and (now - self._available_at) < self.health_ttl:
                return self._available
            try:
                resp = self._get_session().get(f"{self.base_url}/health", timeout=3)
                self._available = resp.status_code == 200
            except Exception:
                self._available = False
            self._available_at = now
            return self._available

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
        resp = self._get_session().post(
            f"{self.base_url}/v1/chat/completions", json=payload, timeout=self.timeout
        )
        resp.raise_for_status()
        content = resp.json()["choices"][0]["message"]["content"]
        return self.parse(content)

    def _plan_chunks(self, audio: np.ndarray, sr: int) -> list[tuple[int, int]]:
        """Plan chunk sample boundaries, preferring VAD silence points near chunk end."""
        n = len(audio)
        chunk_samples = max(1, int(settings.moss_chunk_seconds * sr))
        min_tail = max(1, int(0.3 * sr))
        search_window_s = min(30.0, settings.moss_chunk_seconds * 0.25)
        bounds: list[tuple[int, int]] = []
        start = 0
        while start < n:
            if n - start <= chunk_samples:
                if n - start >= min_tail or not bounds:
                    bounds.append((start, n))
                break
            target_end = start + chunk_samples
            end = target_end
            if self.speaker_encoder is not None and hasattr(self.speaker_encoder, "find_silence_split"):
                target_s = target_end / sr
                search_start_s = max(start / sr + 10.0, target_s - search_window_s)
                if search_start_s < target_s:
                    split_s = self.speaker_encoder.find_silence_split(
                        audio, sr, search_start_s, target_s
                    )
                    candidate = int(round(split_s * sr))
                    if start + min_tail < candidate <= target_end:
                        end = candidate
            bounds.append((start, end))
            start = end
        return bounds

    def transcribe_audio(
        self,
        audio: np.ndarray,
        sr: int,
        progress_cb: Callable[[int, int], None] | None = None,
    ) -> list[MossSegment]:
        """Transcribe arbitrary-length audio, chunking at MOSS's limit."""
        if audio.size == 0:
            return []
        duration = len(audio) / sr
        if duration <= settings.moss_max_seconds:
            segs = self.transcribe(audio, sr)
            if progress_cb:
                progress_cb(1, 1)
            return segs

        bounds = self._plan_chunks(audio, sr)
        total = len(bounds)
        all_segments: list[MossSegment] = []
        for chunk_index, (start, end) in enumerate(bounds):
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
            if progress_cb:
                progress_cb(chunk_index + 1, total)

        if self.speaker_encoder is not None and len(all_segments) > 1:
            all_segments = self._match_speakers(all_segments, audio, sr)
        return all_segments

    @staticmethod
    def _extract_segment_wav(audio: np.ndarray, sr: int, start_s: float, end_s: float) -> np.ndarray:
        n = len(audio)
        s = max(0, min(n, int(start_s * sr)))
        e = max(s, min(n, int(end_s * sr)))
        if e - s > int(3.0 * sr):
            mid = (s + e) // 2
            s = max(0, mid - int(1.5 * sr))
            e = min(n, mid + int(1.5 * sr))
        if e - s < int(0.3 * sr):
            e = min(n, s + int(0.3 * sr))
            if e - s < int(0.3 * sr):
                s = max(0, e - int(0.3 * sr))
        return audio[s:e].astype(np.float32)

    def match_segments(
        self,
        segments: list[MossSegment],
        audio: np.ndarray,
        sr: int,
        centroids: list[np.ndarray],
        labels: list[str],
        audio_offset: float = 0.0,
    ) -> tuple[list[MossSegment], list[np.ndarray], list[str]]:
        """Match per-window MOSS speaker labels to existing global speakers."""
        if not segments or self.speaker_encoder is None or audio.size == 0:
            return segments, centroids, labels

        groups: dict[str, list[int]] = {}
        for i, seg in enumerate(segments):
            groups.setdefault(seg.speaker, []).append(i)

        # Sample at most moss_speaker_match_samples segments per local speaker
        # to keep ARM CPU CAM++ latency low during rolling live updates.
        max_samples = max(1, int(settings.moss_speaker_match_samples))
        sampled: list[int] = []
        group_samples: dict[str, list[int]] = {}
        for local, idxs in groups.items():
            step = max(1, len(idxs) // max_samples)
            chosen = idxs[::step][:max_samples]
            group_samples[local] = chosen
            sampled.extend(chosen)

        wavs = [
            self._extract_segment_wav(
                audio, sr, segments[i].start - audio_offset, segments[i].end - audio_offset
            )
            for i in sampled
        ]
        X = self.speaker_encoder.embed(wavs)
        embedding_by_index = {seg_index: X[pos] for pos, seg_index in enumerate(sampled)}

        mapping: dict[str, str] = {}
        for local in sorted(groups.keys()):
            idxs = group_samples[local]
            centroid = np.mean([embedding_by_index[i] for i in idxs], axis=0)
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

        wavs = [
            self._extract_segment_wav(audio, sr, segments[i].start, segments[i].end)
            for i in sampled
        ]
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
