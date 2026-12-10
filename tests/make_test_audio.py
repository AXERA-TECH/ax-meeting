"""Create a 2-speaker test meeting audio from VoxWeft voice samples."""
from __future__ import annotations

import os
import numpy as np
import soundfile as sf
from scipy.signal import resample_poly

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SAMPLES = os.environ.get(
    "VOXWEFT_SAMPLES",
    os.path.join(ROOT, "tests", "data", "voices"),
)
OUT = os.path.join(ROOT, "tests", "data", "meeting_2spk.wav")
SR = 16000


def load(name: str) -> np.ndarray:
    audio, sr = sf.read(os.path.join(SAMPLES, name), dtype="float32")
    if audio.ndim > 1:
        audio = audio.mean(axis=1)
    if sr != SR:
        from math import gcd
        g = gcd(int(sr), SR)
        audio = resample_poly(audio, SR // g, sr // g)
    return audio


def main() -> None:
    zh = load("zh_src.wav")
    en = load("en_src.wav")
    silence = np.zeros(int(0.8 * SR), dtype=np.float32)
    audio = np.concatenate([zh, silence, en, silence, zh, silence])
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    sf.write(OUT, audio, SR, subtype="PCM_16")
    print(f"wrote {OUT} duration={len(audio)/SR:.2f}s")


if __name__ == "__main__":
    main()
