"""The pictures a brand actually has, and what we know about each.

The design agent asks for a photograph by naming one. Before this existed it
had nothing to name, so it described what it wanted — "a calm bedroom photo
in soft neutral tones" — and that description went into the `src` attribute,
compiled without complaint, and rendered as a broken-image icon. A pool of
real pictures is what makes "name one of these" a thing it can obey.

Two sources, both already in hand and both previously thrown away: every
image on a crawled page (the homepage hero, collection banners), and every
piece of product media rather than only the featured shot.

What is measured about each is split by what it costs.

Geometry and luminance are arithmetic over pixels we have already
downloaded, so every surviving image gets them. They are also the ones that
decide whether an email is readable: `hero_overlay` sets white type over a
photograph, and the only thing standing between that and white-on-white is
knowing how bright the photograph is where the type goes.

Subject and mood need a model, so they are tagged lazily, in batches, only
for images that survive the filter, and never twice — `sha256` is the cache
key, and an image whose bytes we have seen keeps the tags we already paid
for even if it appears at a new URL.
"""

from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, Float, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from sendox_api.models.base import Base, TenantScoped, Timestamps, UUIDPrimaryKey


class BrandAsset(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "brand_assets"
    __table_args__ = (
        # The same photograph appears on a product page, the homepage and a
        # collection banner. One row per workspace per image.
        UniqueConstraint("tenant_id", "sha256", name="uq_brand_asset_content"),
        Index("ix_brand_assets_tenant_phash", "tenant_id", "phash"),
    )

    url: Mapped[str] = mapped_column(String(2048), nullable=False)
    # Where it came from: "product" or "page". Not a preference — a product
    # shot and a homepage hero are both usable — but it is the difference
    # between "this is definitely of a thing you sell" and "this is
    # something on your site".
    source: Mapped[str] = mapped_column(String(16), nullable=False, default="page")
    # The product this belongs to, when it came from one.
    product_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # A name a design can ask for. The product's title where there is one,
    # and otherwise derived from the filename, because "name one of these"
    # needs the names to be sayable.
    name: Mapped[str] = mapped_column(String(300), nullable=False, default="")

    # Exact content, for deduplication and as the tagging cache key.
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    # Perceptual hash, for the near-duplicates an exact hash misses: the same
    # photograph served at two sizes, or re-encoded by the CDN.
    phash: Mapped[str] = mapped_column(String(32), nullable=False, default="")

    width: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    height: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    orientation: Mapped[str] = mapped_column(String(12), nullable=False, default="")

    # 0 to 1. The whole image, then its thirds, because a hero's type sits in
    # one of them and the average over the whole picture says nothing about
    # whether that third is dark.
    luminance: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    luminance_top: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    luminance_middle: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    luminance_bottom: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)

    # Which third type can be set in, and which colour it has to be there.
    # "none" means no third is uniform enough to carry type at all, which is
    # the case a darkened copy exists to answer.
    safe_text_area: Mapped[str] = mapped_column(String(12), nullable=False, default="none")
    text_color: Mapped[str] = mapped_column(String(8), nullable=False, default="light")

    # A copy of this image with a gradient burned into it, made only when the
    # original has nowhere type can go. Ours, served by us, because the
    # alternative is white text on a bright photograph.
    darkened_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)

    # What a model said it is a picture of. Null until tagged; tagging is
    # lazy and costs money, so "not tagged yet" and "has no subject" are
    # deliberately different states.
    subject: Mapped[str | None] = mapped_column(Text, nullable=True)
    mood: Mapped[str | None] = mapped_column(Text, nullable=True)
    tagged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # Why an image was kept out, when it was: "too small", "looks like a
    # logo", "duplicate of …". Stored rather than discarded so a merchant
    # wondering where their hero went has an answer.
    rejected: Mapped[str | None] = mapped_column(String(200), nullable=True)

    meta: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)

    @property
    def usable(self) -> bool:
        return self.rejected is None
