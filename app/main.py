from __future__ import annotations

import os
os.environ.setdefault("OMP_NUM_THREADS", "4")
os.environ.setdefault("MKL_NUM_THREADS", "4")
os.environ.setdefault("OPENBLAS_NUM_THREADS", "4")
os.environ.setdefault("NUMEXPR_NUM_THREADS", "4")

import json
import logging
import os
import shutil
import time
import uuid

import requests
import soundfile as sf
from fastapi import FastAPI, File, Form, HTTPException, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .config import settings
from .jobs import JobManager
from .streaming import LiveSession

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("ax-meeting")

app = FastAPI(title="AX Meeting", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
manager = JobManager()

UPLOAD_DIR = os.path.join(settings.data_dir, "uploads")
os.makedirs(UPLOAD_DIR, exist_ok=True)
ALLOWED = {".wav", ".flac", ".ogg", ".mp3", ".m4a", ".aac", ".webm"}
SAMPLE_FILES = {"meeting_2spk.wav", "meeting_3spk.wav", "meeting_5min.wav"}
MAX_DURATION = 3 * 3600


@app.on_event("startup")
def startup() -> None:
    manager.warmup()


@app.post("/api/meetings")
async def create_meeting(file: UploadFile = File(...), num_speakers: int = Form(2)):
    filename = file.filename or "audio"
    ext = os.path.splitext(filename)[1].lower()
    if ext not in ALLOWED:
        raise HTTPException(400, f"不支持的音频格式：{ext or '未知'}，请上传 WAV/FLAC/OGG/MP3")
    job_id = uuid.uuid4().hex
    path = os.path.join(UPLOAD_DIR, f"{job_id}{ext}")
    limit = settings.max_upload_mb * 1024 * 1024
    size = 0
    duration = 0.0
    try:
        with open(path, "wb") as out:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > limit:
                    raise HTTPException(413, f"文件超过 {settings.max_upload_mb} MB 限制")
                out.write(chunk)
        info = sf.info(path)
        duration = info.frames / info.samplerate if info.samplerate else 0.0
        if duration > MAX_DURATION:
            raise HTTPException(413, "音频超过 3 小时限制")
    except HTTPException:
        if os.path.exists(path):
            os.remove(path)
        raise
    except Exception as exc:
        if os.path.exists(path):
            os.remove(path)
        raise HTTPException(400, f"无法读取音频：{exc}") from exc

    n = None if num_speakers <= 0 else num_speakers
    jid = manager.create(path, n, filename)
    logger.info("meeting job %s created: %s (%.2fs, speakers=%s)", jid, filename, duration, n)
    return {
        "job_id": jid,
        "filename": filename,
        "size_mb": round(size / 1024 / 1024, 2),
        "duration": round(duration, 2),
        "num_speakers": n,
    }


@app.post("/api/meetings/from-sample")
async def create_meeting_from_sample(sample: str = Form(...), num_speakers: int = Form(2)):
    """Create a job directly from a bundled sample; no browser download/upload."""
    if sample not in SAMPLE_FILES:
        raise HTTPException(400, "unknown sample")
    src = os.path.join(SAMPLES_DIR, sample)
    if not os.path.isfile(src):
        raise HTTPException(404, "sample not found")
    job_id = uuid.uuid4().hex
    path = os.path.join(UPLOAD_DIR, f"{job_id}{os.path.splitext(sample)[1]}")
    shutil.copyfile(src, path)
    n = None if num_speakers <= 0 else num_speakers
    jid = manager.create(path, n, sample)
    info = sf.info(path)
    duration = info.frames / info.samplerate if info.samplerate else 0.0
    logger.info("meeting sample job %s created: %s (%.2fs, speakers=%s)", jid, sample, duration, n)
    return {"job_id": jid, "filename": sample, "duration": round(duration, 2), "num_speakers": n}


@app.get("/api/meetings/{job_id}")
def get_meeting(job_id: str):
    job = manager.get(job_id)
    if not job:
        raise HTTPException(404, "job not found")
    return job


@app.get("/api/meetings/{job_id}/transcript")
def get_transcript(job_id: str):
    job = manager.get(job_id)
    if not job:
        raise HTTPException(404, "job not found")
    result = job.get("result")
    if not result:
        raise HTTPException(409, "job not finished")
    return {"transcript": result["transcript"], "speakers": result["speakers"]}


@app.get("/api/meetings/{job_id}/summary")
def get_summary(job_id: str):
    job = manager.get(job_id)
    if not job:
        raise HTTPException(404, "job not found")
    result = job.get("result")
    if not result:
        raise HTTPException(409, "job not finished")
    return {"summary": result["summary"], "warnings": result["warnings"]}


_health_cache = {"time": 0.0, "asr": False, "llm": False}


def _check_model(url: str) -> bool:
    try:
        resp = requests.get(f"{url.rstrip('/')}/v1/models", timeout=2)
        return resp.status_code == 200
    except Exception:
        return False


@app.get("/api/health")
def health():
    now = time.time()
    if now - _health_cache["time"] > 10:
        _health_cache.update({
            "time": now,
            "asr": _check_model(settings.asr_base),
            "llm": _check_model(settings.llm_base),
        })
    return {
        "asr": _health_cache["asr"],
        "llm": _health_cache["llm"],
        "asr_base": settings.asr_base,
        "llm_base": settings.llm_base,
    }


@app.get("/api/config")
def config():
    return {
        "asr_model": settings.asr_model,
        "llm_model": settings.llm_model,
        "chunk_seconds": settings.chunk_seconds,
        "max_upload_mb": settings.max_upload_mb,
        "sample_rate": settings.sample_rate,
    }


@app.websocket("/ws/meeting")
async def meeting_stream(websocket: WebSocket):
    """Live meeting: client sends 16 kHz PCM16 frames, server streams events."""
    await websocket.accept()
    session: LiveSession | None = None
    try:
        while True:
            message = await websocket.receive()
            if message["type"] == "websocket.disconnect":
                break
            if message.get("text") is not None:
                try:
                    control = json.loads(message["text"])
                except json.JSONDecodeError:
                    continue
                if control.get("type") == "start":
                    session = LiveSession(
                        asr=manager.pipeline.asr,
                        diarizer=manager.pipeline.diarizer,
                        llm=manager.pipeline.llm,
                        send=websocket.send_json,
                        num_speakers=control.get("num_speakers") or None,
                        chunk_seconds=float(os.environ.get("AX_LIVE_CHUNK_SECONDS", "2")),
                        diarize_interval=float(os.environ.get("AX_LIVE_DIARIZE_INTERVAL", "15")),
                        sample_rate=int(control.get("sample_rate") or 16000),
                        moss=manager.pipeline.moss,
                    )
                    await websocket.send_json({"type": "ready"})
                elif control.get("type") == "stop" and session:
                    await session.stop()
                    break
            elif message.get("bytes") is not None and session:
                await session.add_audio(message["bytes"])
    except WebSocketDisconnect:
        pass
    finally:
        if session:
            session.closed = True


WEB_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web")
SAMPLES_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tests", "data")
@app.get("/samples/{filename}")
def sample(filename: str):
    path = os.path.join(SAMPLES_DIR, filename)
    if not os.path.isfile(path):
        raise HTTPException(404, "sample not found")
    return FileResponse(path, filename=filename)


app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")
