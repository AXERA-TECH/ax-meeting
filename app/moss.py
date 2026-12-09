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
    """

    def __init__(self, base_url: str | None = None, timeout: float = 900.0):
        self.base_url = (base_url or settings.moss_base).rstrip("/")
        self.timeout = timeout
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
