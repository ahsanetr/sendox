"""Contacts and their behavioural timeline (scope M5).

This is the heart of the data layer. Everything the AI later writes is grounded
in what is here: who a person is, what they bought, what they opened.

Both tables are tenant-scoped, so one brand's customer list is unreachable from
another workspace at the database level.
"""

import enum
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy import Enum as SAEnum
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column

from sendox_api.models.base import Base, TenantScoped, Timestamps, UUIDPrimaryKey


class ConsentState(enum.StrEnum):
    """Per-channel permission, tracked separately because the law treats them separately."""

    UNKNOWN = "unknown"
    SUBSCRIBED = "subscribed"
    UNSUBSCRIBED = "unsubscribed"
    # Hard bounce or spam complaint: never contact again, regardless of consent.
    SUPPRESSED = "suppressed"


class EventType(enum.StrEnum):
    """What a contact did. Kept open-ended enough for later channels."""

    SIGNED_UP = "signed_up"
    PLACED_ORDER = "placed_order"
    ABANDONED_CHECKOUT = "abandoned_checkout"
    VIEWED_PRODUCT = "viewed_product"
    EMAIL_SENT = "email_sent"
    EMAIL_OPENED = "email_opened"
    EMAIL_CLICKED = "email_clicked"
    EMAIL_BOUNCED = "email_bounced"
    UNSUBSCRIBED = "unsubscribed"


class Contact(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "contacts"
    __table_args__ = (
        UniqueConstraint("tenant_id", "email", name="uq_contact_tenant_email"),
        # A re-sync must update the same row rather than create a duplicate.
        Index("ix_contact_tenant_shopify_id", "tenant_id", "shopify_customer_id"),
    )

    email: Mapped[str] = mapped_column(String(320), nullable=False, index=True)
    # E.164 so numbers from different countries compare and dedupe correctly.
    phone: Mapped[str | None] = mapped_column(String(20), nullable=True)
    first_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    last_name: Mapped[str | None] = mapped_column(String(120), nullable=True)

    shopify_customer_id: Mapped[str | None] = mapped_column(String(64), nullable=True)

    email_consent: Mapped[ConsentState] = mapped_column(
        SAEnum(ConsentState, name="consent_state", values_callable=lambda e: [m.value for m in e]),
        nullable=False,
        default=ConsentState.UNKNOWN,
    )
    sms_consent: Mapped[ConsentState] = mapped_column(
        SAEnum(ConsentState, name="consent_state", values_callable=lambda e: [m.value for m in e]),
        nullable=False,
        default=ConsentState.UNKNOWN,
    )

    # Open-ended attributes from Shopify or a CSV, queryable without a migration
    # every time a brand has a field we did not anticipate.
    properties: Mapped[dict[str, object]] = mapped_column(JSONB, nullable=False, default=dict)
    tags: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)

    # Denormalised order history. Recomputed on sync so segmentation and the
    # predictive models in M20 do not aggregate the event table on every query.
    orders_count: Mapped[int] = mapped_column(nullable=False, default=0)
    total_spent: Mapped[float] = mapped_column(nullable=False, default=0.0)
    last_order_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    @property
    def full_name(self) -> str | None:
        parts = [p for p in (self.first_name, self.last_name) if p]
        return " ".join(parts) or None

    @property
    def is_emailable(self) -> bool:
        return self.email_consent is ConsentState.SUBSCRIBED

    def __repr__(self) -> str:
        return f"<Contact {self.email}>"


