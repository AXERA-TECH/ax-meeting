from __future__ import annotations

import re
from typing import Iterable

import requests

from .config import settings


def _timestamp(seconds: float) -> str:
    seconds = max(0, int(seconds))
    return f"{seconds // 60:02d}:{seconds % 60:02d}"


def format_transcript(transcript: Iterable[dict]) -> str:
    lines = []
    for turn in transcript:
        text = (turn.get("text") or "").strip()
        if not text:
            continue
        lines.append(f"[{_timestamp(turn['start'])}] {turn['speaker']}: {text}")
    return "\n".join(lines)


def _split_text(text: str, max_chars: int) -> list[str]:
    if len(text) <= max_chars:
        return [text]
    chunks: list[str] = []
    current: list[str] = []
    length = 0
    for line in text.splitlines(keepends=True):
        if length + len(line) > max_chars and current:
            chunks.append("".join(current))
            current = []
            length = 0
        current.append(line)
        length += len(line)
    if current:
        chunks.append("".join(current))
    return chunks


class QwenLLMClient:
    """Qwen3.5-4B client for meeting summary / action items."""

    def __init__(self, base_url: str | None = None, model: str | None = None,
                 timeout: float = 300.0):
        self.base_url = (base_url or settings.llm_base).rstrip("/")
        self.model = model or settings.llm_model
        self.timeout = timeout
        self._model_id: str | None = None
        self._session = requests.Session()

    def _resolve_model(self) -> str:
        if self._model_id:
            return self._model_id
        try:
            resp = self._session.get(f"{self.base_url}/v1/models", timeout=10)
            resp.raise_for_status()
            data = resp.json().get("data") or []
            if data and data[0].get("id"):
                self._model_id = str(data[0]["id"])
                return self._model_id
        except Exception:
            pass
        self._model_id = self.model
        return self._model_id

    def _chat(self, prompt: str, max_tokens: int = 1024) -> str:
        payload = {
            "model": self._resolve_model(),
            "messages": [
                {"role": "system", "content": "你是会议助理，擅长把会议转写整理成结构化纪要。"},
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.3,
            "top_p": 0.8,
            "max_tokens": max_tokens,
            "stream": False,
        }
        resp = self._session.post(
            f"{self.base_url}/v1/chat/completions", json=payload, timeout=self.timeout
        )
        resp.raise_for_status()
        data = resp.json()
        return (data["choices"][0]["message"]["content"] or "").strip()

    @staticmethod
    def _prompt(transcript_text: str) -> str:
        return (
            "请根据下面的会议转写，输出一份结构化会议纪要。\n"
            "要求：\n"
            "## 会议摘要\n- 3 到 5 条要点\n"
            "## 行动项\n- 负责人 / 时间 / 事项（如果转写里提到）\n"
            "## 待确认\n- 需要确认或补充的问题\n\n"
            "只基于转写内容，不要编造。转写如下：\n\n"
            f"{transcript_text}"
        )

    def summarize(self, transcript: Iterable[dict], max_chars: int = 12000) -> str:
        transcript_text = format_transcript(transcript)
        if not transcript_text.strip():
            return "没有可总结的转写内容。"
        try:
            if len(transcript_text) <= max_chars:
                return self._chat(self._prompt(transcript_text))
            chunks = _split_text(transcript_text, max_chars)
            partial = [self._chat(self._prompt(chunk)) for chunk in chunks]
            combined = "\n\n".join(partial)
            final_prompt = (
                "下面是同一场会议分段生成的纪要，请合并成一份最终纪要，"
                "保留所有行动项和待确认问题，去重，不要编造：\n\n"
                f"{combined}"
            )
            return self._chat(final_prompt)
        except Exception as exc:
            return f"纪要生成失败：{exc}"
