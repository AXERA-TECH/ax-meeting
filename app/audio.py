from __future__ import annotations

import shutil
import subprocess
from math import gcd
from typing import Iterator

import numpy as np
import soundfile as sf
from scipy.signal import resample_poly


def probe_audio_duration(path: str) -> float:
    """Return audio duration in seconds, using soundfile with ffprobe fallback."""
    try:
        info = sf.info(path)
        return info.frames / info.samplerate if info.samplerate else 0.0
    except Exception as sf_exc:
        ffprobe = shutil.which("ffprobe")
        if not ffprobe:
            raise sf_exc
        proc = subprocess.run(
            [
                ffprobe,
                "-v", "error",
                "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1",
                path,
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        if proc.returncode != 0:
            raise RuntimeError(proc.stderr.strip() or str(sf_exc)) from sf_exc
        raw = (proc.stdout or "").strip()
        try:
            return max(0.0, float(raw))
        except ValueError as val_exc:
            raise RuntimeError(f"无法解析音频时长：{raw!r}") from val_exc


def _load_via_ffmpeg(path: str, target_sr: int) -> np.ndarray:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("当前格式需要 ffmpeg 解码，但系统未安装 ffmpeg")
    proc = subprocess.run(
        [
            ffmpeg,
            "-nostdin",
            "-v", "error",
            "-i", path,
            "-f", "f32le",
            "-acodec", "pcm_f32le",
            "-ac", "1",
            "-ar", str(int(target_sr)),
            "pipe:1",
        ],
        capture_output=True,
        timeout=300,
    )
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"ffmpeg 解码失败：{err or proc.returncode}")
    return np.frombuffer(proc.stdout, dtype=np.float32).copy()


def load_audio(path: str, target_sr: int = 16000) -> tuple[np.ndarray, int]:
    """Load audio as mono float32 at target_sr (soundfile with ffmpeg fallback)."""
    try:
        audio, sr = sf.read(path, dtype="float32", always_2d=True)
        audio = audio.mean(axis=1)
        if sr != target_sr:
            g = gcd(int(sr), int(target_sr))
            audio = resample_poly(audio, target_sr // g, sr // g)
    except Exception:
        audio = _load_via_ffmpeg(path, target_sr)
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