class Event(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    """One thing a contact did, at a point in time."""

    __tablename__ = "events"
    __table_args__ = (
        # Idempotency: replaying a webhook or re-running an import must not
        # duplicate history. Shopify's object id is the external id.
        UniqueConstraint("tenant_id", "type", "external_id", name="uq_event_tenant_type_external"),
        Index("ix_event_contact_time", "contact_id", "occurred_at"),
    )

    contact_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("contacts.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    type: Mapped[EventType] = mapped_column(
        SAEnum(EventType, name="event_type", values_callable=lambda e: [m.value for m in e]),
        nullable=False,
        index=True,
    )
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    external_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    value: Mapped[float | None] = mapped_column(nullable=True)
    meta: Mapped[dict[str, object]] = mapped_column(JSONB, nullable=False, default=dict)

    def __repr__(self) -> str:
        return f"<Event {self.type} @ {self.occurred_at:%Y-%m-%d}>"


class Product(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    """A product from the connected store.

    Needed by two later modules: the Design Agent fills product blocks from it
    (M11 FE-4), and the validation layer checks AI claims against it (M12 FE-1).
    """

    __tablename__ = "products"
    __table_args__ = (
        UniqueConstraint("tenant_id", "shopify_product_id", name="uq_product_tenant_shopify"),
    )

    shopify_product_id: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    handle: Mapped[str | None] = mapped_column(String(500), nullable=True)
    description: Mapped[str | None] = mapped_column(String(), nullable=True)
    product_type: Mapped[str | None] = mapped_column(String(255), nullable=True)
    vendor: Mapped[str | None] = mapped_column(String(255), nullable=True)
    status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    price: Mapped[float | None] = mapped_column(nullable=True)
    currency: Mapped[str | None] = mapped_column(String(10), nullable=True)
    # The featured shot, square-cropped, for a product card.
    image_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    # Every other photograph on the product, uncropped. A product page
    # usually carries the lifestyle shot — the one on a bed, in a room, with
    # a person in it — and keeping only the featured image threw away the
    # only pictures a hero could have used.
    media: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    tags: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)

    # What it used to cost, when it is reduced: the highest `compare_at_price`
    # across the variants, which is the figure a product card strikes through.
    #
    # A structured field because it was prose. The only place a reduction was
    # recorded was a sentence glued to the front of the description — "On
    # sale: 77.00 (was 90.00)." — and a block cannot strike through a
    # sentence. The renderer has had a `compare_at` slot and a `was` colour
    # since the block library was written, and nothing has ever filled them.
    compare_at_price: Mapped[float | None] = mapped_column(nullable=True)
    # Derived from the two prices at ingest rather than compared at read time,
    # so "what is on sale" is a query and not a scan.
    on_sale: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    # Every variant, as the shop states it: id, title, its own price and
    # compare-at, whether it is in stock, and its option values. A product
    # card shows one price; a colour strip needs all of them.
    variants: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default="[]"
    )
    # The option names the shop uses and their values — `{"Farge": ["Isblå",
    # …], "Størrelse": [...]}`. The names are the merchant's own words, which
    # is why nothing here reads a fixed list of colour names.
    options: Mapped[dict[str, list[str]]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="{}"
    )
    # The colourways of one thing, grouped. "Formsydd laken - Isblå" and
    # "Formsydd laken - Mokka" are one product to a customer and eight rows
    # to Shopify, and an email offered twelve rows was an email showing one
    # sheet set twelve times. Derived, never typed: see services/catalogue.py.
    family_key: Mapped[str | None] = mapped_column(String(500), nullable=True, index=True)
    # What distinguishes this row from its siblings — the colour name, where
    # that is what differs. Shown as a swatch rather than as another card.
    family_variant: Mapped[str | None] = mapped_column(String(200), nullable=True)

    # What colour that colourway actually is, read off its own photograph —
    # because Shopify gives a variant a colour *name* and never a hex, so a
    # real brand's colour strip had names and nothing to draw.
    #
    # The confidence is why this is three columns rather than one. A
    # photograph of a made bed answers "Sky" with brown, and a dot in the
    # wrong colour tells a customer something false about what they are
    # buying — worse than no dot. Below `swatch.TRUSTED` the strip shows the
    # name instead. `swatch_source` is "sampled" or "merchant"; a merchant's
    # own answer is never overwritten by a later crawl.
    swatch_hex: Mapped[str | None] = mapped_column(String(8), nullable=True)
    swatch_confidence: Mapped[float] = mapped_column(
        Float, nullable=False, default=0.0, server_default="0"
    )
    swatch_source: Mapped[str | None] = mapped_column(String(16), nullable=True)
    # Why it is as sure as it is, in words the Guidelines screen can show.
    swatch_note: Mapped[str | None] = mapped_column(String(300), nullable=True)

    @property
    def swatch_trusted(self) -> bool:
        """Whether this colour may be drawn as a dot.

        A merchant's own answer always may: they are looking at the product.
        """
        if self.swatch_source == "merchant":
            return bool(self.swatch_hex)
        return bool(self.swatch_hex) and self.swatch_confidence >= 0.55

    @property
    def saving(self) -> float | None:
        """How much off, as a fraction. None when it is not reduced."""
        if not self.on_sale or not self.compare_at_price or self.price is None:
            return None
        if self.compare_at_price <= self.price:
            return None
        return (self.compare_at_price - self.price) / self.compare_at_price

    def __repr__(self) -> str:
        return f"<Product {self.title[:40]}>"


class Collection(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    """A group of products the shop itself publishes, with its address.

    Why it is stored at all: a brief says "an email for all our sheets", and
    the right call to action for that is the shop's own sheets page — not the
    first of twelve product links, and certainly not a URL invented to look
    like one. Without this table the agent had no address for a group of
    products and could only link to individual ones.

    Membership is a list of product ids rather than a join table. It is read
    whole, every time, by one query — "which products are in this collection"
    — and never queried from the other side, so a second table would be two
    writes and a migration for no read it serves.
    """

    __tablename__ = "collections"
    __table_args__ = (
        UniqueConstraint("tenant_id", "shopify_collection_id", name="uq_collection_tenant_shopify"),
    )

    shopify_collection_id: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    handle: Mapped[str | None] = mapped_column(String(500), nullable=True)
    # The page a customer would be sent to. Absolute, because an email cannot
    # follow a relative path.
    url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    image_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    # `shopify_product_id` values, in the order the shop lists them.
    product_ids: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default="[]"
    )
    # What the shop says it holds, which can exceed what we read.
    product_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    def __repr__(self) -> str:
        return f"<Collection {self.title[:40]} ({len(self.product_ids)})>"
