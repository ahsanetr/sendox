"""One rendering of one message into email (scope M11).

Kept rather than recomputed, and kept per attempt rather than overwritten.
Both are the same decision: the HTML is the artifact that would be sent, and an
artifact you regenerate on demand is not the thing you approved — the layout
library has versions, the brand's colours change, the catalogue changes, and
re-rendering next week produces a different email with the same id.

So a render is immutable and numbered. Choosing a different layout writes
version 2 and leaves version 1 readable, which is what makes "this looked right
yesterday" a question with an answer.

`mjml` is stored beside `html` on purpose. The HTML is what inboxes get and is
unreadable by people; the MJML is what the layout actually produced and is
where a rendering bug is diagnosed. Keeping only the HTML would mean debugging
a layout by reading compiled table markup.

`chosen_by` records whether the Design Agent picked the layout or the
deterministic rule did. That distinction is the first thing worth knowing about
a layout choice nobody liked, and it is lost the moment both paths write the
same row.
"""

import enum
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    Enum,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column

from sendox_api.models.base import Base, TenantScoped, Timestamps, UUIDPrimaryKey


class LayoutChoiceSource(enum.StrEnum):
    """Who chose the layout.

    `RULE` is not a failure state. It is the correct outcome when the model is
    unavailable, when it names a layout that does not exist, or when a merchant
    asked for a specific one — and the merchant case is why it is not called
    `FALLBACK`.
    """

    AGENT = "agent"
    RULE = "rule"
    MERCHANT = "merchant"


class EmailRender(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "email_renders"
    __table_args__ = (
        UniqueConstraint("message_id", "version", name="uq_email_render_message_version"),
    )

    message_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("messages.id", ondelete="CASCADE"), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)

    layout_id: Mapped[str] = mapped_column(String(64), nullable=False)
    layout_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    chosen_by: Mapped[LayoutChoiceSource] = mapped_column(
        Enum(LayoutChoiceSource, name="layout_choice_source", native_enum=False, length=16),
        nullable=False,
        default=LayoutChoiceSource.RULE,
    )
    # The agent's own sentence, shown to the merchant beside the preview.
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    confidence: Mapped[str] = mapped_column(String(16), nullable=False, default="")

    mjml: Mapped[str] = mapped_column(Text, nullable=False, default="")
    html: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # Generated from the copy, not stripped from the HTML. See `designer`.
    text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # Gmail clips a message past ~102KB. Stored because it is the number that
    # decides whether the footer is visible, and recomputing it from `html`
    # after a schema change would measure something different.
    html_bytes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    # What was applied, with provenance. See `email_styling.Styling.as_log`.
    styling: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    # The product blocks that went in, as they went in.
    products: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, default=list)
    # MJML compiler errors, plus the cross-client checks from `designer.check`.
    warnings: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)

    # What the design agent decided, and why. The whole plan: the idea in a
    # sentence, every section's purpose, which reference each borrowed from
    # and which element of it. Kept as a document rather than a second table
    # because it is written once, read whole, and queried never — and because
    # the plan's shape is still changing, which a migration per field would
    # make expensive.
    #
    # Empty for a render that came from the old fixed-layout path, which is
    # how the UI knows whether there is a design to show.
    design_plan: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    # The library entries the agent was shown, in the order it saw them, so a
    # design can be traced to the moodboard it came from and not only to the
    # references it admits borrowing from.
    inspirations: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)

    # The EmailSpec this was built from, as the composer assembled it.
    #
    # Stored because the visual QA loop runs in another process on another
    # queue: it photographs this render, and a mechanical repair — drop that
    # band, darken that hero, swap that photograph — is an edit to the spec,
    # which it would otherwise have no way to make. The design plan beside it
    # says what the agent *intended*; this is what was actually built.
    spec: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="{}"
    )

    # The validation of the email this render produced. Stored here because
    # "has this been checked" is a question about the built email, and before
    # this it could only be answered by looking for a separate row that
    # nothing created: not one render in the system had ever been validated,
    # because validation was a button somebody had to press.
    validation_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("validations.id", ondelete="SET NULL"), nullable=True
    )

    prompt_log_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("prompt_logs.id", ondelete="SET NULL"), nullable=True
    )
    rendered_by: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    rendered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    def __repr__(self) -> str:
        return f"<EmailRender {self.layout_id}@{self.layout_version} v{self.version}>"


class EmailReview(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    """One round of looking at a rendered email, with its photographs.

    A row per round rather than a summary on the render, because the point is
    the sequence: what the first attempt scored, what was done about it, and
    whether it got better. A single final score cannot show an improvement,
    and "the design agent produces better emails after a critique" is a claim
    this project has to be able to demonstrate rather than assert.
    """

    __tablename__ = "email_reviews"
    __table_args__ = (UniqueConstraint("render_id", "round", name="uq_email_review_render_round"),)

    render_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("email_renders.id", ondelete="CASCADE"), nullable=False
    )
    message_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("messages.id", ondelete="CASCADE"), nullable=False
    )
    round: Mapped[int] = mapped_column(Integer, nullable=False, default=1)

    # The rubric, scored 0-2 per criterion, and their sum.
    scores: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    total: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    passed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    # One per criterion that scored 0 or 1, with what to do about it.
    findings: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, default=list)
    # What the browser measured, and where the photographs were stored.
    shots: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, default=list)
    # What was actually changed before the next round, in words.
    repairs: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    # Why there is no score, when there is none: no browser in this image, no
    # model configured. An unphotographed email must never read as one that
    # passed.
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")

    prompt_log_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("prompt_logs.id", ondelete="SET NULL"), nullable=True
    )

    def __repr__(self) -> str:
        return f"<EmailReview round={self.round} total={self.total} passed={self.passed}>"
