"""Every prompt this product sends, and what came back (scope M8 FE-6).

FR23.20 asks for a log of each prompt and response with workspace, agent and
timestamp. The reason to want one is narrower than the requirement: when a
merchant says "this email is wrong", the only useful first question is *what
was the model actually given*, and reconstructing that later from today's data
answers a different question — the catalogue has changed, the crawl has re-run,
the brand profile has been edited.

So the row is written **before** the model is called and updated after. A
generation that crashes or times out leaves a log saying what was attempted,
which is the case where the record matters most. The alternative — write on
success — logs everything except the failures.

Two things deliberately live here rather than being recomputed:

- `prompt` and `system` are the literal strings sent. Not the template id plus
  the inputs: that is a recipe, and a recipe plus a changed pantry is not the
  meal that was served.
- `assembly` records what the budgeter did, including which retrieved chunks
  were dropped to fit. "Why did it not mention the guarantee?" is usually
  answered there.
"""

import enum
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, Enum, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column

from sendox_api.models.base import Base, TenantScoped, Timestamps, UUIDPrimaryKey


class PromptStatus(enum.StrEnum):
    """Where a generation got to.

    `QUEUED` and `RETRYING` exist because FR23.21 requires that an unavailable
    model means the request waits rather than fails — so a log row can describe
    work that has not happened yet.
    """

    QUEUED = "queued"
    RUNNING = "running"
    OK = "ok"
    RETRYING = "retrying"
    FAILED = "failed"


class PromptLog(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "prompt_logs"

    # Which agent asked. Free text rather than an enum: agents are added every
    # release, and a migration per agent would be a tax on doing the work.
    agent: Mapped[str] = mapped_column(String(64), nullable=False, index=True)

    template_id: Mapped[str] = mapped_column(String(64), nullable=False)
    template_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)

    system: Mapped[str] = mapped_column(Text, nullable=False, default="")
    prompt: Mapped[str] = mapped_column(Text, nullable=False, default="")
    response: Mapped[str] = mapped_column(Text, nullable=False, default="")

    # Retrieval scores, what was trimmed, the budget. See the module docstring.
    assembly: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)

    status: Mapped[PromptStatus] = mapped_column(
        Enum(PromptStatus, name="prompt_status", native_enum=False, length=16),
        nullable=False,
        default=PromptStatus.QUEUED,
        index=True,
    )
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    model: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    # The estimate the budgeter worked from, kept beside the real figure so the
    # estimate can be checked rather than trusted.
    estimated_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    input_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    # Who asked for it, when there was a person. Null for scheduled work.
    requested_by: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    def __repr__(self) -> str:
        return f"<PromptLog {self.agent}/{self.template_id} {self.status}>"
