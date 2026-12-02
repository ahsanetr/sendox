"""One row per piece of work the UI is waiting on.

Celery already has a result backend, and it is not enough on its own for
two reasons.

It is Redis, so a restart loses every result — and a draft that took four
minutes to write becomes a spinner that never resolves. And a Celery task id
is a bare string with no owner: anybody who guesses one can read what it
returned. A row carries a `tenant_id`, which means row-level security
answers "is this yours" without any endpoint having to remember to ask.

`request_key` is what makes a retry safe. A browser that loses its
connection and resends, or a worker that retries after a timeout, arrives
with the same key and gets the same job back rather than a second four-minute
model call. It is scoped per tenant, because two workspaces asking for the
same thing are two different pieces of work.
"""

from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import DateTime, Index, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from sendox_api.models.base import Base, TenantScoped, Timestamps, UUIDPrimaryKey


class JobState(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


class Job(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "jobs"
    __table_args__ = (
        UniqueConstraint("tenant_id", "request_key", name="uq_job_request_key"),
        Index("ix_jobs_tenant_created", "tenant_id", "created_at"),
    )

    # What was asked for: "write_message", "render_message", "ingest".
    # Named rather than an enum, so adding one is not a migration while the
    # set is still changing.
    kind: Mapped[str] = mapped_column(String(40), nullable=False)
    state: Mapped[JobState] = mapped_column(String(16), nullable=False, default=JobState.QUEUED)

    # The Celery id, for operators. The UI never needs it — it polls this
    # row — but when a task is stuck it is the handle into the worker.
    task_id: Mapped[str | None] = mapped_column(String(64), nullable=True)

    # What the caller sent, minus anything secret. Enough to retry by hand
    # and enough to tell two jobs apart in a list.
    request: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    # What it produced: a message id, a render id, a count.
    result: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    # Why it failed, in the words the user should see. Not a traceback:
    # Sentry has those, and a person reading this wants to know whether to
    # press the button again.
    error: Mapped[str | None] = mapped_column(Text, nullable=True)

    # The caller's idempotency key. Nullable because a job started by the
    # scheduler has no caller to send one.
    request_key: Mapped[str | None] = mapped_column(String(80), nullable=True)

    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    @property
    def settled(self) -> bool:
        return self.state in (JobState.DONE, JobState.FAILED)
