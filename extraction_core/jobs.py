"""Job state definitions, progress updates, and cooperative cancellation checks."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.models import Job, utcnow

JOB_STATES = {
    "queued",
    "running",
    "cancelling",
    "cancelled",
    "review",
    "confirmed",
    "failed",
    "partial",
}


def is_cancel_requested(session: Session | None, job_id: str | None) -> bool:
    """Check whether cooperative cancellation has been requested for a job."""
    if session is None or not job_id:
        return False
    session.expire_all()
    val = session.scalar(select(Job.cancel_requested).where(Job.id == job_id))
    return bool(val)


def update_job_progress(
    session: Session | None,
    job_id: str | None,
    *,
    status: str | None = None,
    progress_percent: int | None = None,
    error_message: str | None = None,
    finished: bool = False,
) -> None:
    """Update job progress and status in the database."""
    if session is None or not job_id:
        return
    job = session.get(Job, job_id)
    if job is None:
        return
    if status is not None:
        job.status = status
    if progress_percent is not None:
        job.progress_percent = max(0, min(100, progress_percent))
    if error_message is not None:
        job.error_message = error_message
    if finished:
        job.finished_at = utcnow()
    session.flush()
