"""A domain a workspace is allowed to send from (scope M16 FE-1, FE-2).

One row per domain per workspace. It holds what SES told us and what DNS
currently says, and the two are kept apart on purpose: "SES has not verified
this yet" and "the CNAME is missing from your zone" are different problems
with different fixes, and a single `verified` boolean cannot tell a merchant
which one they have.

**The DKIM tokens are stored.** They come from SES at identity creation and
SES will return them again on request, but storing them means the wizard can
show a merchant their records without a round trip to AWS on every page load —
and, more importantly, means the records survive an AWS outage. A merchant
halfway through editing their DNS does not care that SES is down.

**`last_checked_at` is separate from `verified_at`.** DNS is not a thing you
verify once. Records get deleted during an unrelated migration, a zone gets
transferred, a CDN gets switched on over a CNAME. FE-2 asks for re-verification
reminders, and a timestamp of the last *check* is what makes "this was last
confirmed nine weeks ago" sayable.
"""

import enum
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, Enum, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from sendox_api.models.base import Base, TenantScoped, Timestamps, UUIDPrimaryKey


class DomainStatus(enum.StrEnum):
    """Where a domain is in the authentication journey.

    `PENDING` means SES knows about it and DNS does not yet agree. `FAILED` is
    reserved for a domain SES has given up on — it stops polling after 72
    hours — because that needs the records re-issued, not re-checked.
    """

    PENDING = "pending"
    VERIFIED = "verified"
    FAILED = "failed"


class SendingDomain(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "sending_domains"
    __table_args__ = (
        UniqueConstraint("tenant_id", "domain", name="uq_sending_domain_tenant_domain"),
    )

    domain: Mapped[str] = mapped_column(String(253), nullable=False, index=True)
    status: Mapped[DomainStatus] = mapped_column(
        Enum(DomainStatus, name="sending_domain_status", native_enum=False, length=16),
        nullable=False,
        default=DomainStatus.PENDING,
        index=True,
    )

    # What SES says, verbatim. `dkim_status` is SES's own vocabulary
    # (NOT_STARTED / PENDING / SUCCESS / FAILED / TEMPORARY_FAILURE) rather
    # than ours, because translating it would lose the distinction between
    # "failed" and "failed for now".
    ses_verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    dkim_status: Mapped[str] = mapped_column(String(32), nullable=False, default="NOT_STARTED")
    dkim_tokens: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    dkim_hosted_zone: Mapped[str] = mapped_column(
        String(255), nullable=False, default="dkim.amazonses.com"
    )

    # What DNS said at `last_checked_at`, one entry per expected record. See
    # `services/sending_domains.check` for the shape.
    dns_findings: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, default=list)

    # The address campaigns are sent from. Validated to sit inside `domain`,
    # because a From on a domain we have not authenticated is the one mistake
    # this whole module exists to prevent.
    from_address: Mapped[str | None] = mapped_column(String(320), nullable=True)
    from_name: Mapped[str | None] = mapped_column(String(128), nullable=True)

    # Why a check failed, in words a merchant can act on.
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")

    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(nullable=True)

    @property
    def sender(self) -> str:
        """The RFC 5322 From value, or the domain's default."""
        address = self.from_address or f"no-reply@{self.domain}"
        return f"{self.from_name} <{address}>" if self.from_name else address

    def __repr__(self) -> str:
        return f"<SendingDomain {self.domain} {self.status}>"
