from __future__ import annotations

import base64
import io
import re
import threading
from dataclasses import dataclass

import numpy as np
import requests
import soundfile as sf

from .audio import iter_chunks
from .config import settings


@dataclass
class ASRSegment:
    start: float
    end: float
    text: str

    def as_dict(self) -> dict:
        return {"start": self.start, "end": self.end, "text": self.text}


class Qwen3ASRClient:
    """Qwen3-ASR-1.7B client for the AX8860 llama-server endpoint.

    The server exposes an OpenAI-compatible /v1/chat/completions with an
    ``input_audio`` content part and returns ``<asr_text>...</asr_text>``.
    """

    def __init__(self, base_url: str | None = None, model: str | None = None,
                 timeout: float = 300.0):
        self.base_url = (base_url or settings.asr_base).rstrip("/")
        self.model = model or settings.asr_model
        self.timeout = timeout
        self._model_id: str | None = None
        self._model_lock = threading.Lock()
        self._local = threading.local()

    def _get_session(self) -> requests.Session:
        session = getattr(self._local, "session", None)
        if session is None:
            session = requests.Session()
            self._local.session = session
        return session

    def _resolve_model(self) -> str:
        if self._model_id:
            return self._model_id
        with self._model_lock:
            if self._model_id:
                return self._model_id
            try:
                resp = self._get_session().get(f"{self.base_url}/v1/models", timeout=10)
                resp.raise_for_status()
                data = resp.json().get("data") or []
                if data and data[0].get("id"):
                    self._model_id = str(data[0]["id"])
                    return self._model_id
            except Exception:
                return self.model
        return self.model

    def transcribe_chunk(self, audio: np.ndarray, sr: int) -> str:
        pcm16 = (np.clip(audio, -1.0, 1.0) * 32767.0).astype(np.int16)
        buf = io.BytesIO()
        sf.write(buf, pcm16, sr, format="WAV", subtype="PCM_16")
        encoded = base64.b64encode(buf.getvalue()).decode("ascii")
        payload = {
            "model": self._resolve_model(),
            "messages": [{
                "role": "user",
                "content": [{
                    "type": "input_audio",
                    "input_audio": {"format": "wav", "data": encoded},
                }],
            }],
            "temperature": 0,
            "max_tokens": 512,
            "stream": False,
        }
        resp = self._get_session().post(
            f"{self.base_url}/v1/chat/completions", json=payload, timeout=self.timeout
        )
        resp.raise_for_status()
        data = resp.json()
        content = data["choices"][0]["message"]["content"]
        _, sep, text = content.partition("<asr_text>")
        text = (text if sep else content).strip()
        text = re.sub(r"^language\s+[^<\n]+", "", text, flags=re.IGNORECASE).strip()
        return text

    def transcribe(self, audio: np.ndarray, sr: int, progress_cb=None,
                   on_segment=None) -> list[ASRSegment]:
        chunks = list(iter_chunks(audio, sr, settings.chunk_seconds, 0.0))
        segments: list[ASRSegment] = []
        for i, (start, end, chunk) in enumerate(chunks):
            text = self.transcribe_chunk(chunk, sr)
            if text:
                segment = ASRSegment(start / sr, end / sr, text)
                segments.append(segment)
                if on_segment:
                    on_segment(segment)
            if progress_cb:
                progress_cb(i + 1, len(chunks))
        return segments
