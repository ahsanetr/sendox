"""Starting work the caller does not wait for, and reporting how it went.

Writing a draft takes half a minute and building an email takes two to
seven. Holding an HTTP connection open for that is wrong in every
direction: the browser gives up, the proxy gives up, a retry starts a
second four-minute model call, and the person watching has no idea which of
those happened.

So the endpoint creates a row, hands the work to Celery and returns. The
page polls the row. The work is the same work; what changes is that its
progress is a thing with a name.

**Idempotency is the whole point of `request_key`.** A browser that loses
its connection and resends, a user who double-clicks, a proxy that retries
a POST — all arrive with the same key and get the same job back. Without
it, "returns immediately" turns a slow request into two expensive ones.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import structlog
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from sendox_api.models import Job, JobState

log = structlog.get_logger(__name__)

# A job still running after this long is not running. Nothing kills it —
# the worker owns that — but the UI should stop presenting it as live, and
# an operator should see it in a list of things that went quiet.
STALE_AFTER_SECONDS = 1800


def create(
    session: Session,
    tenant_id: uuid.UUID,
    *,
    kind: str,
    request: dict[str, Any] | None = None,
    request_key: str | None = None,
) -> tuple[Job, bool]:
    """The job for this request. Returns `(job, created)`.

    When `request_key` names a job this workspace already has, that one
    comes back and nothing is enqueued — which is what makes a resent POST
    cost nothing instead of starting a second model call.

    The unique constraint is the real guard, not the lookup above it. Two
    requests arriving together both find nothing, both insert, and one of
    them loses — so the loser catches the conflict and reads the winner's
    row rather than failing the caller.
    """
    if request_key:
        existing = session.scalars(select(Job).where(Job.request_key == request_key)).one_or_none()
        if existing is not None:
            log.info("jobs.reused", job=str(existing.id), kind=kind, key=request_key)
            return existing, False

    job = Job(
        tenant_id=tenant_id,
        kind=kind,
        state=JobState.QUEUED,
        request=request or {},
        request_key=request_key,
    )
    session.add(job)
    try:
        session.flush()
    except IntegrityError:
        session.rollback()
        duplicate = session.scalars(select(Job).where(Job.request_key == request_key)).one_or_none()
        if duplicate is None:
            raise
        log.info("jobs.raced", job=str(duplicate.id), kind=kind, key=request_key)
        return duplicate, False

    log.info("jobs.created", job=str(job.id), kind=kind)
    return job, True


def get(session: Session, job_id: uuid.UUID) -> Job | None:
    """One job. Row-level security does the "is it yours" part."""
    return session.get(Job, job_id)


def recent(session: Session, limit: int = 20) -> list[Job]:
    return list(session.scalars(select(Job).order_by(Job.created_at.desc()).limit(limit)))


def claimed(session: Session, job_id: uuid.UUID, task_id: str) -> Job | None:
    """The worker has picked it up."""
    job = session.get(Job, job_id)
    if job is None:
        return None
    job.task_id = task_id
    job.state = JobState.RUNNING
    job.started_at = datetime.now(UTC)
    session.flush()
    return job


def finished(session: Session, job_id: uuid.UUID, result: dict[str, Any]) -> Job | None:
    job = session.get(Job, job_id)
    if job is None:
        return None
    job.state = JobState.DONE
    job.result = result
    job.error = None
    job.finished_at = datetime.now(UTC)
    session.flush()
    log.info("jobs.done", job=str(job_id), kind=job.kind)
    return job


def failed(session: Session, job_id: uuid.UUID, error: str) -> Job | None:
    """Record why, in words the person who pressed the button can act on.

    Not a traceback. Sentry has those; somebody reading this wants to know
    whether pressing it again will help.
    """
    job = session.get(Job, job_id)
    if job is None:
        return None
    job.state = JobState.FAILED
    job.error = error[:1000]
    job.finished_at = datetime.now(UTC)
    session.flush()
    log.warning("jobs.failed", job=str(job_id), kind=job.kind, error=error[:200])
    return job


def as_dict(job: Job) -> dict[str, Any]:
    """What the polling client sees."""
    age = (datetime.now(UTC) - (job.started_at or job.created_at)).total_seconds()
    return {
        "id": str(job.id),
        "kind": job.kind,
        "state": job.state.value if isinstance(job.state, JobState) else str(job.state),
        "settled": job.settled,
        # True for a job that is still "running" long after anything could
        # be. The UI stops showing it as live; nothing is killed, because
        # the worker owns that decision.
        "stalled": not job.settled and age > STALE_AFTER_SECONDS,
        "request": job.request,
        "result": job.result,
        "error": job.error,
        "created_at": job.created_at.isoformat() if job.created_at else None,
        "finished_at": job.finished_at.isoformat() if job.finished_at else None,
    }


__all__ = [
    "STALE_AFTER_SECONDS",
    "as_dict",
    "claimed",
    "create",
    "failed",
    "finished",
    "get",
    "recent",
]
