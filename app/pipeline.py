from __future__ import annotations

import logging
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Callable

from .align import align_segments, merge_turns
from .asr import Qwen3ASRClient
from .audio import load_audio
from .diarization import ResemblyzerDiarizer
from .summary import QwenLLMClient

logger = logging.getLogger(__name__)

ProgressCB = Callable[[str, int, str], None]
PartialCB = Callable[[dict], None]


class MeetingPipeline:
    def __init__(self):
        self.asr = Qwen3ASRClient()
        self.diarizer = ResemblyzerDiarizer()
        self.llm = QwenLLMClient()

    def process(self, audio_path: str, num_speakers: int | None = None,
                progress_cb: ProgressCB | None = None,
                partial_cb: PartialCB | None = None) -> dict:
        started = time.time()
        warnings: list[str] = []
        timings: dict[str, float] = {}

        def report(stage: str, progress: int, message: str) -> None:
            if progress_cb:
                progress_cb(stage, progress, message)

        report("load", 5, "读取音频")
        audio, sr = load_audio(audio_path)
        duration = len(audio) / sr

        report("asr", 10, "ASR 转写中")

        partial_asr: list[dict] = []

        def on_segment(segment) -> None:
            partial_asr.append(segment.as_dict())
            if partial_cb:
                partial_cb({"asr_segments": list(partial_asr)})

        def run_asr():
            t0 = time.time()
            result = self.asr.transcribe(
                audio,
                sr,
                lambda done, total: report("asr", 10 + int(done / total * 35), f"ASR {done}/{total}"),
                on_segment=on_segment,
            )
            timings["asr"] = round(time.time() - t0, 2)
            return result

        def run_diarization():
            t0 = time.time()
            result = self.diarizer.diarize(audio, sr, num_speakers)
            timings["diarization"] = round(time.time() - t0, 2)
            return result

        with ThreadPoolExecutor(max_workers=2) as pool:
            future_asr = pool.submit(run_asr)
            future_diar = pool.submit(run_diarization)
            try:
                asr_segments = future_asr.result()
            except Exception as exc:
                future_diar.cancel()
                raise RuntimeError(f"ASR 失败：{exc}") from exc
            report("diarization", 45, "说话人区分中")
            try:
                speaker_segments = future_diar.result()
            except Exception as exc:
                logger.exception("diarization failed")
                warnings.append(f"说话人区分失败，已回退为单说话人：{exc}")
                speaker_segments = []

        if not speaker_segments:
            speaker_segments = [type("S", (), {
                "start": 0.0, "end": duration, "speaker": "SPEAKER_00"
            })()]

        report("align", 65, "对齐转写与说话人")
        transcript = merge_turns(align_segments(asr_segments, speaker_segments))
        speakers = sorted({turn["speaker"] for turn in transcript})
        if partial_cb:
            partial_cb({"transcript": transcript, "speakers": speakers})

        report("summary", 72, "生成会议纪要")
        t0 = time.time()
        summary = self.llm.summarize(transcript)
        timings["summary"] = round(time.time() - t0, 2)
        if partial_cb:
            partial_cb({"summary": summary})
        if summary.startswith("纪要生成失败"):
            warnings.append(summary)
        timings["total"] = round(time.time() - started, 2)
        report("done", 100, "完成")

        return {
            "duration": round(duration, 2),
            "sample_rate": sr,
            "asr_segments": [seg.as_dict() for seg in asr_segments],
            "speaker_segments": [seg.as_dict() for seg in speaker_segments],
            "transcript": transcript,
            "speakers": speakers,
            "summary": summary,
            "warnings": warnings,
            "timings": timings,
        }
