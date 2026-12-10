from __future__ import annotations

import logging
import os
import threading
from dataclasses import dataclass
from typing import Iterable

import numpy as np
import torch
from sklearn.cluster import SpectralClustering
from silero_vad import get_speech_timestamps, load_silero_vad

logger = logging.getLogger(__name__)

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_CAMPPLUS_DIR = os.path.join(_PROJECT_ROOT, "models", "campplus")

torch.set_num_threads(4)
try:
    torch.set_num_interop_threads(1)
except RuntimeError:
    pass


@dataclass
class SpeakerSegment:
    start: float
    end: float
    speaker: str

    def as_dict(self) -> dict:
        return {"start": self.start, "end": self.end, "speaker": self.speaker}


class SpeakerDiarizer:
    """Silero VAD + CAM++ (ModelScope) speaker embeddings + spectral clustering.

    Pipeline: Silero speech regions -> 1.5 s overlapping windows -> CAM++
    embeddings -> spectral clustering (fixed k or eigengap estimate) -> turns.
    """

    def __init__(self, device: str = "cpu", window: float = 1.5, hop: float = 0.75):
        self.device = device
        self.window = window
        self.hop = hop
        self._pipeline = None
        self._pipeline_lock = threading.Lock()
        self._vad_model = None

    def _get_pipeline(self):
        if self._pipeline is None:
            with self._pipeline_lock:
                if self._pipeline is None:
                    from modelscope.pipelines import pipeline
                    # Prefer the vendored model; fall back to ModelScope only
                    # when the local directory is missing (e.g. fresh clone).
                    model = (
                        _CAMPPLUS_DIR
                        if os.path.isfile(os.path.join(_CAMPPLUS_DIR, "configuration.json"))
                        else "iic/speech_campplus_sv_zh-cn_16k-common"
                    )
                    self._pipeline = pipeline("speaker-verification", model)
        return self._pipeline

    def _get_vad(self):
        if self._vad_model is None:
            self._vad_model = load_silero_vad()
        return self._vad_model

    def _vad_segments(self, audio: np.ndarray, sr: int) -> list[tuple[float, float]]:
        if sr != 16000:
            raise ValueError("Silero VAD expects 16 kHz audio")
        timestamps = get_speech_timestamps(
            torch.from_numpy(audio.astype(np.float32)),
            self._get_vad(),
            threshold=0.5,
            sampling_rate=sr,
            min_speech_duration_ms=250,
            speech_pad_ms=30,
            return_seconds=True,
        )
        return [(float(seg["start"]), float(seg["end"])) for seg in timestamps]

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

    def embed(self, wavs: list[np.ndarray]) -> np.ndarray:
        """Return normalized CAM++ embeddings for a list of mono waveforms."""
        if not wavs:
            return np.zeros((0, 192), dtype=np.float64)
        result = self._get_pipeline()(wavs, output_emb=True)
        X = np.asarray(result["embs"], dtype=np.float64)
        X = X / np.clip(np.linalg.norm(X, axis=1, keepdims=True), 1e-9, None)
        return X

    @staticmethod
    def _estimate_speakers(embeddings: np.ndarray, max_speakers: int = 8) -> int:
        """Estimate speaker count with the eigengap of the normalized Laplacian."""
        if len(embeddings) <= 1:
            return 1
        sim = np.clip(embeddings @ embeddings.T, 0.0, 1.0)
        degree = np.maximum(sim.sum(axis=1), 1e-9)
        inv_sqrt = np.diag(1.0 / np.sqrt(degree))
        laplacian = np.eye(len(sim)) - inv_sqrt @ sim @ inv_sqrt
        eig = np.sort(np.linalg.eigvalsh(laplacian))
        n = min(max_speakers, len(embeddings) - 1)
        gaps = np.diff(eig[: n + 1])
        if len(gaps) == 0:
            return 1
        return int(np.argmax(gaps) + 1)

    def diarize(self, audio: np.ndarray, sr: int,
                num_speakers: int | None = None) -> list[SpeakerSegment]:
        segments = self._vad_segments(audio, sr)
        if not segments:
            return [SpeakerSegment(0.0, len(audio) / sr, "SPEAKER_00")]

        windows: list[np.ndarray] = []
        times: list[tuple[float, float]] = []
        for start, end, window in self._windows(audio, sr, segments):
            if window.size and float(np.sqrt(np.mean(window * window))) > 1e-4:
                windows.append(window.astype(np.float32))
                times.append((start, end))
        if not windows:
            return [SpeakerSegment(0.0, len(audio) / sr, "SPEAKER_00")]

        result = self._get_pipeline()(windows, output_emb=True)
        X = np.asarray(result["embs"], dtype=np.float64)
        X = X / np.clip(np.linalg.norm(X, axis=1, keepdims=True), 1e-9, None)

        if num_speakers is None or num_speakers < 1:
            k = self._estimate_speakers(X)
        else:
            k = min(int(num_speakers), len(X))
        k = max(1, k)

        if k == 1:
            labels = np.zeros(len(X), dtype=int)
        else:
            affinity = np.clip(X @ X.T, 0.0, 1.0)
            labels = SpectralClustering(
                n_clusters=k,
                affinity="precomputed",
                assign_labels="kmeans",
                random_state=0,
            ).fit_predict(affinity)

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


# Backward-compatible alias used by older scripts/tests.
ResemblyzerDiarizer = SpeakerDiarizer
