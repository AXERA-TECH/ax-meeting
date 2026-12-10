from __future__ import annotations

import asyncio
import os
import time
from typing import Awaitable, Callable

import numpy as np
import torch
from math import gcd
from silero_vad import load_silero_vad, get_speech_timestamps
from scipy.signal import resample_poly

from .align import align_segments, merge_turns
from .asr import ASRSegment
from .config import settings

SendFn = Callable[[dict], Awaitable[None]]


class AudioBuffer:
    """Preallocated mono float32 buffer with amortized growth."""

    def __init__(self, sr: int = 16000, initial_seconds: float = 600.0):
        self.sr = sr
        self.capacity = int(initial_seconds * sr)
        self.data = np.zeros(self.capacity, dtype=np.float32)
        self.size = 0

    def append(self, pcm: np.ndarray) -> None:
        if self.size + len(pcm) > self.capacity:
            new_capacity = max(self.capacity * 2, self.size + len(pcm))
            new_data = np.zeros(new_capacity, dtype=np.float32)
            new_data[: self.size] = self.data[: self.size]
            self.data = new_data
            self.capacity = new_capacity
        self.data[self.size : self.size + len(pcm)] = pcm
        self.size += len(pcm)

    def view(self, start: int = 0, end: int | None = None) -> np.ndarray:
        end = self.size if end is None else min(end, self.size)
        return self.data[start:end]

    @property
    def duration(self) -> float:
        return self.size / self.sr


