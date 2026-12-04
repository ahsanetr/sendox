"""Building a brand from what it publishes, with nobody's permission needed.

The agents are only interesting on a real brand: a real voice, a real
catalogue, real claims to check. Getting a real brand to connect Shopify
means a sales conversation, and a prototype has nothing to trade. So this
builds a workspace out of the two things a shop already serves to anyone:
its pages, and — on Shopify — its catalogue at `/products.json`.

**That endpoint is public by design.** Shopify's own storefront JavaScript
reads it; it is how a theme renders a collection. Fetching it is the same
act as loading the shop in a browser, at the same rate a person would. It
carries no customer data of any kind — titles, prices, images and handles,
which are on the product pages anyway.

**What this does not do is email anyone.** A workspace built here is marked
`sandbox`, and `sender.plan` refuses it. The brand did not ask for this, and
the distance between "we read your public pages to test a layout engine" and
"we emailed your customers" is the entire difference between a study and an
abuse.

**No contacts are created, ever.** There is no public source for them and
there must not be: the only addresses a brand's pages expose belong to the
brand, not to people who agreed to hear from us.
"""

import asyncio
import re
import uuid
from dataclasses import dataclass, field
from urllib.parse import urlparse

import httpx
import structlog
from sqlalchemy import select
from sqlalchemy.orm import Session

from sendox_api.models import Product
from sendox_api.services import product_images

log = structlog.get_logger(__name__)

# Shopify caps this at 250 and the agent is shown far fewer. Asking for more
# than the catalogue block can use is bandwidth taken from somebody's shop.
PRODUCT_LIMIT = 60

# A shop that does not answer quickly is a shop having a bad day. Give up
# rather than retry: this is a convenience, not a dependency.
TIMEOUT = httpx.Timeout(12.0, connect=6.0)

# Identifies the crawler honestly, with somewhere to complain to. A tool that
# reads other people's sites and hides what it is has already decided it is
# doing something it should not.
USER_AGENT = (
    "SendoxResearchBot/0.1 (final year project, COMSATS University Islamabad; "
    "+https://sendox.online/progress)"
)

CATALOGUE_PATH = "/products.json"


class CannotIngest(RuntimeError):
    """The URL is unusable, or the shop did not give us anything to work with."""


@dataclass
class Catalogue:
    """What a shop publishes about what it sells."""

    products: list[dict[str, object]] = field(default_factory=list)
    currency: str = ""
    note: str = ""

    def __len__(self) -> int:
        return len(self.products)


def normalise_url(raw: str) -> str:
    """A bare domain into an origin we can fetch, or a clear refusal.

    Deliberately strict about scheme and host shape. This value becomes the
    base of outbound requests, so "whatever the user typed" is not good
    enough — a malformed host here is a request to somewhere unintended.
    """
    candidate = (raw or "").strip()
    if not candidate:
        raise CannotIngest("enter the brand's website address")
    if "://" not in candidate:
        candidate = f"https://{candidate}"

    parsed = urlparse(candidate)
    if parsed.scheme not in ("http", "https"):
        raise CannotIngest("the address must start with http:// or https://")
    host = (parsed.hostname or "").lower()
    if not host or "." not in host:
        raise CannotIngest(f"{raw!r} does not look like a website address")
    # Never point this at ourselves or at anything inside a private network.
    if host in ("localhost", "127.0.0.1", "::1") or host.endswith(".local"):
        raise CannotIngest("that address is not a public website")
    if re.match(r"^(10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.|169\.254\.)", host):
        raise CannotIngest("that address is on a private network")

    return f"https://{host}"


def brand_name_from(url: str) -> str:
    """A reasonable first guess at the brand's name, for the workspace title."""
    host = urlparse(url).hostname or ""
    stem = re.sub(r"^www\.", "", host).split(".")[0]
    return re.sub(r"[-_]+", " ", stem).title() or "New brand"


async def canonical_origin(url: str) -> str:
    """Follow the shop's own redirects and return where it actually lives.

    `allbirds.com` answers 301 to `www.allbirds.com`. Both are the same shop
    to a person and two different origins to a crawler, which then rejects
    every page it discovers as off-origin and reports the site as empty — a
    silent, total failure that looks like a brand with nothing written on it.

    The catalogue fetch never hit this because it follows redirects. The
    crawler must not, because following redirects off-origin is how a crawler
    ends up somewhere it was not invited; it needs to be told the right origin
    up front instead.
    """
    headers = {"User-Agent": USER_AGENT}
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=True) as client:
            response = await client.get(f"{url}/", headers=headers)
    except httpx.HTTPError:
        # Unreachable right now is not the same as wrong. Let the crawl try
        # the address we were given and report its own failure.
        return url

    final = urlparse(str(response.url))
    host = (final.hostname or "").lower()
    original = (urlparse(url).hostname or "").lower()

    # Accept the redirect only when it differs by a leading `www.`, in either
    # direction. That is the same shop under its canonical name.
    #
    # Anything else is refused and the given host is kept. Shops redirect
    # their root for all sorts of reasons: gymshark.com answers with
    # us.checkout.gymshark.com, a geo-aware checkout host with none of the
    # brand's writing on it. Following a root redirect wherever it leads is
    # how a crawler ends up reading a payment page, and "it told us to" is
    # not a good enough reason to be there.
    acceptable = {original, f"www.{original}", original.removeprefix("www.")}
    if not host or host not in acceptable:
        return url
    return f"{final.scheme or 'https'}://{host}"


