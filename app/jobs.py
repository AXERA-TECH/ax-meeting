from __future__ import annotations

import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

from .pipeline import MeetingPipeline


class JobManager:
    def __init__(self, max_workers: int = 2):
        self.pipeline = MeetingPipeline()
        self.executor = ThreadPoolExecutor(max_workers=max_workers)
        self.jobs: dict[str, dict] = {}
        self.lock = threading.Lock()

    def warmup(self) -> None:
        threading.Thread(target=self.pipeline.diarizer._get_pipeline, daemon=True).start()
        threading.Thread(target=self.pipeline.diarizer._get_vad, daemon=True).start()

    def create(self, audio_path: str, num_speakers: int | None, filename: str) -> str:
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
        self.executor.submit(self._run, job_id, audio_path, num_speakers)
        return job_id

    def _update(self, job_id: str, **kwargs) -> None:
        with self.lock:
            job = self.jobs.get(job_id)
            if job:
                job.update(kwargs)

    def _run(self, job_id: str, audio_path: str, num_speakers: int | None) -> None:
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

    def get(self, job_id: str) -> dict | None:
        with self.lock:
            job = self.jobs.get(job_id)
            if not job:
                return None
            copied = dict(job)
            copied["partial"] = dict(job.get("partial") or {})
            return copied
