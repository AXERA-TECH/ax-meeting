from __future__ import annotations

from math import gcd
from typing import Iterator

import numpy as np
import soundfile as sf
from scipy.signal import resample_poly


def load_audio(path: str, target_sr: int = 16000) -> tuple[np.ndarray, int]:
    """Load any libsndfile-supported audio as mono float32 at target_sr."""
    audio, sr = sf.read(path, dtype="float32", always_2d=True)
    audio = audio.mean(axis=1)
    if sr != target_sr:
        g = gcd(int(sr), int(target_sr))
        audio = resample_poly(audio, target_sr // g, sr // g)
    audio = np.nan_to_num(audio).astype(np.float32)
    peak = float(np.max(np.abs(audio))) if audio.size else 0.0
    if peak > 1.0:
        audio = audio / peak
    return audio, int(target_sr)


def iter_chunks(
    audio: np.ndarray,
    sr: int,
    chunk_seconds: float = 15.0,
    overlap: float = 0.0,
) -> Iterator[tuple[int, int, np.ndarray]]:
    """Yield (start_sample, end_sample, chunk) over the audio."""
    chunk = max(1, int(chunk_seconds * sr))
    hop = max(1, int((chunk_seconds - overlap) * sr))
    n = len(audio)
    start = 0
    while start < n:
        end = min(n, start + chunk)
        if end - start < max(1, int(0.3 * sr)):
            break
        yield start, end, audio[start:end]
        if end >= n:
            break
        start += hop
