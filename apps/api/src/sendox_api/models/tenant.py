"""Workspaces — the tenancy boundary."""

from sqlalchemy import Boolean, String
from sqlalchemy.orm import Mapped, mapped_column

from sendox_api.models.base import Base, Timestamps, UUIDPrimaryKey


class Tenant(UUIDPrimaryKey, Timestamps, Base):
    """A brand workspace. Tenancy root, so it is not itself tenant-scoped."""

    __tablename__ = "tenants"

    name: Mapped[str] = mapped_column(String(200), nullable=False)
    slug: Mapped[str] = mapped_column(String(80), nullable=False, unique=True, index=True)
    timezone: Mapped[str] = mapped_column(String(64), nullable=False, default="UTC")

    # A workspace built from a brand's public pages to watch the agents work,
    # not to market to anybody. The brand did not ask for this and has not
    # consented to anything, so `sender.plan` refuses a sandbox workspace
    # outright — the same guard that already stops an unapproved draft or an
    # unverified domain.
    #
    # The flag lives on the tenant rather than on a run because the question
    # is about the workspace's whole reason for existing, and because a guard
    # that reads one column cannot be routed around by a new caller that
    # forgets to pass a parameter.
    sandbox: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    # Where the public pages and catalogue came from. Set for sandbox
    # workspaces, null for a real one, which gets its storefront from the
    # Shopify connection instead.
    source_url: Mapped[str | None] = mapped_column(String(500), nullable=True)

    def __repr__(self) -> str:
        return f"<Tenant {self.slug}>"
