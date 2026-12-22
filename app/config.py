from __future__ import annotations

import os
from dataclasses import dataclass

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@dataclass(frozen=True)
class Settings:
    asr_base: str = os.getenv("AX_ASR_BASE", "http://127.0.0.1:18081")
    llm_base: str = os.getenv("AX_LLM_BASE", "http://127.0.0.1:18082")
    manager_base: str = os.getenv("AX_MANAGER_BASE", "http://127.0.0.1:18090")
    asr_model: str = os.getenv("AX_ASR_MODEL", "qwen3-asr-1.7b")
    llm_model: str = os.getenv("AX_LLM_MODEL", "qwen3.5-4b")
    moss_base: str = os.getenv("AX_MOSS_BASE", "http://127.0.0.1:18085")
    use_moss: bool = os.getenv("AX_USE_MOSS", "1").lower() not in ("0", "false", "no")
    moss_health_ttl: float = float(os.getenv("AX_MOSS_HEALTH_TTL", "15"))
    moss_max_seconds: float = float(os.getenv("AX_MOSS_MAX_SECONDS", "540"))
    moss_chunk_seconds: float = float(os.getenv("AX_MOSS_CHUNK_SECONDS", "480"))
    moss_speaker_match_threshold: float = float(os.getenv("AX_MOSS_SPEAKER_MATCH_THRESHOLD", "0.65"))
    moss_speaker_match_samples: int = int(os.getenv("AX_MOSS_SPEAKER_MATCH_SAMPLES", "5"))
    moss_live_interval: float = float(os.getenv("AX_MOSS_LIVE_INTERVAL", "20"))
    moss_live_window: float = float(os.getenv("AX_MOSS_LIVE_WINDOW", "60"))
    summary_interval: float = float(os.getenv("AX_SUMMARY_INTERVAL", "60"))
    device_base: str = os.getenv("AX_DEVICE_BASE", "http://127.0.0.1:8080")
    sample_rate: int = int(os.getenv("AX_SAMPLE_RATE", "16000"))
    chunk_seconds: float = float(os.getenv("AX_ASR_CHUNK_SECONDS", "5"))
    live_chunk_seconds: float = float(os.getenv("AX_LIVE_CHUNK_SECONDS", "2"))
    live_diarize_interval: float = float(os.getenv("AX_LIVE_DIARIZE_INTERVAL", "15"))
    live_vad_threshold: float = float(os.getenv("AX_LIVE_VAD_THRESHOLD", "0.5"))
    live_speech_ratio: float = float(os.getenv("AX_LIVE_SPEECH_RATIO", "0.15"))
    live_min_speech_seconds: float = float(os.getenv("AX_LIVE_MIN_SPEECH_SECONDS", "0.3"))
    live_min_rms: float = float(os.getenv("AX_LIVE_MIN_RMS", "0.0005"))
    live_max_seconds: float = float(os.getenv("AX_LIVE_MAX_SECONDS", "10800"))
    max_upload_mb: int = int(os.getenv("AX_MAX_UPLOAD_MB", "200"))
    max_jobs_in_memory: int = int(os.getenv("AX_MAX_JOBS_IN_MEMORY", "100"))
    keep_uploads: bool = os.getenv("AX_KEEP_UPLOADS", "0").lower() in ("1", "true", "yes")
    skip_warmup: bool = os.getenv("AX_SKIP_WARMUP", "0").lower() in ("1", "true", "yes")
    data_dir: str = os.getenv("AX_MEETING_DATA_DIR", os.path.join(_PROJECT_ROOT, "data"))


settings = Settings()
