from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from typing import Iterable

import numpy as np
import webrtcvad
from sklearn.cluster import AgglomerativeClustering

logger = logging.getLogger(__name__)


@dataclass
class SpeakerSegment:
    start: float
    end: float
    speaker: str

    def as_dict(self) -> dict:
        return {"start": self.start, "end": self.end, "speaker": self.speaker}


class ResemblyzerDiarizer:
    """Lightweight CPU speaker diarization.

    Pipeline: webrtcvad speech regions -> 1.5 s overlapping windows ->
    Resemblyzer embeddings -> agglomerative clustering -> speaker turns.
    """

    def __init__(self, device: str = "cpu", window: float = 1.5, hop: float = 0.75):
        self.device = device
        self.window = window
        self.hop = hop
        self._encoder = None
        self._encoder_lock = threading.Lock()

    def _get_encoder(self):
        if self._encoder is None:
            with self._encoder_lock:
                if self._encoder is None:
                    import torch
                    torch.set_num_threads(4)
                    torch.set_num_interop_threads(1)
                    from resemblyzer import VoiceEncoder
                    self._encoder = VoiceEncoder(device=self.device, verbose=False)
        return self._encoder

    @staticmethod
    def _vad_segments(audio: np.ndarray, sr: int) -> list[tuple[float, float]]:
        vad = webrtcvad.Vad(3)
        frame_ms = 30
        frame_len = int(sr * frame_ms / 1000)
        pcm16 = (np.clip(audio, -1.0, 1.0) * 32767.0).astype(np.int16)
        speech = []
        for start in range(0, len(pcm16) - frame_len + 1, frame_len):
            frame = pcm16[start:start + frame_len].tobytes()
            speech.append(vad.is_speech(frame, sr))

        segments: list[tuple[float, float]] = []
        start_t: float | None = None
        for i, is_speech in enumerate(speech):
            t0 = i * frame_ms / 1000.0
            if is_speech and start_t is None:
                start_t = t0
            elif not is_speech and start_t is not None:
                segments.append((start_t, t0))
                start_t = None
        if start_t is not None:
            segments.append((start_t, len(speech) * frame_ms / 1000.0))

        # merge short gaps, then drop very short regions
        merged: list[tuple[float, float]] = []
        for seg in segments:
            if merged and seg[0] - merged[-1][1] < 0.3:
                merged[-1] = (merged[-1][0], seg[1])
            else:
                merged.append(seg)
        return [(a, b) for a, b in merged if b - a >= 0.5]

    def _windows(self, audio: np.ndarray, sr: int,
                 segments: Iterable[tuple[float, float]]) -> Iterable[tuple[float, float, np.ndarray]]:
        win = int(self.window * sr)
        hop = int(self.hop * sr)
        for a, b in segments:
            start = int(a * sr)
            end = int(b * sr)
            length = end - start
            if length <= win:
                if length >= int(0.3 * sr):
                    yield start / sr, end / sr, audio[start:end]
                continue
            pos = start
            while pos + win <= end:
                yield pos / sr, (pos + win) / sr, audio[pos:pos + win]
                pos += hop
            if pos < end:
                tail_start = max(start, end - win)
                yield tail_start / sr, end / sr, audio[tail_start:end]

    @staticmethod
    def _estimate_speakers(embeddings: np.ndarray, max_speakers: int = 8) -> int:
        if len(embeddings) <= 2:
            return 1
        from sklearn.metrics import silhouette_score
        best_k, best_score = 1, -1.0
        for k in range(2, min(max_speakers, len(embeddings) - 1) + 1):
            labels = AgglomerativeClustering(
                n_clusters=k, metric="cosine", linkage="average"
            ).fit_predict(embeddings)
            if len(set(labels)) < 2:
                continue
            score = silhouette_score(embeddings, labels, metric="cosine")
            if score > best_score:
                best_k, best_score = k, score
        return best_k if best_score >= 0.15 else 1

    def diarize(self, audio: np.ndarray, sr: int,
                num_speakers: int | None = None) -> list[SpeakerSegment]:
        segments = self._vad_segments(audio, sr)
        if not segments:
            return [SpeakerSegment(0.0, len(audio) / sr, "SPEAKER_00")]

        encoder = self._get_encoder()
        embeddings: list[np.ndarray] = []
        times: list[tuple[float, float]] = []
        for start, end, window in self._windows(audio, sr, segments):
            rms = float(np.sqrt(np.mean(window * window))) if window.size else 0.0
            if rms < 1e-4:
                continue
            try:
                emb = encoder.embed_utterance(window)
            except Exception as exc:
                logger.debug("embedding failed at %.2f-%.2f: %s", start, end, exc)
                continue
            if np.isfinite(emb).all():
                embeddings.append(emb)
                times.append((start, end))

        if not embeddings:
            return [SpeakerSegment(0.0, len(audio) / sr, "SPEAKER_00")]

        X = np.asarray(embeddings, dtype=np.float64)
        X = X / np.clip(np.linalg.norm(X, axis=1, keepdims=True), 1e-9, None)
        if num_speakers is None or num_speakers < 1:
            k = self._estimate_speakers(X)
        else:
            k = min(int(num_speakers), len(X))
        k = max(1, k)
        labels = AgglomerativeClustering(
            n_clusters=k, metric="cosine", linkage="average"
        ).fit_predict(X)

        mapping: dict[int, str] = {}
        stable: list[str] = []
        for label in labels:
            if label not in mapping:
                mapping[label] = f"SPEAKER_{len(mapping):02d}"
            stable.append(mapping[label])

        turns: list[SpeakerSegment] = []
        for (start, end), speaker in zip(times, stable):
            if turns and turns[-1].speaker == speaker and start - turns[-1].end <= self.hop + 0.05:
                turns[-1].end = end
            else:
                turns.append(SpeakerSegment(start, end, speaker))
        return turns
