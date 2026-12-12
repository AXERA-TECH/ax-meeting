from __future__ import annotations

import asyncio
import logging
import time
from math import gcd
from typing import Awaitable, Callable

import numpy as np
import torch
from scipy.signal import resample_poly
from silero_vad import get_speech_timestamps, load_silero_vad

from .align import align_segments, merge_turns
from .asr import ASRSegment
from .config import settings

logger = logging.getLogger(__name__)
SendFn = Callable[[dict], Awaitable[None]]


class AudioBuffer:
    """Preallocated mono float32 buffer with amortized growth and optional cap."""

    def __init__(self, sr: int = 16000, initial_seconds: float = 600.0,
                 max_seconds: float | None = None):
        self.sr = sr
        self.max_samples = int(max_seconds * sr) if max_seconds and max_seconds > 0 else None
        initial_cap = int(initial_seconds * sr)
        if self.max_samples is not None:
            initial_cap = min(initial_cap, self.max_samples)
        self.capacity = max(1, initial_cap)
        self.data = np.zeros(self.capacity, dtype=np.float32)
        self.size = 0
        self.truncated = False

    def append(self, pcm: np.ndarray) -> int:
        if pcm.size == 0:
            return 0
        if self.max_samples is not None:
            remaining = self.max_samples - self.size
            if remaining <= 0:
                self.truncated = True
                return 0
            if len(pcm) > remaining:
                pcm = pcm[:remaining]
                self.truncated = True
        if self.size + len(pcm) > self.capacity:
            new_capacity = max(self.capacity * 2, self.size + len(pcm))
            if self.max_samples is not None:
                new_capacity = min(new_capacity, self.max_samples)
            new_data = np.zeros(new_capacity, dtype=np.float32)
            new_data[: self.size] = self.data[: self.size]
            self.data = new_data
            self.capacity = new_capacity
        self.data[self.size : self.size + len(pcm)] = pcm
        self.size += len(pcm)
        return len(pcm)

    def view(self, start: int = 0, end: int | None = None) -> np.ndarray:
        end = self.size if end is None else min(end, self.size)
        return self.data[start:end]

    @property
    def duration(self) -> float:
        return self.size / self.sr


