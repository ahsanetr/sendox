"""One validation run over one message (scope M12).

Numbered and kept, like a render, and for a sharper reason. A validation is a
**decision record**: it is the evidence a person had in front of them when they
approved an email, and overwriting it on re-run would destroy the only answer
to "why was this allowed out". When something goes wrong after a send, this row
is the first thing anybody reads.

`approvable` is stored rather than derived at read time. It is computed from
the findings by rules that will change — new checks arrive with M19 and R3 —
and a row that recomputes its own verdict under today's rules would quietly
rewrite what yesterday's approver was told.

`approved_by` and `approved_at` live here rather than on the message because
approval is a judgement about a *specific* validation. Re-validating after an
edit produces a new row that nobody has approved yet, which is correct: the
thing that was approved no longer exists.
"""

import enum
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, Enum, Float, ForeignKey, Integer, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column

from sendox_api.models.base import Base, TenantScoped, Timestamps, UUIDPrimaryKey


class Verdict(enum.StrEnum):
    """What the checks concluded, separate from what a person then decided.

    `BLOCKED` is not `REJECTED`. Blocked means the checks found something that
    must not be sent; rejected would mean a person decided not to send it. The
    first is ours and the second is theirs, and collapsing them would let the
    system claim a human judgement it never received.
    """

    CLEAN = "clean"
    REVIEW = "review"
    # Nothing is known to be wrong, but the email says things nobody gave us.
    # Each is waiting on the merchant: confirm it or remove it. Not approvable
    # until they have, and one click each is all it takes.
    CONFIRM = "confirm"
    BLOCKED = "blocked"
    # The checks could not all run. Treated as unsendable, because an email
    # that passed half its checks is an email nobody checked.
    INCOMPLETE = "incomplete"


class Validation(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "validations"
    __table_args__ = (
        UniqueConstraint("message_id", "version", name="uq_validation_message_version"),
    )

    message_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("messages.id", ondelete="CASCADE"), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)

    verdict: Mapped[Verdict] = mapped_column(
        Enum(Verdict, name="validation_verdict", native_enum=False, length=16),
        nullable=False,
        default=Verdict.REVIEW,
        index=True,
    )
    # Whether a person is permitted to approve this. Stored, not derived.
    approvable: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    # 0 to 1. What it is made of is in `scores`; see `services/validation.py`.
    confidence: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    scores: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)

    # Every Finding, as `findings.Finding.as_log()` writes it.
    findings: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, default=list)
    # What the checker read the email as asserting, whether or not it passed.
    # Kept because "it never spotted the claim" and "it checked and was wrong"
    # are different failures with different fixes.
    claims: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, default=list)
    voice: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)

    # Which checks ran. A validation missing one is INCOMPLETE and says which.
    checks_run: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    checks_skipped: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)

    prompt_log_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("prompt_logs.id", ondelete="SET NULL"), nullable=True
    )
    requested_by: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    # The human decision on *this* validation, if one was made.
    approved_by: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rejected_by: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    rejected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Why a person rejected it. The most valuable text in the table: it is the
    # only signal the agents get about what a human would not send.
    decision_note: Mapped[str] = mapped_column(Text, nullable=False, default="")

    def __repr__(self) -> str:
        return f"<Validation v{self.version} {self.verdict} {self.confidence:.2f}>"
