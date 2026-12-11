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
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlparse

import httpx
import structlog
from sqlalchemy import select
from sqlalchemy.orm import Session

from sendox_api.models import Product
from sendox_api.services import product_images

log = structlog.get_logger(__name__)

# The whole catalogue, up to this many. The agent is shown a dozen, but which
# dozen is chosen from all of them, and how many colours a thing comes in is a
# count over all of them: a catalogue cut short states a range cut short.
PRODUCT_LIMIT = 1000

# Shopify serves at most 250 products a page.
CATALOGUE_PAGE = 250
CATALOGUE_PAGES = 4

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

# The other list Shopify serves to anyone: the shop's own groupings, which is
# where "an email for all our sheets" should send a customer.
COLLECTIONS_PATH = "/collections.json"

# How many collections to read membership for. Each one is a request, so this
# is bandwidth taken from somebody's shop: the largest few are the ones a
# brief is likely to be about, and a shop with forty collections does not
# need forty requests to answer "all our sheets".
COLLECTION_LIMIT = 12

# One request a second to somebody else's shop, as everywhere else here.
PACE = 1.0


class CannotIngest(RuntimeError):
    """The URL is unusable, or the shop did not give us anything to work with."""


@dataclass(frozen=True)
class PublicCollection:
    """One of the shop's own groupings, as its public endpoints state it."""

    id: str
    title: str
    handle: str
    url: str
    product_ids: list[str] = field(default_factory=list)
    description: str | None = None
    image_url: str | None = None
    product_count: int = 0


@dataclass
class Catalogue:
    """What a shop publishes about what it sells."""

    products: list[dict[str, object]] = field(default_factory=list)
    currency: str = ""
    note: str = ""
    # The shop's own groupings, with the ids of the products in each. Empty on
    # a shop that publishes none, which is not an error: an email then has
    # products to link to and no collection, which is what it had before.
    collections: list[PublicCollection] = field(default_factory=list)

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
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    found: list[dict[str, Any]] = []
    seen: set[str] = set()
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=True) as client:
            # Page by page until the shop has no more. One page was read
            # before, and cut to sixty: a shop with a hundred and nineteen
            # products had a catalogue of the first sixty, and an email about
            # its pillowcases counted seven colours of twenty-five.
            for page in range(1, CATALOGUE_PAGES + 1):
                if page > 1:
                    await asyncio.sleep(PACE)
                response = await client.get(
                    f"{url}{CATALOGUE_PATH}?limit={CATALOGUE_PAGE}&page={page}", headers=headers
                )
                if response.status_code != 200:
                    if found:
                        break
                    return Catalogue(
                        note=f"no public catalogue at {CATALOGUE_PATH} ({response.status_code})"
                    )
                try:
                    payload = response.json()
                except ValueError:
                    if found:
                        break
                    return Catalogue(note="the catalogue did not return JSON")
                raw = payload.get("products") if isinstance(payload, dict) else None
                batch = [item for item in (raw or []) if isinstance(item, dict)]
                fresh = [item for item in batch if str(item.get("id")) not in seen]
                seen.update(str(item.get("id")) for item in fresh)
                found.extend(fresh)
                if len(batch) < CATALOGUE_PAGE or not fresh or len(found) >= limit:
                    break
    except httpx.HTTPError as exc:
        if not found:
            return Catalogue(note=f"could not reach the catalogue ({exc.__class__.__name__})")

    if not found:
        return Catalogue(note="the catalogue is empty")

    return Catalogue(products=found[:limit], currency="")


async def fetch_collections(
    url: str, *, limit: int = COLLECTION_LIMIT, pace: float = PACE
) -> list[PublicCollection]:
    """The shop's own groupings, and which products are in each.

    `/collections.json` lists them; `/collections/<handle>/products.json`
    says what is inside. That is one request plus one per collection, so the
    list is cut to the largest few and the requests are a second apart — a
    brief is about a big collection ("all our sheets"), never about the one
    with two things in it.

    Never raises. A shop with no collections is a shop whose emails link to
    products, which is what every email did before this existed.
    """
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    found: list[PublicCollection] = []
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=True) as client:
            listing = await client.get(f"{url}{COLLECTIONS_PATH}?limit=250", headers=headers)
            if listing.status_code != 200:
                return []
            payload = listing.json()
            raw = payload.get("collections") if isinstance(payload, dict) else None
            if not isinstance(raw, list):
                return []

            groups = [item for item in raw if isinstance(item, dict) and item.get("handle")]
            # Biggest first: `products_count` is what the shop says it holds.
            groups.sort(key=lambda item: -_count_of(item))

            for index, group in enumerate(groups[:limit]):
                if index:
                    await asyncio.sleep(pace)
                handle = str(group.get("handle"))
                members = await client.get(
                    f"{url}/collections/{handle}/products.json?limit=250", headers=headers
                )
                ids: list[str] = []
                if members.status_code == 200:
                    body = members.json()
                    items = body.get("products") if isinstance(body, dict) else None
                    ids = [
                        str(item.get("id"))
                        for item in (items or [])
                        if isinstance(item, dict) and item.get("id")
                    ]
                image = group.get("image")
                found.append(
                    PublicCollection(
                        id=str(group.get("id") or handle),
                        title=str(group.get("title") or "").strip(),
                        handle=handle,
                        url=f"{url}/collections/{handle}",
                        product_ids=ids,
                        description=plain_text(group.get("body_html"), 600),
                        image_url=(
                            str(image.get("src"))
                            if isinstance(image, dict) and image.get("src")
                            else None
                        ),
                        product_count=_count_of(group) or len(ids),
                    )
                )
    except (httpx.HTTPError, ValueError, TypeError, KeyError) as exc:
        log.info("public_brand.collections_failed", url=url, error=str(exc)[:200])
        return found
    return found


