"""Background job runner. Job state lives in the database so progress survives page reloads and
interrupted jobs are detected after a restart."""
from __future__ import annotations

import logging
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Callable

from sqlalchemy import select

from .db import Database
from .models import Job
from .logging_config import redact_text
from .util import utcnow

log = logging.getLogger(__name__)


class JobCancelled(Exception):
    pass


class JobTimedOut(Exception):
    pass


class JobContext:
    """Passed to job functions for progress reporting and cooperative cancellation."""

    def __init__(self, db: Database, job_id: int, timeout_seconds: float = 0):
        self.db, self.job_id = db, job_id
        self.deadline = time.monotonic() + timeout_seconds if timeout_seconds else None

    def update(self, **fields) -> None:
        with self.db.session() as s:
            job = s.get(Job, self.job_id)
            for k, v in fields.items():
                setattr(job, k, v)

    def check_cancel(self) -> None:
        """Called by jobs between work items: stops on user cancel or when the time limit is exceeded.
        Work finished before that point is already committed, so nothing saved is lost."""
        if self.deadline is not None and time.monotonic() > self.deadline:
            raise JobTimedOut()
        with self.db.session() as s:
            if s.get(Job, self.job_id).cancel_requested:
                raise JobCancelled()


class JobRunner:
    def __init__(self, db: Database, sync: bool = False, workers: int = 2, timeout_minutes: int = 0):
        self.db = db
        self.timeout_seconds = max(0, timeout_minutes) * 60
        self.sync = sync
        self._pool = None if sync else ThreadPoolExecutor(max_workers=workers, thread_name_prefix="job")

    def recover_interrupted(self) -> int:
        with self.db.session() as s:
            jobs = s.scalars(select(Job).where(Job.status.in_(["queued", "running"]))).all()
            for j in jobs:
                j.status, j.finished_at = "interrupted", utcnow()
                j.message = "Interrupted by an application restart."
            return len(jobs)

    def has_active(self, kind: str) -> bool:
        with self.db.session() as s:
            return s.scalar(select(Job.id).where(Job.kind == kind, Job.status.in_(["queued", "running"]))
                            .limit(1)) is not None

    def submit(self, kind: str, payload: dict, fn: Callable[[JobContext, dict], dict], total: int = 0) -> int:
        with self.db.session() as s:
            job = Job(kind=kind, payload=payload, total=total)
            s.add(job)
            s.flush()
            job_id = job.id
        if self.sync:
            self._run(job_id, fn, payload)
        else:
            self._pool.submit(self._run, job_id, fn, payload)
        return job_id

    def _run(self, job_id: int, fn, payload) -> None:
        ctx = JobContext(self.db, job_id, self.timeout_seconds)
        ctx.update(status="running", started_at=utcnow())
        try:
            result = fn(ctx, payload) or {}
            ctx.update(status="completed", result=result, finished_at=utcnow())
        except JobTimedOut:
            ctx.update(status="failed", finished_at=utcnow(),
                       message=f"Stopped after the {self.timeout_seconds // 60}-minute time limit. Items finished before that are saved; run it again to continue.")
        except JobCancelled:
            ctx.update(status="cancelled", message="Cancelled.", finished_at=utcnow())
        except Exception as e:  # noqa: BLE001 - report any failure to the UI
            log.exception("Job %s failed", job_id)
            ctx.update(status="failed", message=redact_text(f"{type(e).__name__}: {e}")[:500], finished_at=utcnow())

    def shutdown(self) -> None:
        if self._pool:
            self._pool.shutdown(wait=False, cancel_futures=True)
