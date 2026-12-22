# Changelog

All notable changes to **AX Meeting** are documented in this file.

## [0.1.0] - 2026-12-22

Initial public release of AX Meeting for AX8860 / AX8860P on-device AI meeting transcription and minutes.

### Features
- **Live Meeting & Subtitles**: Browser microphone capture (`AudioWorklet` 16 kHz PCM16 → WebSocket `/ws/meeting`), Silero VAD silence gate, Qwen3-ASR 2 s real-time subtitles, periodic MOSS speaker backfill (20 s), and Qwen3.5-4B rolling summary (60 s).
- **Offline Audio Upload**: Supports WAV / FLAC / OGG / MP3 / M4A / AAC / WEBM (up to 200 MB, 3 hours) with `soundfile` + `ffmpeg` fallback, MOSS long-audio silence-aware chunking (>8 min), and CAM++ cross-chunk speaker matching.
- **Fallback Diarization**: Automatic fallback to Qwen3-ASR + Silero VAD + CAM++ spectral clustering when MOSS is disabled or unavailable.
- **Meeting Minutes & Exports**: Structured Markdown meeting minutes (summary, action items, open questions) with recursive map-reduce for long meetings, SRT speaker-labelled subtitle export, full Markdown export, and automatic meeting history persistence (including disconnect recovery).
- **On-Device Deployment**: One-shot board installation script (`scripts/install-board.sh`), self-signed HTTPS setup for browser microphone access, systemd services (`deploy/`), and board telemetry integration (`tempmon` `/api/device`).

### Fixes & Hardening (Pre-Release Review)
- Fixed CAM++ local weight detection in `app/diarization.py` to require `campplus_cn_common.bin` in addition to `configuration.json`, ensuring clean ModelScope fallback on fresh clones.
- Hardened `/ws/meeting` control-message validation (`sample_rate`, `num_speakers`), duplicate `start` cleanup, and CORS credential configuration (`allow_credentials=False` with wildcard origins).
- Aligned frontend SRT export with backend empty-turn filtering and fixed `stopLive()` cleanup when the WebSocket is already closed.
- Added `AX_SKIP_WARMUP` configuration flag, reproducible release packaging (`scripts/package.sh`), and GitHub Actions CI + Release workflows.
- Removed stale broken SpeechBrain symlinks (`pretrained_models/`) and internal benchmark log artifacts before public release.