def _count_of(group: dict[str, object]) -> int:
    try:
        return int(str(group.get("products_count") or 0))
    except ValueError:
        return 0


def store_collections(
    session: Session, tenant_id: uuid.UUID, groups: Sequence[PublicCollection]
) -> int:
    """Write the shop's groupings, replacing what each one holds."""
    from sendox_api.services import catalogue as catalogue_store

    written = 0
    for group in groups:
        if not group.title:
            continue
        catalogue_store.upsert_collection(
            session,
            tenant_id,
            shopify_id=group.id,
            title=group.title,
            handle=group.handle or None,
            url=group.url or None,
            description=group.description,
            image_url=group.image_url,
            product_ids=group.product_ids,
            product_count=group.product_count,
        )
        written += 1
    session.flush()
    log.info("public_brand.collections_stored", tenant=str(tenant_id), collections=written)
    return written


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
    body = plain_text(product.get("body_html"))
    return " ".join(part for part in (note, body) if part) or None


def _first_image(product: dict[str, object]) -> str | None:
    images = product.get("images")
    if isinstance(images, list):
        for image in images:
            if isinstance(image, dict) and isinstance(image.get("src"), str):
                src: str = image["src"]
                return src[:1024]
    return None


def plain_text(html: object, limit: int = 2000) -> str | None:
    if not isinstance(html, str) or not html.strip():
        return None
    text = re.sub(r"<[^>]+>", " ", html)
    text = re.sub(r"&[a-z]+;", " ", text)
    return re.sub(r"\s+", " ", text).strip()[:limit] or None


def store_products(
    session: Session,
    tenant_id: uuid.UUID,
    url: str,
    catalogue: Catalogue,
    *,
    language: str | None = None,
    currency: str | None = None,
) -> int:
    """Write the catalogue into this workspace. Idempotent on the shop's id.

    Reuses the `products` table rather than inventing a parallel one, because
    the Design Agent and the claim checker both read it and neither should
    need to know where a product came from. `shopify_product_id` carries the
    public id, which is the same identifier the connected path stores.

    `language` is the brand's, and decides which option name means colour —
    "Farge" on a Norwegian shop — when the rows are grouped into families.

    `currency` is the brand's too, and is used where the feed states none.
    The public feed does not carry one: all 60 of Bosant's products stored a
    null currency, so every price in an email would have rendered as a bare
    "345.00" — a number with no idea what it is.
    """
    from sendox_api.services import catalogue as catalogue_store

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

        price, feed_currency = _first_variant_price(item)
        handle = str(item.get("handle") or "").strip() or None

        # The variants, as structure rather than as a sentence. A block can
        # strike through a figure; it cannot strike through prose.
        variants = catalogue_store.read_variants(item)
        options = catalogue_store.read_options(item, variants)
        from_price, was_price, on_sale = catalogue_store.pricing(variants)
        # The variants' own price wins where they have one: `_first_variant_price`
        # takes the first variant, which on a shop that lists its largest size
        # first is the dearest one.
        price = from_price if from_price is not None else price
        # The shop's own currency where the feed omits it, which is always on
        # `/products.json`. A price is not a number.
        money = str(item.get("currency") or "") or feed_currency or currency or ""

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
            row.currency = money or None
            row.image_url = product_images.square(_first_image(item))
            row.media = product_images.all_media(item)
            row.variants = [variant.as_dict() for variant in variants]
            row.options = options
            row.compare_at_price = was_price
            row.on_sale = on_sale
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
                currency=money or None,
                image_url=product_images.square(_first_image(item)),
                media=product_images.all_media(item),
                tags=[t.strip() for t in str(item.get("tags") or "").split(",") if t.strip()],
                variants=[variant.as_dict() for variant in variants],
                options=options,
                compare_at_price=was_price,
                on_sale=on_sale,
            )
        )
        written += 1

    session.flush()
    # Which rows are colourways of one thing, worked out over the whole
    # catalogue at once: it cannot be known from a single row, because it is
    # a fact about the rows repeating.
    grouped = catalogue_store.assign_families(
        list(session.scalars(select(Product).where(Product.tenant_id == tenant_id))), language
    )
    session.flush()
    log.info(
        "public_brand.catalogue_stored",
        tenant=str(tenant_id),
        products=written,
        in_families=grouped,
    )
    return written


def ingest_catalogue(
    session: Session,
    tenant_id: uuid.UUID,
    url: str,
    *,
    language: str | None = None,
    currency: str | None = None,
) -> tuple[int, str]:
    """Fetch and store in one call, for a caller that is not already async."""
    catalogue = asyncio.run(fetch_catalogue(url))
    if not catalogue.products:
        return 0, catalogue.note or "no products found"
    written = store_products(
        session, tenant_id, url, catalogue, language=language, currency=currency
    )
    store_collections(session, tenant_id, asyncio.run(fetch_collections(url)))
    return written, ""