class LiveSession:
    """One live meeting WebSocket session.

    Client sends 16 kHz mono PCM16 frames.  The session accumulates audio,
    transcribes fixed chunks as they become available, periodically runs
    non-blocking MOSS speaker backfill and rolling summary in the background,
    and generates final transcript + summary on stop().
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
        self.chunk_seconds = float(
            chunk_seconds if chunk_seconds is not None else settings.live_chunk_seconds
        )
        self.diarize_interval = float(
            diarize_interval if diarize_interval is not None else settings.live_diarize_interval
        )
        self.sr = settings.sample_rate
        self.client_sr = int(sample_rate or self.sr)
        # Reuse diarizer's shared thread-safe Silero VAD; fall back to local model only if needed.
        self._fallback_vad = None
        self.vad_threshold = settings.live_vad_threshold
        self.speech_ratio_threshold = settings.live_speech_ratio
        self.min_speech_seconds = settings.live_min_speech_seconds
        self.min_rms = settings.live_min_rms
        self.buffer = AudioBuffer(self.sr, max_seconds=settings.live_max_seconds)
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
        self.result: dict | None = None
        self._limit_notified = False
        self._moss_task: asyncio.Task | None = None
        self._summary_task: asyncio.Task | None = None

    async def _emit(self, payload: dict) -> None:
        if self.closed:
            return
        try:
            await self._send(payload)
        except Exception:
            self.closed = True

    async def add_audio(self, pcm16: bytes) -> None:
        if not pcm16 or len(pcm16) < 2:
            return
        usable = len(pcm16) - (len(pcm16) % 2)
        audio = np.frombuffer(pcm16[:usable], dtype=np.int16).astype(np.float32) / 32768.0
        if self.client_sr != self.sr and audio.size:
            g = gcd(int(self.client_sr), int(self.sr))
            audio = resample_poly(audio, self.sr // g, self.client_sr // g).astype(np.float32)
        written = self.buffer.append(audio)
        if self.buffer.truncated and not self._limit_notified:
            self._limit_notified = True
            await self._emit({
                "type": "status",
                "message": f"已达到最长录音限制（{int(settings.live_max_seconds // 60)} 分钟），请结束会议生成纪要",
            })
        if written <= 0:
            return

        await self._process_ready_chunks(final=False)

        # Rolling MOSS update: run asynchronously so 2s live subtitles stay responsive.
        if (
            self.moss is not None
            and settings.use_moss
            and self.moss.available()
            and self.buffer.duration - self.last_moss >= self.moss_live_interval
            and (self._moss_task is None or self._moss_task.done())
        ):
            self._moss_task = asyncio.create_task(self._moss_update_safe())

        # Rolling summary every 60 s in the background.
        if (
            self.buffer.duration - self.last_summary >= self.summary_interval
            and (self._summary_task is None or self._summary_task.done())
        ):
            self._summary_task = asyncio.create_task(self._summary_update_safe())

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
        if self.diarizer is not None and hasattr(self.diarizer, "speech_stats"):
            return self.diarizer.speech_stats(
                chunk,
                self.sr,
                threshold=self.vad_threshold,
                min_speech_duration_ms=100,
            )
        if self._fallback_vad is None:
            self._fallback_vad = load_silero_vad()
        if hasattr(self._fallback_vad, "reset_states"):
            self._fallback_vad.reset_states()
        audio = torch.from_numpy(chunk.astype(np.float32))
        timestamps = get_speech_timestamps(
            audio,
            self._fallback_vad,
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
        if rms < self.min_rms:
            return
        speech_ratio, speech_seconds = await asyncio.to_thread(self._speech_stats, chunk)
        if speech_ratio < self.speech_ratio_threshold or speech_seconds < self.min_speech_seconds:
            return

        try:
            text = await asyncio.to_thread(self.asr.transcribe_chunk, chunk, self.sr)
        except Exception as exc:
            logger.warning("live ASR chunk [%.1f-%.1f] failed: %s", start, end, exc)
            return
        if text:
            segment = {"start": start, "end": end, "text": text}
            self.asr_segments.append(segment)
            await self._emit({"type": "partial", "segment": segment})

    async def diarize(self) -> None:
        if self.buffer.size == 0 or not self.asr_segments:
            self.transcript = []
            return
        audio = self.buffer.view(0, self.buffer.size).copy()
        speaker_segments = await asyncio.to_thread(
            self.diarizer.diarize, audio, self.sr, self.num_speakers
        )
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

    async def _moss_update_safe(self) -> None:
        try:
            await self._moss_update()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("rolling MOSS update failed: %s", exc)
            # Back off so we don't hot-loop on every 0.5s audio frame.
            self.last_moss = self.buffer.duration

    async def _moss_update(self) -> None:
        """Re-transcribe the rolling window and merge speaker-tagged turns."""
        duration = self.buffer.duration
        window_start = max(0.0, duration - self.moss_live_window)
        start_sample = int(window_start * self.sr)
        end_sample = self.buffer.size
        if end_sample - start_sample < int(0.5 * self.sr):
            self.last_moss = duration
            return
        window_audio = self.buffer.view(start_sample, end_sample).copy()
        segments = await asyncio.to_thread(self.moss.transcribe_audio, window_audio, self.sr)
        for seg in segments:
            seg.start += window_start
            seg.end += window_start

        if segments:
            segments, self._live_centroids, self._live_labels = await asyncio.to_thread(
                self.moss.match_segments,
                segments,
                window_audio,
                self.sr,
                self._live_centroids,
                self._live_labels,
                window_start,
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

    async def _summary_update_safe(self) -> None:
        try:
            await self._summary_update()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("rolling summary update failed: %s", exc)
            self.last_summary = self.buffer.duration

    async def _summary_update(self) -> None:
        transcript = list(self.transcript) if self.transcript else list(self.asr_segments)
        if not transcript:
            self.last_summary = self.buffer.duration
            return
        summary = await asyncio.to_thread(self.llm.summarize, transcript)
        self.summary = summary
        self.last_summary = self.buffer.duration
        await self._emit({"type": "summary", "summary": summary, "partial": True})

    async def _drain_background(self) -> None:
        pending = [t for t in (self._moss_task, self._summary_task) if t and not t.done()]
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)

    def snapshot_result(self) -> dict | None:
        """Build a best-effort result snapshot for recovery on abrupt disconnect."""
        if self.result is not None:
            return self.result
        if self.transcript:
            transcript = list(self.transcript)
        elif self.asr_segments:
            transcript = [
                {
                    "start": seg["start"],
                    "end": seg["end"],
                    "speaker": "ASR",
                    "text": seg["text"],
                }
                for seg in self.asr_segments
            ]
        else:
            return None
        return {
            "duration": round(self.buffer.duration, 2),
            "transcript": transcript,
            "speakers": sorted({turn.get("speaker", "ASR") for turn in transcript}),
            "summary": self.summary or "（实时连接意外中断，已自动保存已转写内容）",
            "timings": {"total": round(time.time() - self.started_at, 2)},
            "warnings": ["实时连接意外中断，已保存中断前的转写内容"],
        }

    async def stop(self) -> None:
        await self._process_ready_chunks(final=True)
        # Wait for any in-flight rolling tasks so we don't collide on -np 1 servers.
        await self._drain_background()

        warnings: list[str] = []
        if self.buffer.truncated:
            warnings.append("录音已达最长时长限制，超出部分未录制")

        if self.buffer.size > 0 and (self.asr_segments or self.transcript):
            use_moss = self.moss is not None and settings.use_moss and self.moss.available()
            moss_done = False
            if use_moss:
                audio = self.buffer.view(0, self.buffer.size).copy()
                try:
                    moss_segments = await asyncio.to_thread(
                        self.moss.transcribe_audio, audio, self.sr
                    )
                    if moss_segments:
                        moss_segments, self._live_centroids, self._live_labels = (
                            await asyncio.to_thread(
                                self.moss.match_segments,
                                moss_segments,
                                audio,
                                self.sr,
                                self._live_centroids,
                                self._live_labels,
                                0.0,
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
                        moss_done = True
                except Exception as exc:
                    logger.warning("final MOSS failed, falling back to diarizer: %s", exc)
                    warnings.append(f"最终 MOSS 转写失败，已回退 ASR+CAM++：{exc}")
            if not moss_done:
                await self.diarize()
        else:
            self.transcript = []

        summary_started = time.time()
        self.summary = await asyncio.to_thread(self.llm.summarize, self.transcript)
        if self.summary.startswith("纪要生成失败"):
            warnings.append(self.summary)
        result = {
            "duration": round(self.buffer.duration, 2),
            "transcript": self.transcript,
            "speakers": sorted({turn["speaker"] for turn in self.transcript}),
            "summary": self.summary,
            "timings": {
                "total": round(time.time() - self.started_at, 2),
                "summary": round(time.time() - summary_started, 2),
            },
            "warnings": warnings,
        }
        await self._emit({"type": "summary", "summary": self.summary})
        await self._emit({"type": "done", "result": result})
        self.result = result
