"""What a recipient did with an email (scope M17).

Two tables, and the split matters.

`TrackedLink` is the set of destinations a *render* contains, written once
when a run pins that render. `TrackingEvent` is the append-only log of what
happened — one row per open, one per click, never updated, never deduplicated
at write time. Uniques are a `COUNT(DISTINCT send_id)` at read time, which is
the only way to keep "opened twice" and "two people opened" distinguishable.

**The destination of a click lives here, not in the URL.** A redirect endpoint
that takes its target from the request is an open redirect, and an open
redirect on an authenticated sending domain is a phishing kit hosted under the
brand's own DKIM signature. The click URL carries a small integer; this table
turns that integer into a URL. There is no request shape that can point the
redirect somewhere a merchant did not put in their own email.

**`machine` is not a detail.** Gmail's image proxy, Apple's Mail Privacy
Protection, Outlook SafeLinks and every corporate mail scanner fetch images —
and sometimes follow links — on delivery, with no human involved. An open-rate
that counts those is the most common lie in email analytics. The flag is set
at write time from the user agent, so the rollup in M13 can report people
separately from machines rather than discovering the problem later.
"""

import enum
import uuid

from sqlalchemy import Boolean, Enum, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column

from sendox_api.models.base import Base, TenantScoped, Timestamps, UUIDPrimaryKey


class EventKind(enum.StrEnum):
    OPEN = "open"
    CLICK = "click"


class TrackedLink(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    """One destination inside one render.

    Scoped to the render rather than the run: the render is the artifact that
    actually contains the links, and two runs of the same render must resolve
    the same position to the same URL. `position` is stable because it is
    assigned in document order over the de-duplicated link set.
    """

    __tablename__ = "tracked_links"
    __table_args__ = (UniqueConstraint("render_id", "position", name="uq_tracked_link_position"),)

    render_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("email_renders.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    # Small and opaque, so the click URL stays short enough not to wrap in a
    # plain-text client and carries no information about the destination.
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    # The anchor text, for a report that can say "the CTA" rather than
    # printing a storefront URL at a merchant.
    label: Mapped[str] = mapped_column(String(200), nullable=False, default="")

    def __repr__(self) -> str:
        return f"<TrackedLink {self.position} {self.url[:40]}>"


class TrackingEvent(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    """One open or one click. Append-only."""

    __tablename__ = "tracking_events"

    send_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("sends.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    kind: Mapped[EventKind] = mapped_column(
        Enum(EventKind, name="tracking_event_kind", native_enum=False, length=8),
        nullable=False,
        index=True,
    )
    # Null for an open. Set for a click, unless the link was deleted from under
    # it, which `ondelete="SET NULL"` permits so that the click itself survives.
    link_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("tracked_links.id", ondelete="SET NULL"), nullable=True
    )
    # A proxy or scanner fetched this, not a person. See the module docstring.
    machine: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, index=True)
    user_agent: Mapped[str] = mapped_column(String(512), nullable=False, default="")
    # Truncated to a /24 or /48 before it gets here. A marketing tool has no
    # business holding a subscriber's exact address, and the network is all
    # that is ever useful for telling a datacentre proxy from a phone.
    client_network: Mapped[str] = mapped_column(String(64), nullable=False, default="")

    def __repr__(self) -> str:
        return f"<TrackingEvent {self.kind}{' machine' if self.machine else ''}>"
