from __future__ import annotations

import json
import logging
import os
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

from .config import settings
from .pipeline import MeetingPipeline

logger = logging.getLogger(__name__)
HISTORY_DIR = os.path.join(settings.data_dir, "history")


class JobManager:
    def __init__(self, max_workers: int = 2):
        os.makedirs(HISTORY_DIR, exist_ok=True)
        self.pipeline = MeetingPipeline()
        self.executor = ThreadPoolExecutor(max_workers=max_workers)
        self.jobs: dict[str, dict] = {}
        self.lock = threading.Lock()

    def warmup(self) -> None:
        threading.Thread(target=self.pipeline.diarizer._get_pipeline, daemon=True).start()
        threading.Thread(target=self.pipeline.diarizer._get_vad, daemon=True).start()

    def create(
        self,
        audio_path: str,
        num_speakers: int | None,
        filename: str,
        cleanup_audio: bool = True,
    ) -> str:
        job_id = uuid.uuid4().hex
        job = {
            "id": job_id,
            "status": "queued",
            "stage": "queued",
            "progress": 0,
            "message": "排队中",
            "created_at": time.time(),
            "started_at": None,
            "finished_at": None,
            "filename": filename,
            "num_speakers": num_speakers,
            "result": None,
            "partial": {},
            "error": None,
        }
        with self.lock:
            self.jobs[job_id] = job
            self._evict_locked()
        self.executor.submit(self._run, job_id, audio_path, num_speakers, cleanup_audio)
        return job_id

    def _evict_locked(self) -> None:
        limit = max(10, settings.max_jobs_in_memory)
        if len(self.jobs) <= limit:
            return
        finished = [
            (j.get("finished_at") or j.get("created_at") or 0.0, jid)
            for jid, j in self.jobs.items()
            if j.get("status") in ("done", "error")
        ]
        finished.sort()
        excess = len(self.jobs) - limit
        for _, jid in finished[:excess]:
            self.jobs.pop(jid, None)

    def _update(self, job_id: str, **kwargs) -> None:
        with self.lock:
            job = self.jobs.get(job_id)
            if job:
                job.update(kwargs)

    def _run(
        self,
        job_id: str,
        audio_path: str,
        num_speakers: int | None,
        cleanup_audio: bool = True,
    ) -> None:
        self._update(job_id, status="running", started_at=time.time())

        def progress(stage: str, value: int, message: str) -> None:
            self._update(job_id, stage=stage, progress=value, message=message)

        def partial(update: dict) -> None:
            with self.lock:
                job = self.jobs.get(job_id)
                if job:
                    job.setdefault("partial", {}).update(update)

        try:
            result = self.pipeline.process(
                audio_path, num_speakers, progress_cb=progress, partial_cb=partial
            )
            self._update(
                job_id,
                status="done",
                stage="done",
                progress=100,
                message="完成",
                result=result,
                finished_at=time.time(),
            )
            self._save_history(job_id)
        except Exception as exc:
            self._update(
                job_id,
                status="error",
                stage="error",
                progress=100,
                message=str(exc),
                error=str(exc),
                finished_at=time.time(),
            )
        finally:
            if cleanup_audio and not settings.keep_uploads and audio_path:
                try:
                    if os.path.isfile(audio_path):
                        os.remove(audio_path)
                except OSError:
                    logger.warning("failed to remove temporary upload: %s", audio_path)

    def _save_history(self, job_id: str) -> None:
        try:
            with self.lock:
                job = self.jobs.get(job_id)
                if not job or job.get("status") != "done":
                    return
                snapshot = dict(job)
            result = snapshot.get("result") or {}
            data = {
                "job_id": snapshot["id"],
                "filename": snapshot.get("filename"),
                "created_at": snapshot.get("created_at"),
                "finished_at": snapshot.get("finished_at"),
                "duration": result.get("duration"),
                "speakers": result.get("speakers"),
                "transcript": result.get("transcript"),
                "summary": result.get("summary"),
                "warnings": result.get("warnings"),
                "timings": result.get("timings"),
            }
            self._write_history(data)
        except Exception:
            logger.exception("save history failed")

    def save_live_history(self, result: dict, filename: str = "实时会议") -> str | None:
        """Persist a finished live meeting so it shows up in /api/history."""
        if not result:
            return None
        job_id = uuid.uuid4().hex
        now = time.time()
        data = {
            "job_id": job_id,
            "filename": filename,
            "created_at": now,
            "finished_at": now,
            "duration": result.get("duration"),
            "speakers": result.get("speakers"),
            "transcript": result.get("transcript"),
            "summary": result.get("summary"),
            "warnings": result.get("warnings", []),
            "timings": result.get("timings", {}),
        }
        try:
            self._write_history(data)
            return job_id
        except Exception:
            logger.exception("save live history failed")
            return None

    @staticmethod
    def _write_history(data: dict) -> None:
        os.makedirs(HISTORY_DIR, exist_ok=True)
        path = os.path.join(HISTORY_DIR, f"{data['job_id']}.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)

    @staticmethod
    def delete_history(job_id: str) -> bool:
        path = os.path.join(HISTORY_DIR, f"{job_id}.json")
        if not os.path.isfile(path):
            return False
        os.remove(path)
        return True

    def get(self, job_id: str) -> dict | None:
        with self.lock:
            job = self.jobs.get(job_id)
            if not job:
                return None
            copied = dict(job)
            copied["partial"] = dict(job.get("partial") or {})
            return copied
