"""A message the Copywriting Agent wrote (scope M10).

One row is one draft email: several subject lines, a preheader, a body in four
named parts, and a call to action. It is stored in parts rather than as a blob
of HTML because every consumer wants a different slice — the Design Agent
(M11) fills a layout with the parts, validation (M12) checks the claims in
`body` against Shopify, and the review screen shows the subjects side by side.
Rendering it to HTML early would throw that structure away and make all three
harder.

**Status starts at `draft` and nothing here can promote it.** FR23.21 is
explicit that unvalidated content is never sent, and the validation layer that
would clear a draft is M12. Until it exists a message can be read and nothing
else, which is the correct state for it to be in rather than an omission.

`prompt_log_id` is not decoration. It is how "why does this email say that?"
gets answered, and it is why the log row is written before the model is called.
"""

import enum
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, Enum, ForeignKey, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column

from sendox_api.models.base import Base, TenantScoped, Timestamps, UUIDPrimaryKey


class MessageChannel(enum.StrEnum):
    EMAIL = "email"
    SMS = "sms"
    WHATSAPP = "whatsapp"


class MessageStatus(enum.StrEnum):
    """The lifecycle, most of which is not built yet.

    Listed in full anyway: the states a draft can reach are a design decision,
    and writing them down is what stops `approved` being invented twice with
    two different meanings when M12 lands.
    """

    DRAFT = "draft"
    VALIDATING = "validating"
    NEEDS_REVIEW = "needs_review"
    APPROVED = "approved"
    REJECTED = "rejected"
    FAILED = "failed"


class Message(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "messages"

    channel: Mapped[MessageChannel] = mapped_column(
        Enum(MessageChannel, name="message_channel", native_enum=False, length=16),
        nullable=False,
        default=MessageChannel.EMAIL,
    )
    status: Mapped[MessageStatus] = mapped_column(
        Enum(MessageStatus, name="message_status", native_enum=False, length=16),
        nullable=False,
        default=MessageStatus.DRAFT,
        index=True,
    )

    # What was asked for, in the merchant's words. Kept because the first
    # question about a disappointing draft is what it was asked to be.
    goal: Mapped[str] = mapped_column(Text, nullable=False, default="")

    # Three to five, in the order the agent ranked them. The first is the
    # default rather than the chosen one — choosing is the merchant's job.
    subject_variants: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    preheader: Mapped[str] = mapped_column(Text, nullable=False, default="")

    # {hook, value, proof, close} — see services/copywriter.py.
    body: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    cta: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)

    # Which tokens the copy actually uses, and which products or pages the
    # agent says it took its facts from. `sources` is what M12 will check.
    tokens_used: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    sources: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)

    # Claims the merchant confirmed with one click when the checker asked
    # "please confirm". Each is their statement from then on, exactly as the
    # brief is, and the checker reads it as a source on every later pass.
    confirmed_claims: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default="[]"
    )

    # What the agent could not say honestly from the context it was given.
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")

    # Problems found on the way in: an invented token, a subject over length.
    # Not validation (M12) — just the checks worth doing on our own output.
    warnings: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)

    prompt_log_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("prompt_logs.id", ondelete="SET NULL"), nullable=True
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    model: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    generated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    def __repr__(self) -> str:
        subject = self.subject_variants[0] if self.subject_variants else "(no subject)"
        return f"<Message {self.status} {subject!r}>"
