"""What a brand's own site shows that its emails should: read once, kept with proof.

Three things an email could not have before, each because nothing had read
it, and each a fact about the shop rather than a choice of ours:

- **its button** — corner, case, weight and fill, from its stylesheet
  (`site_buttons`), so every button in an email is the one on its site;
- **its rating** — the exact score and count it publishes, from its home
  page and a handful of product pages (`site_proof`);
- **its colourways** — what colour each one is, from that colourway's own
  photograph (`swatch`).

Kept under `site_facts["look"]` with when it was read and where each answer
came from. A handful of polite requests under the crawler's own name: the
home page, its stylesheets, and at most `PRODUCT_PAGES` product pages, a
second apart.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import structlog
from sqlalchemy import select
from sqlalchemy.orm import Session

from sendox_api.models import BrandProfile, Product, ShopifyStore, Tenant
from sendox_api.services import brand_identity, site_buttons, site_colors, site_proof, swatch

log = structlog.get_logger(__name__)

KEY = "look"
# How many product pages are asked for a rating.
PRODUCT_PAGES = 6
PACE = 1.0
# A rating moves. After this long it is read again.
FRESH_FOR = timedelta(days=14)


def origin_of(session: Session, tenant_id: uuid.UUID) -> str:
    """Where this workspace's shop lives, or "" where nothing says."""
    tenant = session.get(Tenant, tenant_id)
    if tenant is not None and (tenant.source_url or "").startswith("http"):
        return str(tenant.source_url).rstrip("/")
    domain = session.scalar(select(ShopifyStore.shop_domain).limit(1))
    return f"https://{domain}" if domain else ""


def stored(profile: BrandProfile | None) -> dict[str, Any]:
    found = (profile.site_facts or {}).get(KEY) if profile else None
    return found if isinstance(found, dict) else {}


def due(profile: BrandProfile | None) -> bool:
    """Whether the look has never been read, or was read too long ago."""
    read_at = str(stored(profile).get("read_at") or "")
    if not read_at:
        return True
    try:
        return datetime.now(UTC) - datetime.fromisoformat(read_at) > FRESH_FOR
    except ValueError:
        return True


def _product_urls(session: Session, origin: str) -> list[str]:
    """A spread of product pages across the catalogue, not its first six."""
    rows = [
        row
        for row in session.scalars(select(Product).order_by(Product.title))
        if (row.handle or "").strip()
    ]
    urls: list[str] = []
    for row in rows:
        handle = (row.handle or "").strip()
        url = handle if handle.startswith("http") else f"{origin}/products/{handle}"
        if url not in urls:
            urls.append(url)
    if len(urls) <= PRODUCT_PAGES:
        return urls
    step = len(urls) / PRODUCT_PAGES
    return [urls[int(index * step)] for index in range(PRODUCT_PAGES)]


async def read(session: Session, tenant_id: uuid.UUID) -> dict[str, Any]:
    """Read the shop's button, rating and colours, and keep them. Never raises.

    A shop that does not answer leaves a note and the time, so it is not
    asked again on every build.
    """
    origin = origin_of(session, tenant_id)
    profile = session.scalars(select(BrandProfile)).one_or_none()
    look: dict[str, Any] = {"read_at": datetime.now(UTC).isoformat(), "origin": origin}
    if not origin or profile is None:
        look["note"] = "no shop address to read"
    else:
        try:
            await _read_site(session, origin, look)
        except httpx.HTTPError as exc:
            look["note"] = f"the shop did not answer: {type(exc).__name__}"

    colours = await swatch.read_colours(session, tenant_id, pace=0.2)
    look["colours"] = {"read": colours["read"], "trusted": colours["trusted"]}

    if profile is not None:
        # Reassigned rather than mutated: a change inside a JSON value is not seen.
        profile.site_facts = {**(profile.site_facts or {}), KEY: look}
        session.flush()
    log.info(
        "brand_look.read",
        tenant=str(tenant_id),
        button=bool(look.get("button")),
        rating=bool(look.get("rating")),
        colours=look["colours"],
        note=look.get("note", ""),
    )
    return look


async def _read_site(session: Session, origin: str, look: dict[str, Any]) -> None:
    async with httpx.AsyncClient(
        timeout=brand_identity.REQUEST_TIMEOUT,
        follow_redirects=True,
        headers={"User-Agent": brand_identity.USER_AGENT},
    ) as client:
        raw = await brand_identity._get(client, origin, brand_identity.MAX_HTML_BYTES)
        if not raw:
            look["note"] = "the shop's home page could not be read"
            return
        home = raw.decode("utf-8", "replace")
        if brand_identity.not_a_storefront(home):
            look["note"] = "the page served was not the shop"
            return

        css = await brand_identity._stylesheets(client, home, origin, pace=0.5)
        shape = site_buttons.read(css).as_dict()
        roles = site_colors.read(css).as_dict()
        if roles.get("button_bg"):
            shape["fill"] = roles["button_bg"]
            if roles.get("button_text"):
                shape["ink"] = roles["button_text"]
        if shape:
            look["button"] = shape

        pages = [(origin, "", site_proof.read(home))]
        for url in _product_urls(session, origin):
            await asyncio.sleep(PACE)
            body = await brand_identity._get(client, url, brand_identity.MAX_HTML_BYTES)
            if not body:
                continue
            html = body.decode("utf-8", "replace")
            title = html.partition("<title>")[2].partition("</title>")[0].strip()
            pages.append((url, title, site_proof.read(html)))
        rating = site_proof.settle(pages)
        if rating is not None:
            look["rating"] = rating.as_dict()
        look["pages_read"] = len(pages)