async def fetch_catalogue(url: str, *, limit: int = PRODUCT_LIMIT) -> Catalogue:
    """Read `/products.json`, which Shopify serves to anyone.

    A non-Shopify shop simply does not have it, and that is not an error —
    the brand's writing is still worth having, and the Design Agent already
    handles an empty catalogue by choosing a layout that needs no products.
    """
    endpoint = f"{url}{CATALOGUE_PATH}?limit={min(limit, 250)}"
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}

    try:
        async with httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=True) as client:
            response = await client.get(endpoint, headers=headers)
    except httpx.HTTPError as exc:
        return Catalogue(note=f"could not reach the catalogue ({exc.__class__.__name__})")

    if response.status_code != 200:
        return Catalogue(note=f"no public catalogue at {CATALOGUE_PATH} ({response.status_code})")

    try:
        payload = response.json()
    except ValueError:
        return Catalogue(note="the catalogue did not return JSON")

    raw = payload.get("products") if isinstance(payload, dict) else None
    if not isinstance(raw, list) or not raw:
        return Catalogue(note="the catalogue is empty")

    return Catalogue(products=[p for p in raw if isinstance(p, dict)], currency="")


def _first_variant_price(product: dict[str, object]) -> tuple[float | None, str]:
    variants = product.get("variants")
    if not isinstance(variants, list):
        return None, ""
    for variant in variants:
        if not isinstance(variant, dict):
            continue
        raw = variant.get("price")
        try:
            # Shopify gives the price as a decimal string, which is correct of
            # it — binary floats cannot hold 19.99. It is stored as a float
            # here only because the existing column is one.
            return float(str(raw)), str(variant.get("currency") or "")
        except (TypeError, ValueError):
            continue
    return None, ""


def sale_note(product: dict[str, object]) -> str:
    """ "On sale: 77.00 (was 90.00)." — or nothing, if it is not reduced.

    Written into the description because that is the one place both readers
    look: the writing agent is shown it, and the claim checker counts it as
    evidence. Without it "the sale on X" can never be written truthfully —
    the only price on file is the reduced one, with nothing to say it is
    reduced — and the checker would be right to block the word "sale".
    """
    variants = product.get("variants")
    if not isinstance(variants, list):
        return ""
    for variant in variants:
        if not isinstance(variant, dict):
            continue
        try:
            now = float(str(variant.get("price") or 0))
            was = float(str(variant.get("compare_at_price") or 0))
        except ValueError:
            continue
        if was > now > 0:
            saving = round((was - now) / was * 100)
            return f"On sale: {now:.2f} (was {was:.2f}, {saving}% off)."
    return ""


def _description(product: dict[str, object]) -> str | None:
    note = sale_note(product)
    body = _plain(product.get("body_html"))
    return " ".join(part for part in (note, body) if part) or None


def _first_image(product: dict[str, object]) -> str | None:
    images = product.get("images")
    if isinstance(images, list):
        for image in images:
            if isinstance(image, dict) and isinstance(image.get("src"), str):
                src: str = image["src"]
                return src[:1024]
    return None


def _plain(html: object, limit: int = 2000) -> str | None:
    if not isinstance(html, str) or not html.strip():
        return None
    text = re.sub(r"<[^>]+>", " ", html)
    text = re.sub(r"&[a-z]+;", " ", text)
    return re.sub(r"\s+", " ", text).strip()[:limit] or None


def store_products(session: Session, tenant_id: uuid.UUID, url: str, catalogue: Catalogue) -> int:
    """Write the catalogue into this workspace. Idempotent on the shop's id.

    Reuses the `products` table rather than inventing a parallel one, because
    the Design Agent and the claim checker both read it and neither should
    need to know where a product came from. `shopify_product_id` carries the
    public id, which is the same identifier the connected path stores.
    """
    existing = {
        row.shopify_product_id: row
        for row in session.scalars(select(Product).where(Product.tenant_id == tenant_id))
    }

    written = 0
    for item in catalogue.products:
        public_id = str(item.get("id") or "").strip()
        title = str(item.get("title") or "").strip()
        if not public_id or not title:
            continue

        price, currency = _first_variant_price(item)
        handle = str(item.get("handle") or "").strip() or None

        # A product we already have is updated rather than skipped. Skipping
        # made a re-crawl a no-op, which is wrong on its own terms — a price
        # change never arrived — and meant a column added later stayed empty
        # for every product already imported.
        row = existing.get(public_id)
        if row is not None:
            row.title = title[:500]
            row.handle = f"{url}/products/{handle}" if handle else None
            # Rewritten, not kept: a sale that has ended must stop being
            # stated the next time the product is read.
            row.description = _description(item)
            row.product_type = str(item.get("product_type") or "").strip() or None
            row.price = price
            row.currency = currency or None
            row.image_url = product_images.square(_first_image(item))
            row.media = product_images.all_media(item)
            written += 1
            continue

        session.add(
            Product(
                tenant_id=tenant_id,
                shopify_product_id=public_id,
                title=title[:500],
                handle=f"{url}/products/{handle}" if handle else None,
                description=_description(item),
                product_type=(str(item.get("product_type") or "").strip() or None),
                vendor=(str(item.get("vendor") or "").strip() or None),
                status="active",
                price=price,
                currency=currency or None,
                image_url=product_images.square(_first_image(item)),
                media=product_images.all_media(item),
                tags=[t.strip() for t in str(item.get("tags") or "").split(",") if t.strip()],
            )
        )
        written += 1

    session.flush()
    log.info("public_brand.catalogue_stored", tenant=str(tenant_id), products=written)
    return written


def ingest_catalogue(session: Session, tenant_id: uuid.UUID, url: str) -> tuple[int, str]:
    """Fetch and store in one call, for a caller that is not already async."""
    catalogue = asyncio.run(fetch_catalogue(url))
    if not catalogue.products:
        return 0, catalogue.note or "no products found"
    return store_products(session, tenant_id, url, catalogue), ""