class LiveSession:
    """One live meeting WebSocket session.

    Client sends 16 kHz mono PCM16 frames.  The session accumulates audio,
    transcribes fixed chunks as they become available, periodically re-runs
    diarization on the accumulated audio, and emits speaker-tagged transcript.
    """

    def __init__(self, asr, diarizer, llm, send: SendFn,
                 num_speakers: int | None = None,
                 chunk_seconds: float | None = None,
                 diarize_interval: float | None = None,
                 sample_rate: int = 16000,
                 moss=None):
        self.asr = asr
        self.diarizer = diarizer
        self.llm = llm
        self._send = send
        self.num_speakers = num_speakers
        self.moss = moss
        self.chunk_seconds = chunk_seconds or float(
            __import__("os").environ.get("AX_LIVE_CHUNK_SECONDS", "2")
        )
        self.diarize_interval = diarize_interval or float(
            __import__("os").environ.get("AX_LIVE_DIARIZE_INTERVAL", "15")
        )
        self.sr = settings.sample_rate
        self.client_sr = int(sample_rate or self.sr)
        self.vad_model = load_silero_vad()
        self.vad_threshold = float(os.environ.get("AX_LIVE_VAD_THRESHOLD", "0.5"))
        self.speech_ratio_threshold = float(os.environ.get("AX_LIVE_SPEECH_RATIO", "0.15"))
        self.min_speech_seconds = float(os.environ.get("AX_LIVE_MIN_SPEECH_SECONDS", "0.3"))
        self.min_rms = float(os.environ.get("AX_LIVE_MIN_RMS", "0.0005"))
        self.buffer = AudioBuffer(self.sr)
        self.processed = 0
        self.last_diarize = 0.0
        self.last_moss = 0.0
        self.last_summary = 0.0
        self.final_transcript: list[dict] = []
        self._live_centroids: list[np.ndarray] = []
        self._live_labels: list[str] = []
        self.moss_live_interval = settings.moss_live_interval
        self.moss_live_window = settings.moss_live_window
        self.summary_interval = settings.summary_interval
        self.asr_segments: list[dict] = []
        self.speaker_segments: list[dict] = []
        self.transcript: list[dict] = []
        self.summary = ""
        self.started_at = time.time()
        self.closed = False
        self.result = None

    async def _emit(self, payload: dict) -> None:
        if self.closed:
            return
        try:
            await self._send(payload)
        except Exception:
            self.closed = True

    async def add_audio(self, pcm16: bytes) -> None:
        audio = np.frombuffer(pcm16, dtype=np.int16).astype(np.float32) / 32768.0
        if self.client_sr != self.sr and audio.size:
            g = gcd(int(self.client_sr), int(self.sr))
            audio = resample_poly(audio, self.sr // g, self.client_sr // g)
        self.buffer.append(audio)
        await self._process_ready_chunks(final=False)

        # Rolling MOSS update: every 20 s re-transcribe the last 60 s with
        # speaker labels and merge into the finalized transcript.  The 2 s ASR
        # partials remain the immediate live subtitle tail.
        if (self.moss is not None and self.moss.available()
                and self.buffer.duration - self.last_moss >= self.moss_live_interval):
            await self._moss_update()

        # Rolling summary every 60 s; final summary is generated in stop().
        if self.buffer.duration - self.last_summary >= self.summary_interval:
            await self._summary_update()

    async def _process_ready_chunks(self, final: bool = False) -> None:
        chunk_samples = max(1, int(self.chunk_seconds * self.sr))
        while self.buffer.size - self.processed >= chunk_samples:
            await self._transcribe_chunk(chunk_samples)
        if final and self.buffer.size > self.processed:
            await self._transcribe_chunk(self.buffer.size - self.processed)

    def _speech_stats(self, chunk: np.ndarray) -> tuple[float, float]:
        """Return (speech_ratio, speech_seconds) using Silero VAD."""
        if chunk.size == 0:
            return 0.0, 0.0
        audio = torch.from_numpy(chunk.astype(np.float32))
        timestamps = get_speech_timestamps(
            audio,
            self.vad_model,
            threshold=self.vad_threshold,
            sampling_rate=self.sr,
            min_speech_duration_ms=100,
            speech_pad_ms=30,
            return_seconds=True,
        )
        speech_seconds = sum(max(0.0, seg["end"] - seg["start"]) for seg in timestamps)
        duration = len(chunk) / self.sr
        return speech_seconds / max(1e-6, duration), speech_seconds

    async def _transcribe_chunk(self, n_samples: int) -> None:
        chunk = self.buffer.view(self.processed, self.processed + n_samples).copy()
        start = self.processed / self.sr
        end = (self.processed + n_samples) / self.sr
        self.processed += n_samples

        # VAD gate: do not send silence/noise to the ASR model.  Without this,
        # Qwen3-ASR can hallucinate text on a quiet room.
        rms = float(np.sqrt(np.mean(chunk * chunk))) if chunk.size else 0.0
        speech_ratio, speech_seconds = await asyncio.to_thread(self._speech_stats, chunk)
        if (rms < self.min_rms or speech_ratio < self.speech_ratio_threshold
                or speech_seconds < self.min_speech_seconds):
            return

        text = await asyncio.to_thread(self.asr.transcribe_chunk, chunk, self.sr)
        if text:
            segment = {"start": start, "end": end, "text": text}
            self.asr_segments.append(segment)
            await self._emit({"type": "partial", "segment": segment})

    async def diarize(self) -> None:
        audio = self.buffer.view(0, self.buffer.size).copy()
        # Run in the event-loop thread: PyTorch/Resemblyzer embeddings are
        # thread-sensitive, and the main-thread result is the validated one.
        speaker_segments = self.diarizer.diarize(audio, self.sr, self.num_speakers)
        self.speaker_segments = [seg.as_dict() for seg in speaker_segments]
        transcript = merge_turns(
            align_segments([ASRSegment(**seg) for seg in self.asr_segments], speaker_segments)
        )
        self.transcript = transcript
        self.last_diarize = self.buffer.duration
        speakers = sorted({turn["speaker"] for turn in transcript})
        await self._emit({
            "type": "transcript",
            "segments": transcript,
            "speakers": speakers,
            "duration": self.buffer.duration,
        })

    async def _moss_update(self) -> None:
        """Re-transcribe the rolling window and merge speaker-tagged turns."""
        duration = self.buffer.duration
        window_start = max(0.0, duration - self.moss_live_window)
        audio = self.buffer.view(int(window_start * self.sr), self.buffer.size).copy()
        segments = await asyncio.to_thread(self.moss.transcribe_audio, audio, self.sr)
        for seg in segments:
            seg.start += window_start
            seg.end += window_start

        segments, self._live_centroids, self._live_labels = self.moss.match_segments(
            segments,
            self.buffer.view(0, self.buffer.size).copy(),
            self.sr,
            self._live_centroids,
            self._live_labels,
        )

        finalized = [s for s in self.final_transcript if s["end"] <= window_start + 0.5]
        combined = finalized + [seg.as_dict() for seg in segments]
        self.transcript = merge_turns(combined)
        self.final_transcript = [
            s for s in self.transcript if s["end"] <= window_start + 0.5
        ]
        self.last_moss = duration
        speakers = sorted({turn["speaker"] for turn in self.transcript})
        await self._emit({
            "type": "transcript",
            "segments": self.transcript,
            "speakers": speakers,
            "duration": duration,
        })

    async def _summary_update(self) -> None:
        transcript = self.transcript or list(self.asr_segments)
        if not transcript:
            return
        summary = await asyncio.to_thread(self.llm.summarize, transcript)
        self.summary = summary
        self.last_summary = self.buffer.duration
        await self._emit({"type": "summary", "summary": summary, "partial": True})

    async def stop(self) -> None:
        await self._process_ready_chunks(final=True)

        use_moss = self.moss is not None and self.moss.available()
        if use_moss:
            audio = self.buffer.view(0, self.buffer.size).copy()
            moss_segments = await asyncio.to_thread(
                self.moss.transcribe_audio, audio, self.sr
            )
            if moss_segments:
                moss_segments, self._live_centroids, self._live_labels = (
                    self.moss.match_segments(
                        moss_segments, audio, self.sr,
                        self._live_centroids, self._live_labels,
                    )
                )
                self.transcript = merge_turns(
                    [seg.as_dict() for seg in moss_segments]
                )
                self.last_diarize = self.buffer.duration
                speakers = sorted({turn["speaker"] for turn in self.transcript})
                await self._emit({
                    "type": "transcript",
                    "segments": self.transcript,
                    "speakers": speakers,
                    "duration": self.buffer.duration,
                })
            else:
                await self.diarize()
        else:
            await self.diarize()

        summary_started = time.time()
        self.summary = await asyncio.to_thread(self.llm.summarize, self.transcript)
        result = {
            "duration": self.buffer.duration,
            "transcript": self.transcript,
            "speakers": sorted({turn["speaker"] for turn in self.transcript}),
            "summary": self.summary,
            "timings": {
                "total": round(time.time() - self.started_at, 2),
                "summary": round(time.time() - summary_started, 2),
            },
            "warnings": [],
        }
        await self._emit({"type": "summary", "summary": self.summary})
        await self._emit({"type": "done", "result": result})
        self.result = result
