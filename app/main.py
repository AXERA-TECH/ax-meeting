from __future__ import annotations

import os
os.environ.setdefault("OMP_NUM_THREADS", "4")
os.environ.setdefault("MKL_NUM_THREADS", "4")
os.environ.setdefault("OPENBLAS_NUM_THREADS", "4")
os.environ.setdefault("NUMEXPR_NUM_THREADS", "4")

from contextlib import asynccontextmanager
import json
import logging
import re
import time
import uuid

import requests
from fastapi import FastAPI, File, Form, HTTPException, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from . import __version__
from .audio import probe_audio_duration
from .config import settings
from .jobs import HISTORY_DIR, JobManager
from .streaming import LiveSession
from .subtitles import build_srt

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("ax-meeting")

manager = JobManager()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    if not settings.skip_warmup:
        manager.warmup()
    yield


app = FastAPI(title="AX Meeting", version=__version__, lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

UPLOAD_DIR = os.path.join(settings.data_dir, "uploads")
os.makedirs(UPLOAD_DIR, exist_ok=True)
ALLOWED = {".wav", ".flac", ".ogg", ".mp3", ".m4a", ".aac", ".webm"}
SAMPLE_FILES = {"meeting_2spk.wav", "meeting_3spk.wav", "meeting_5min.wav"}
MAX_DURATION = 3 * 3600


@app.post("/api/meetings")
async def create_meeting(file: UploadFile = File(...), num_speakers: int = Form(2)):
    filename = file.filename or "audio"
    ext = os.path.splitext(filename)[1].lower()
    if ext not in ALLOWED:
        raise HTTPException(400, f"不支持的音频格式：{ext or '未知'}，请上传 WAV/FLAC/OGG/MP3/M4A/AAC/WEBM")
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
        duration = probe_audio_duration(path)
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

    n = None if num_speakers <= 0 else min(num_speakers, 20)
    jid = manager.create(path, n, filename, cleanup_audio=True)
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
    duration = probe_audio_duration(src)
    n = None if num_speakers <= 0 else min(num_speakers, 20)
    jid = manager.create(src, n, sample, cleanup_audio=False)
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


@app.get("/api/meetings/{job_id}/subtitles")
def get_subtitles(job_id: str):
    job = manager.get(job_id)
    if not job:
        raise HTTPException(404, "job not found")
    result = job.get("result")
    if not result:
        raise HTTPException(409, "job not finished")
    return PlainTextResponse(
        build_srt(result.get("transcript") or []),
        media_type="text/plain; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{job_id}.srt"'},
    )


_health_cache = {"time": 0.0, "asr": False, "llm": False, "moss": False}


def _check_model(url: str) -> bool:
    try:
        resp = requests.get(f"{url.rstrip('/')}/v1/models", timeout=2)
        return resp.status_code == 200
    except Exception:
        return False


@app.get("/api/device")
def device_stats():
    try:
        resp = requests.get(
            f"{settings.device_base.rstrip('/')}/api/stats", timeout=3
        )
        resp.raise_for_status()
        return resp.json()
    except Exception as exc:
        raise HTTPException(502, f"device stats unavailable: {exc}") from exc


@app.get("/api/history")
def list_history():
    items = []
    try:
        names = sorted(os.listdir(HISTORY_DIR), reverse=True)
    except FileNotFoundError:
        names = []
    for name in names:
        if not name.endswith(".json"):
            continue
        try:
            with open(os.path.join(HISTORY_DIR, name), encoding="utf-8") as handle:
                data = json.load(handle)
            items.append({
                "job_id": data.get("job_id"),
                "filename": data.get("filename"),
                "duration": data.get("duration"),
                "speakers": data.get("speakers"),
                "created_at": data.get("created_at"),
                "summary_head": (data.get("summary") or "")[:120],
            })
        except Exception:
            continue
    items.sort(key=lambda item: item.get("created_at") or 0, reverse=True)
    return {"history": items[:50]}


@app.get("/api/history/{job_id}")
def get_history(job_id: str):
    if not re.fullmatch(r"[0-9a-f]{32}", job_id):
        raise HTTPException(404, "history not found")
    path = os.path.join(HISTORY_DIR, f"{job_id}.json")
    if not os.path.isfile(path):
        raise HTTPException(404, "history not found")
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


@app.delete("/api/history/{job_id}")
def delete_history(job_id: str):
    if not re.fullmatch(r"[0-9a-f]{32}", job_id):
        raise HTTPException(404, "history not found")
    if not manager.delete_history(job_id):
        raise HTTPException(404, "history not found")
    return {"deleted": job_id}


@app.get("/api/history/{job_id}/subtitles")
def get_history_subtitles(job_id: str):
    if not re.fullmatch(r"[0-9a-f]{32}", job_id):
        raise HTTPException(404, "history not found")
    path = os.path.join(HISTORY_DIR, f"{job_id}.json")
    if not os.path.isfile(path):
        raise HTTPException(404, "history not found")
    with open(path, encoding="utf-8") as handle:
        data = json.load(handle)
    return PlainTextResponse(
        build_srt(data.get("transcript") or []),
        media_type="text/plain; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{job_id}.srt"'},
    )


@app.get("/api/health")
def health():
    now = time.time()
    if now - _health_cache["time"] > 10:
        _health_cache.update({
            "time": now,
            "asr": _check_model(settings.asr_base),
            "llm": _check_model(settings.llm_base),
            "moss": manager.pipeline.moss.available(force=True) if settings.use_moss else False,
        })
    return {
        "asr": _health_cache["asr"],
        "llm": _health_cache["llm"],
        "moss": _health_cache["moss"],
        "use_moss": settings.use_moss,
        "asr_base": settings.asr_base,
        "llm_base": settings.llm_base,
        "moss_base": settings.moss_base,
    }


@app.get("/api/config")
def config():
    return {
        "version": __version__,
        "asr_model": settings.asr_model,
        "llm_model": settings.llm_model,
        "use_moss": settings.use_moss,
        "chunk_seconds": settings.chunk_seconds,
        "max_upload_mb": settings.max_upload_mb,
        "sample_rate": settings.sample_rate,
    }


def _parse_ws_sample_rate(raw) -> int:
    try:
        sr = int(raw)
    except (TypeError, ValueError):
        return 16000
    if 8000 <= sr <= 192000:
        return sr
    return 16000


def _parse_ws_num_speakers(raw) -> int | None:
    try:
        n = int(raw)
    except (TypeError, ValueError):
        return None
    if n <= 0:
        return None
    return min(n, 20)


@app.websocket("/ws/meeting")
async def meeting_stream(websocket: WebSocket):
    """Live meeting: client sends 16 kHz PCM16 frames, server streams events."""
    await websocket.accept()
    session: LiveSession | None = None
    saved = False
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
                    if session is not None:
                        session.closed = True
                        for task in (session._moss_task, session._summary_task):
                            if task and not task.done():
                                task.cancel()
                    session = LiveSession(
                        asr=manager.pipeline.asr,
                        diarizer=manager.pipeline.diarizer,
                        llm=manager.pipeline.llm,
                        send=websocket.send_json,
                        num_speakers=_parse_ws_num_speakers(control.get("num_speakers")),
                        chunk_seconds=settings.live_chunk_seconds,
                        diarize_interval=settings.live_diarize_interval,
                        sample_rate=_parse_ws_sample_rate(control.get("sample_rate")),
                        moss=manager.pipeline.moss,
                    )
                    await websocket.send_json({"type": "ready"})
                elif control.get("type") == "stop" and session:
                    await session.stop()
                    if session.result:
                        history_id = manager.save_live_history(session.result)
                        saved = True
                        if history_id:
                            logger.info("live meeting saved to history %s", history_id)
                    break
            elif message.get("bytes") is not None and session:
                await session.add_audio(message["bytes"])
    except WebSocketDisconnect:
        pass
    except Exception as exc:
        logger.exception("live meeting websocket error")
        if session and not session.closed:
            await session._emit({"type": "error", "message": str(exc)})
    finally:
        if session:
            session.closed = True
            for task in (session._moss_task, session._summary_task):
                if task and not task.done():
                    task.cancel()
            if not saved:
                snapshot = session.snapshot_result()
                if snapshot:
                    history_id = manager.save_live_history(snapshot, filename="实时会议（中断恢复）")
                    if history_id:
                        logger.info("interrupted live meeting recovered to history %s", history_id)


WEB_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web")
SAMPLES_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tests", "data")


@app.get("/samples/{filename}")
def sample(filename: str):
    if filename not in SAMPLE_FILES:
        raise HTTPException(404, "sample not found")
    path = os.path.join(SAMPLES_DIR, filename)
    if not os.path.isfile(path):
        raise HTTPException(404, "sample not found")
    return FileResponse(path, filename=filename)


app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")
