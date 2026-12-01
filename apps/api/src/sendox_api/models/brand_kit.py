"""One brand kit per workspace, in two layers.

**Derived and overrides are separate columns, deliberately.** A crawl
refreshes `derived`; a merchant's corrections live in `overrides` and are
merged on top at read time. Storing the merged result would mean the next
crawl either wipes an edit or has to guess which values were hand-set —
and "guess which of these forty hexes a human chose" has no good answer.

Keeping them apart also makes "what did we work out, and what did you
change" answerable, which is the question a merchant asks the first time an
email comes out the wrong colour.

Both are documents. They are read whole on every render and queried on
never, and a new token should not need a migration while the block library
is still growing.
"""

from typing import Any

from sqlalchemy import DateTime, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from sendox_api.models.base import Base, TenantScoped, Timestamps, UUIDPrimaryKey


class BrandKitRow(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "brand_kits"
    __table_args__ = (UniqueConstraint("tenant_id", name="uq_brand_kit_tenant"),)

    # What derivation last worked out from brand knowledge. Replaced wholesale
    # on each refresh, because it is a cache of a computation and not a record
    # of anybody's decision.
    derived: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)

    # What a person changed. Sparse: only the fields they actually set, so a
    # refresh of `derived` shows through everywhere they did not.
    overrides: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)

    derived_at: Mapped[Any] = mapped_column(DateTime(timezone=True), nullable=True)

    def __repr__(self) -> str:
        return f"<BrandKitRow overrides={len(self.overrides)}>"
