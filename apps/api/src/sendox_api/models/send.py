"""One dispatch, and one email inside it (scope M16 FE-5, FE-7).

Two tables, because a send has two granularities and conflating them is how
these systems lose track of what happened. A `SendRun` is the thing a person
starts, pauses and stops; a `Send` is the thing that either reached somebody
or did not. "The campaign failed" is almost never true — forty of three
thousand failed, and the other 2,960 arrived.

**A `Send` row exists before the email does.** The whole audience is written
out as `queued` rows in one transaction, and only then does anything dispatch.
That costs a bulk insert and buys three things: the run's total is known
rather than estimated, a worker that dies mid-batch leaves rows that are
visibly unfinished instead of recipients nobody can name, and a resumed run
can find exactly what it has not done yet.

**`(run_id, email)` is unique.** The retry path exists to re-send a message
that failed, and the one thing worse than not sending is sending twice. The
constraint makes a double-dispatch a database error at the moment it is
attempted rather than a complaint from a customer a day later.

**The terminal statuses SES reports later are declared now.** `DELIVERED`,
`BOUNCED` and `COMPLAINED` arrive by SNS in M18 and nothing in this module
writes them. They are in the enum anyway so that the state machine is
designed once, rather than `bounced` being invented twice with two meanings.
"""

import enum
import uuid
from datetime import datetime

from sqlalchemy import (
    DateTime,
    Enum,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column

from sendox_api.models.base import Base, TenantScoped, Timestamps, UUIDPrimaryKey


class RunStatus(enum.StrEnum):
    """What a dispatch is doing.

    `PAUSED` and `STOPPED` are both human decisions and they are different:
    paused resumes where it left off, stopped cancels every queued row and
    cannot be resumed. A single "cancelled" would make the reversible action
    and the irreversible one indistinguishable in the log.
    """

    QUEUED = "queued"
    SENDING = "sending"
    PAUSED = "paused"
    SENT = "sent"
    STOPPED = "stopped"
    FAILED = "failed"


class SendStatus(enum.StrEnum):
    """What happened to one email.

    `SUPPRESSED` is not a failure. It means we deliberately did not send —
    the address bounced before, or unsubscribed, or the sandbox will not
    accept it — and counting those as failures makes every run in sandbox
    look broken.
    """

    QUEUED = "queued"
    SENT = "sent"
    FAILED = "failed"
    CANCELLED = "cancelled"
    SUPPRESSED = "suppressed"
    # Written by M18 from SNS notifications. Nothing here sets them.
    DELIVERED = "delivered"
    BOUNCED = "bounced"
    COMPLAINED = "complained"


# Statuses that mean the work for this row is over, whatever the outcome.
TERMINAL = frozenset(
    {
        SendStatus.SENT,
        SendStatus.FAILED,
        SendStatus.CANCELLED,
        SendStatus.SUPPRESSED,
        SendStatus.DELIVERED,
        SendStatus.BOUNCED,
        SendStatus.COMPLAINED,
    }
)


class SendRun(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "send_runs"

    message_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("messages.id", ondelete="CASCADE"), nullable=False
    )
    # Which render went out. Pinned rather than looked up at send time: a
    # merchant who rebuilds the email while a run is in flight must not change
    # what the second half of the list receives.
    render_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("email_renders.id", ondelete="SET NULL"), nullable=True
    )
    sending_domain_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("sending_domains.id", ondelete="SET NULL"), nullable=True
    )
    # Copied rather than joined, for the same reason as `render_id`: the From
    # a recipient saw is a fact about the past.
    sender: Mapped[str] = mapped_column(String(384), nullable=False, default="")
    subject: Mapped[str] = mapped_column(Text, nullable=False, default="")

    status: Mapped[RunStatus] = mapped_column(
        Enum(RunStatus, name="send_run_status", native_enum=False, length=16),
        nullable=False,
        default=RunStatus.QUEUED,
        index=True,
    )
    # Denormalised counters. Recomputing them from `sends` on every dashboard
    # poll is a sequential scan per request over the one table that grows
    # fastest in this product.
    total: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    sent_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    failed_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    suppressed_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    # Why it stopped, when a person or a guard stopped it.
    stop_reason: Mapped[str] = mapped_column(Text, nullable=False, default="")

    requested_by: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    @property
    def done(self) -> int:
        return self.sent_count + self.failed_count + self.suppressed_count

    @property
    def is_running(self) -> bool:
        return self.status in (RunStatus.QUEUED, RunStatus.SENDING)

    def __repr__(self) -> str:
        return f"<SendRun {self.status} {self.done}/{self.total}>"


class Send(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "sends"
    __table_args__ = (UniqueConstraint("run_id", "email", name="uq_send_run_email"),)

    run_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("send_runs.id", ondelete="CASCADE"), nullable=False
    )
    contact_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("contacts.id", ondelete="SET NULL"), nullable=True
    )
    # Copied off the contact. A contact who changes their address later does
    # not change where this message went.
    email: Mapped[str] = mapped_column(String(320), nullable=False)

    status: Mapped[SendStatus] = mapped_column(
        Enum(SendStatus, name="send_status", native_enum=False, length=16),
        nullable=False,
        default=SendStatus.QUEUED,
        index=True,
    )
    # SES's id, which is how an SNS notification in M18 finds its way back to
    # this row. Indexed for that lookup, not for ours.
    ses_message_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    def __repr__(self) -> str:
        return f"<Send {self.email} {self.status}>"
