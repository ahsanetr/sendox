"""Turning a brand's images into a pool the design agent can name.

The order of work here is set by what each step costs.

**Filtering is free and removes most of the problem.** A storefront's
markup is full of pictures that are not photography: the logo in the header,
payment-method icons in the footer, an SVG sprite sheet, a tracking pixel.
They are small, and smallness is a better test than any filename pattern
because a theme that calls its logo `header-brand-mark-v2.png` still serves
it at 180 pixels wide.

**Geometry and luminance are arithmetic** over bytes already downloaded, so
every surviving image gets them. They also carry the most weight: a hero
sets white type over a photograph, and the thing between that and
white-on-white is knowing how bright the picture is in the third where the
type goes.

**Subject and mood need a model**, so they are tagged lazily, in batches,
and never twice. The cache key is the image's own bytes, so the same
photograph at a new URL costs nothing.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
import structlog
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from sendox_api.config import Settings
from sendox_api.models import BrandAsset
from sendox_api.services import asset_store

log = structlog.get_logger(__name__)

USER_AGENT = "SendoxBot/0.1 (+https://sendox.online/bot)"
REQUEST_TIMEOUT = httpx.Timeout(15.0, connect=5.0)

# Below this an image is furniture, not photography. A 600px email column
# means anything narrower than 400 is being upscaled to fill it, which looks
# worse than leaving the section out.
MIN_WIDTH = 400
MIN_HEIGHT = 200

MAX_IMAGE_BYTES = 12_000_000

# Hamming distance between two perceptual hashes below which two images are
# the same photograph. 64 bits, so 5 is under 8% of them differing — tight
# enough that two genuinely different shots of the same bedding survive.
NEAR_DUPLICATE_BITS = 5

# How much a picture's pixels must vary to be a picture at all. Measured
# across the pixels themselves rather than across the averages of its
# thirds: random detail averages to the same value in every third, so
# comparing band averages threw out exactly the photographs it was meant to
# keep. Taken between the 5th and 95th percentile so one blown highlight
# does not vouch for an otherwise blank panel.
FLAT_SPREAD = 0.06

# Contrast ratio white type needs against the third it sits in. Below this
# the photograph gets a darkened copy rather than unreadable type.
MIN_OVERLAY_CONTRAST = 4.5

# Names that are furniture whatever their size. Kept short on purpose: size
# does the real work, and a long list of patterns is a long list of ways to
# throw away a brand's best photograph.
FURNITURE = re.compile(
    r"(?:^|[/_-])(?:logo|icon|sprite|favicon|badge|payment|visa|mastercard|klarna|vipps"
    r"|placeholder|spacer|pixel|loader|arrow|chevron)(?:[/_.-]|$)",
    re.IGNORECASE,
)


@dataclass
class Measured:
    """Everything arithmetic can say about an image."""

    sha256: str
    phash: str
    width: int
    height: int
    orientation: str
    luminance: float
    luminance_top: float
    luminance_middle: float
    luminance_bottom: float
    safe_text_area: str
    text_color: str
    flat: bool


# ------------------------------------------------------------- measurement


def _relative_luminance(r: float, g: float, b: float) -> float:
    """WCAG relative luminance, for channels already scaled to 0..1."""

    def channel(value: float) -> float:
        return value / 12.92 if value <= 0.03928 else ((value + 0.055) / 1.055) ** 2.4

    return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)


def contrast(one: float, two: float) -> float:
    """Contrast ratio between two relative luminances."""
    light, dark = max(one, two), min(one, two)
    return (light + 0.05) / (dark + 0.05)


def perceptual_hash(image: object) -> str:
    """A 64-bit difference hash, as 16 hex characters.

    Difference rather than average: it compares each pixel with its right
    neighbour, so it survives the brightness and contrast changes a CDN's
    re-encoding introduces, which an average hash does not.
    """
    from PIL import Image as Pillow

    small = image.convert("L").resize((9, 8), Pillow.Resampling.LANCZOS)  # type: ignore[attr-defined]
    pixels = _pixels(small)
    bits = 0
    for row in range(8):
        for col in range(8):
            left = pixels[row * 9 + col]
            right = pixels[row * 9 + col + 1]
            bits = (bits << 1) | (1 if left > right else 0)
    return f"{bits:016x}"


def hamming(one: str, two: str) -> int:
    """How many bits differ between two hex hashes."""
    if not one or not two or len(one) != len(two):
        return 64
    return bin(int(one, 16) ^ int(two, 16)).count("1")


def _pixels(image: object) -> list[Any]:
    """Every pixel, under whichever name this Pillow calls it.

    `getdata` is deprecated for removal in Pillow 14 and `get_flattened_data`
    does not exist before 13, and the pin allows both.
    """
    reader = getattr(image, "get_flattened_data", None) or image.getdata  # type: ignore[attr-defined]
    return list(reader())


def measure(data: bytes) -> Measured | None:
    """Geometry and luminance. None if the bytes are not a readable image."""
    from PIL import Image as Pillow
    from PIL import UnidentifiedImageError

    try:
        image = Pillow.open(io.BytesIO(data))
        image.load()
    except (UnidentifiedImageError, OSError, ValueError):
        return None

    width, height = image.size
    rgb = image.convert("RGB")
    # Small enough to be quick, large enough that a third is still a third.
    rgb.thumbnail((120, 120))

    def band(top: float, bottom: float) -> float:
        w, h = rgb.size
        box = rgb.crop((0, int(h * top), w, max(int(h * bottom), int(h * top) + 1)))
        pixels = _pixels(box)
        if not pixels:
            return 0.0
        return sum(_relative_luminance(r / 255, g / 255, b / 255) for r, g, b in pixels) / len(
            pixels
        )

    whole = band(0.0, 1.0)
    top, middle, bottom = band(0.0, 1 / 3), band(1 / 3, 2 / 3), band(2 / 3, 1.0)

    # Flatness, across the pixels themselves.
    every = sorted(_relative_luminance(r / 255, g / 255, b / 255) for r, g, b in _pixels(rgb))
    low = every[int(len(every) * 0.05)] if every else 0.0
    high = every[int(len(every) * 0.95)] if every else 0.0

    # The darkest third wins, because white type is what the hero block sets
    # and white needs dark behind it. A third light enough that near-black
    # type would read is offered as such instead.
    thirds = {"top": top, "middle": middle, "bottom": bottom}
    darkest = min(thirds, key=lambda k: thirds[k])
    lightest = max(thirds, key=lambda k: thirds[k])

    if contrast(1.0, thirds[darkest]) >= MIN_OVERLAY_CONTRAST:
        safe, colour = darkest, "light"
    elif contrast(0.0, thirds[lightest]) >= MIN_OVERLAY_CONTRAST:
        safe, colour = lightest, "dark"
    else:
        safe, colour = "none", "light"

    return Measured(
        sha256=hashlib.sha256(data).hexdigest(),
        phash=perceptual_hash(image),
        width=width,
        height=height,
        orientation=(
            "landscape"
            if width > height * 1.15
            else "portrait"
            if height > width * 1.15
            else "square"
        ),
        luminance=round(whole, 4),
        luminance_top=round(top, 4),
        luminance_middle=round(middle, 4),
        luminance_bottom=round(bottom, 4),
        safe_text_area=safe,
        text_color=colour,
        flat=(high - low) < FLAT_SPREAD,
    )


# ---------------------------------------------------------------- filtering


def name_from(url: str) -> str:
    """Something sayable, from a filename nobody wrote to be said."""
    stem = Path(urlparse(url).path).stem
    words = re.split(r"[_\-.]+", stem)
    kept = [w for w in words if w and not w.isdigit() and len(w) < 24]
    # Shopify appends a uuid to re-uploaded files; it is not part of a name.
    kept = [w for w in kept if not re.fullmatch(r"[0-9a-f]{8,}", w.lower())]
    return " ".join(kept[:6]).strip() or stem[:60]


def reject_reason(url: str, measured: Measured | None) -> str | None:
    """Why this image is not photography, or None if it is."""
    if urlparse(url).path.lower().endswith(".svg"):
        return "vector, not a photograph"
    if FURNITURE.search(urlparse(url).path):
        return "looks like site furniture"
    if measured is None:
        return "not a readable image"
    if measured.width < MIN_WIDTH or measured.height < MIN_HEIGHT:
        return f"too small ({measured.width}x{measured.height})"
    if measured.flat:
        return "a flat colour, not a picture"
    return None


# -------------------------------------------------------------- collecting


async def fetch(client: httpx.AsyncClient, url: str) -> bytes | None:
    try:
        response = await client.get(url)
    except httpx.HTTPError:
        return None
    if response.status_code != 200:
        return None
    content = response.content
    return content[:MAX_IMAGE_BYTES] if content else None


async def collect(
    session: Session,
    tenant_id: uuid.UUID,
    candidates: list[tuple[str, str, str | None, str]],
) -> dict[str, int]:
    """Download, measure, filter and store. Returns what happened, by outcome.

    `candidates` are `(url, source, product_id, name)`. Everything already
    stored for this workspace is skipped by URL before anything is
    downloaded, so a re-crawl costs almost nothing.
    """
    known = list(session.scalars(select(BrandAsset)))
    known_urls = {row.url for row in known}
    by_sha = {row.sha256: row for row in known}
    hashes = [(row.phash, row.sha256) for row in known if row.phash]

    counts = {"kept": 0, "rejected": 0, "duplicate": 0, "unreachable": 0, "skipped": 0}

    async with httpx.AsyncClient(
        timeout=REQUEST_TIMEOUT, follow_redirects=True, headers={"User-Agent": USER_AGENT}
    ) as client:
        for url, source, product_id, name in candidates:
            if url in known_urls:
                counts["skipped"] += 1
                continue
            known_urls.add(url)

            # Cheap rejections first: no point downloading an SVG sprite.
            early = reject_reason(url, None)
            if early and early != "not a readable image":
                counts["rejected"] += 1
                continue

            data = await fetch(client, url)
            if data is None:
                counts["unreachable"] += 1
                continue

            measured = measure(data)
            why = reject_reason(url, measured)
            if why or measured is None:
                counts["rejected"] += 1
                continue

            if measured.sha256 in by_sha:
                counts["duplicate"] += 1
                continue
            if any(hamming(measured.phash, other) <= NEAR_DUPLICATE_BITS for other, _ in hashes):
                counts["duplicate"] += 1
                continue

            row = BrandAsset(
                tenant_id=tenant_id,
                url=url,
                source=source,
                product_id=product_id,
                name=(name or name_from(url))[:300],
                sha256=measured.sha256,
                phash=measured.phash,
                width=measured.width,
                height=measured.height,
                orientation=measured.orientation,
                luminance=measured.luminance,
                luminance_top=measured.luminance_top,
                luminance_middle=measured.luminance_middle,
                luminance_bottom=measured.luminance_bottom,
                safe_text_area=measured.safe_text_area,
                text_color=measured.text_color,
            )
            session.add(row)
            by_sha[measured.sha256] = row
            hashes.append((measured.phash, measured.sha256))
            counts["kept"] += 1

    session.flush()
    log.info("assets.collected", tenant=str(tenant_id), **counts)
    return counts


def usable(session: Session, tenant_id: uuid.UUID) -> list[BrandAsset]:
    """Every picture this workspace can put in an email."""
    return list(
        session.scalars(
            select(BrandAsset)
            .where(BrandAsset.rejected.is_(None))
            .order_by(BrandAsset.source.desc(), BrandAsset.width.desc())
        )
    )


def store_derived(
    settings: Settings,
    tenant_id: uuid.UUID,
    name: str,
    data: bytes,
    origin: str,
    *,
    content_type: str = "image/jpeg",
) -> str:
    """Write an image we made, and return the absolute URL to serve it from.

    Absolute, not a path, because the two storage backends disagree about who
    owns the origin: an S3 object's URL is fixed by the bucket, while a local
    file is served by whichever host this process is answering on. Returning a
    path and leaving the caller to prefix it meant every caller had to know
    which backend was in use. They now get a URL that works.

    `tenant_id` keys the object so a workspace purge is a prefix delete, and so
    two workspaces never share one content-addressed file — see `asset_store`.
    """
    key = asset_store.asset_key(tenant_id, name)
    url = asset_store.put(settings, key, data, content_type=content_type)
    # Local mode returns a path; S3 returns the object's own URL.
    if url.startswith("/"):
        return f"{origin.rstrip('/')}{url}"
    return url


def servable(settings: Settings, origin: str) -> str:
    """Why an image we make here could not be served from `origin`, if so.

    A file written to local disk is served by *this* process, and the origin
    an email is built against is whatever `TRACKING_BASE_URL` says — which on
    a laptop pointed at the deployed API is a different machine entirely. The
    URL then looks perfect and 404s.

    Found by looking: a darkened hero written locally and addressed to the
    deployed host rendered as a black band with the headline squeezed into
    its top third, and the design critic — correctly — scored the hero zero
    for a storage mistake. A derived image that cannot be served is worse
    than no derived image, so the caller skips the derivation instead.
    """
    if asset_store.configured(settings):
        return ""
    host = urlparse(origin).hostname or ""
    if host in ("localhost", "127.0.0.1", "0.0.0.0", "", "host.docker.internal"):
        return ""
    return (
        f"images are stored on local disk here, so {origin} cannot serve them; "
        "set the asset bucket or point TRACKING_BASE_URL at this process"
    )


def settings_dir(settings: Settings) -> Path:
    """Where derived images — darkened heroes — are written."""
    directory = Path(settings.assets_dir)
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def candidates(session: Session) -> list[tuple[str, str, str | None, str]]:
    """Every image this workspace has shown us, as `(url, source, product, name)`.

    Both sources were already in the database and neither was being used.
    Product media is first because a picture attached to a product is known
    to be of something the brand sells, and a name taken from the product's
    title is one a design can actually ask for — where a page image's name
    has to be guessed from its filename.
    """
    from sendox_api.models import BrandPage, Product

    out: list[tuple[str, str, str | None, str]] = []
    seen: set[str] = set()

    def add(url: str, source: str, product_id: str | None, name: str) -> None:
        clean = (url or "").strip()
        if clean.startswith("//"):
            clean = "https:" + clean
        if not clean.startswith(("http://", "https://")) or clean in seen:
            return
        seen.add(clean)
        out.append((clean, source, product_id, name))

    # The brand's own scene photography first: what it put on its home page
    # and its collection banners. These are the pictures a hero wants, and
    # under a ceiling they must not be the ones that are cut.
    scene_roles = ("home", "collection", "about")
    # In a stated order. Unordered, the database returned pages in whatever
    # order it liked, and since the ceiling keeps the first hundred-odd and a
    # near-duplicate keeps whichever copy came first, two readings of the
    # same shop ended up with different pictures.
    pages = list(session.scalars(select(BrandPage).order_by(BrandPage.url)))
    # Only what the latest reading of the site saw. Pages are kept across
    # crawls, so a workspace read five times held pictures from pages the
    # crawl no longer chooses, and looked nothing like the same shop read
    # once. Skipped when the latest crawl was stopped almost at once: a shop
    # that refused us after two pages has not lost its pictures.
    latest = max((page.crawled_at for page in pages if page.crawled_at), default=None)
    if latest is not None:
        fresh = [
            page for page in pages if page.crawled_at and latest - page.crawled_at <= SAME_CRAWL
        ]
        if len(fresh) >= MIN_PAGES_TO_TRUST:
            pages = fresh
    pages.sort(key=lambda page: 0 if (page.role or page.kind) in scene_roles else 1)
    for page in pages:
        if (page.role or page.kind) == "product":
            continue
        for url in page.images or []:
            add(url, "page", None, "")

    for product in session.scalars(select(Product).order_by(Product.shopify_product_id)):
        for index, url in enumerate((product.media or [])[:MAX_PER_PRODUCT]):
            # "Salvie sengesett" for the first, "Salvie sengesett 2" after —
            # distinct enough to name, obvious enough to mean something.
            suffix = "" if index == 0 else f" {index + 1}"
            add(url, "product", product.shopify_product_id, f"{product.title}{suffix}")

    return out[:MAX_CANDIDATES]


# Pages stamped within this of the newest belong to the same crawl.
SAME_CRAWL = timedelta(minutes=30)
# A crawl that read fewer pages than this was cut short too early to judge by.
MIN_PAGES_TO_TRUST = 4


def forget_unseen(session: Session, wanted: list[tuple[str, str, str | None, str]]) -> int:
    """Drop pictures the site no longer shows, so the pool is the shop as it is.

    Only what the crawler found itself. A picture the merchant added, pinned,
    relabelled or excluded is their decision and outlives any crawl.
    """
    keep = {url for url, *_ in wanted}
    if not keep:
        return 0
    gone = 0
    for row in session.scalars(
        select(BrandAsset).where(BrandAsset.source.in_(("page", "product")))
    ):
        meta = row.meta or {}
        if row.url in keep or meta.get("pinned") or meta.get("shot_by") or row.rejected == EXCLUDED:
            continue
        session.delete(row)
        gone += 1
    session.flush()
    return gone


async def build_pool(settings: Settings, session: Session, tenant_id: uuid.UUID) -> dict[str, int]:
    """Collect this workspace's pictures and describe the best of them.

    This is the step that was written and never called. Without it the
    designer is told the brand has no pictures, rules out every block that
    needs one, and produces a letter — for a cosmetics brand with four
    thousand product photographs.
    """
    wanted = candidates(session)
    forgotten = forget_unseen(session, wanted)
    counts = {**await collect(session, tenant_id, wanted), "forgotten": forgotten}
    # Every picture kept, not the first two dozen. A picture nobody has
    # looked at is filed by where it was found — anything from a page as a
    # scene — and that guess was shown as if it were known. So a shop read
    # once showed mostly "scenes", the same shop read three times showed
    # them sorted properly, and the two looked like different shops.
    described = await tag(settings, session, tenant_id, limit=DESCRIBED_ON_BUILD)
    return {**counts, "described": described.get("tagged", 0)}


async def add_by_url(session: Session, tenant_id: uuid.UUID, url: str) -> BrandAsset | None:
    """A picture the merchant pointed at, by its address. Pinned, since they chose it.

    The address is kept and the file is not copied: a Shopify CDN link is
    stable, versioned, and resized on request, which is everything a copy of
    ours would have to reimplement.
    """
    await collect(session, tenant_id, [(url.strip(), "merchant", None, name_from(url))])
    row = session.scalars(select(BrandAsset).where(BrandAsset.url == url.strip())).first()
    if row is not None and row.rejected is None:
        row.meta = {**(row.meta or {}), "pinned": True}
        session.flush()
    return row


# ------------------------------------------------- making a hero readable


# How dark the gradient gets at the very edge of the image, 0 to 1. Enough to
# carry white type, not so much that the photograph becomes a black bar.
GRADIENT_STRENGTH = 0.72

# The share of the image the gradient covers, from the chosen edge inward.
GRADIENT_EXTENT = 0.55


def needs_darkening(asset: BrandAsset) -> bool:
    """Whether white type would be unreadable anywhere on this picture.

    Bosant's photography is bright — 163 of 194 of its images want dark type
    — and `hero_overlay` sets white. Without this the choice is between an
    unreadable hero and never using a hero at all.
    """
    return asset.text_color != "light"


def darken(data: bytes, area: str = "bottom") -> bytes | None:
    """A copy of the photograph with a gradient burned into one end.

    Burned in rather than layered in CSS because this is email: Outlook
    ignores a gradient overlay, and a hero whose legibility depends on one
    is a hero that is illegible for a third of the list.
    """
    from PIL import Image as Pillow
    from PIL import UnidentifiedImageError

    try:
        image = Pillow.open(io.BytesIO(data)).convert("RGB")
    except (UnidentifiedImageError, OSError, ValueError):
        return None

    width, height = image.size
    # One column of alpha, stretched across the width: a gradient is the
    # same at every x, so building it a pixel at a time would be the same
    # arithmetic several thousand times over.
    column = Pillow.new("L", (1, height), 0)
    span = max(int(height * GRADIENT_EXTENT), 1)
    peak = int(255 * GRADIENT_STRENGTH)
    for step in range(span):
        # Eased rather than linear, so the photograph fades out instead of
        # ending at a visible line. `step` counts from the chosen edge
        # inward, so the darkest pixel is always at the edge.
        strength = int(peak * (1 - (step / span) ** 1.6))
        row = step if area == "top" else height - 1 - step
        column.putpixel((0, row), strength)

    mask = column.resize((width, height))
    shade = Pillow.new("RGB", (width, height), (0, 0, 0))
    out = Pillow.composite(shade, image, mask)

    buffer = io.BytesIO()
    out.save(buffer, format="JPEG", quality=86, optimize=True)
    return buffer.getvalue()


async def darkened_url(
    settings: Settings,
    session: Session,
    asset: BrandAsset,
    origin: str,
    area: str = "bottom",
) -> str | None:
    """The darkened copy's URL, made and cached on first use.

    `area` is where the *type* goes, which the caller knows and this does
    not. Choosing it here from the image's own luminance was the bug: a
    photograph whose bottom was brighter than its top had its top darkened,
    while `hero_overlay` sets its words at the bottom by default — so the
    gradient landed everywhere except under the headline, and the headline
    stayed white on white.

    Keyed by the bytes and the area, so two products sharing a photograph
    share the copy, a re-crawl never makes it twice, and a hero that needs
    the other end darkened gets its own.
    """
    wanted = area if area in ("top", "bottom") else "bottom"
    if asset.darkened_url and (asset.meta or {}).get("darkened_area") == wanted:
        return asset.darkened_url

    async with httpx.AsyncClient(
        timeout=REQUEST_TIMEOUT, follow_redirects=True, headers={"User-Agent": USER_AGENT}
    ) as client:
        data = await fetch(client, asset.url)
    if data is None:
        return None

    shaded = darken(data, wanted)
    if shaded is None:
        return None

    name = f"{asset.sha256[:24]}-{wanted}.jpg"
    unservable = servable(settings, origin)
    if unservable:
        log.info("assets.darkening_skipped", url=asset.url, reason=unservable)
        return None

    asset.darkened_url = store_derived(
        settings, asset.tenant_id, name, shaded, origin, content_type="image/jpeg"
    )
    asset.meta = {**(asset.meta or {}), "darkened_area": wanted}
    session.flush()
    log.info("assets.darkened", sha=asset.sha256[:12], area=wanted, bytes=len(shaded))
    return asset.darkened_url


# ------------------------------------------------------ subject and mood


# What a thumbnail is scaled to before it is sent. Vision bills by pixels, a
# photograph's subject is obvious at this size, and 512 on the long edge is
# a fraction of the cost of sending the 4696-pixel original.
TAG_THUMBNAIL = 512

# One call per image, so a batch is a budget rather than a request shape.
# Twenty is about a penny at the small model's rates and leaves a workspace
# of two hundred pictures costing roughly ten.
DEFAULT_BATCH = 20
# How many pictures are described at the same time.
TAG_AT_ONCE = 8

TAG_SYSTEM = (
    "You are cataloguing a photograph for a brand's image library, so that a "
    "designer can find it later by what it shows.\n"
    "\n"
    "Be concrete and short. 'Folded sage bedding on a bed, morning light' is "
    "useful; 'a beautiful lifestyle image' is not. If it is a plain packshot "
    "against a blank background, say so — that is the most useful thing a "
    "designer can know about it.\n"
    "\n"
    "Also say what kind of picture it is, because that decides where an email "
    "can use it:\n"
    "- scene: people, a room, the product being used or worn, a styled setting\n"
    "- product: the product on its own against a plain or studio background\n"
    "- detail: a close-up of a texture, an ingredient, a part of the product\n"
    "- graphic: artwork with its own lettering — a banner, a badge, a chart\n"
    "\n"
    "Three more things decide how it can be cropped and where it can sit:\n"
    "- focus: the one point a crop must keep, as [x, y] fractions of the width "
    "and height from the top left. The product if there is one, else the face.\n"
    "- heads: the smallest box [left, top, right, bottom], as fractions, that "
    "holds every person's whole head, hair to chin. null when no face shows.\n"
    "- in_use: true when a product is plainly being used, worn or lived with "
    "in the picture — on a made bed, on a person, in a hand — rather than "
    "displayed or absent.\n"
    "- quality: studio (lit, composed, a professional shoot), professional "
    "(a good photograph taken on location) or casual (a phone snapshot, a "
    "customer's own picture, uneven light, clutter, soft focus).\n"
    "\n"
    "Return JSON only: "
    '{"subject": "what is in the picture, under 15 words", '
    '"mood": "two or three words for how it feels", '
    '"shot": "scene | product | detail | graphic", '
    '"focus": [0.5, 0.4], "heads": null, "in_use": false, '
    '"quality": "studio | professional | casual"}'
)

# How well a picture was taken, as seen when it was described.
QUALITIES = ("studio", "professional", "casual")

# What is read off a picture for cropping and ranking, beyond what kind it
# is. A row described before these existed lacks `quality`, and is looked at
# again the next time pictures are described.
SEEN = ("shot", "focus", "heads", "in_use", "quality")

# The kinds of picture, by where an email can put them. The convention is the
# one a designer follows without thinking: a hero is a scene, a product block
# is a product shot, and artwork that already has words on it gets no more.
SHOTS = ("scene", "product", "detail", "graphic")

# Why a merchant's own "do not use" is recorded in the column the filters
# use: the designer is never shown a rejected picture, whoever rejected it.
EXCLUDED = "excluded by you"

# How many pictures one crawl may bring in, and how many of them are described
# straight away. A shop has thousands; an email uses three. The rest of a
# large catalogue is not worth the requests, and a product a brief names later
# brings its own pictures with it.
MAX_CANDIDATES = 120
MAX_PER_PRODUCT = 3
# The ceiling on candidates, so one build describes everything it keeps.
DESCRIBED_ON_BUILD = MAX_CANDIDATES


def shot_of(asset: object) -> str:
    """What kind of picture this is: what was seen, or failing that, a guess.

    The guess is from where the picture was found. A photograph on the home
    page or a collection banner was chosen by the brand to set a scene; the
    first picture on a product is the product.
    """
    seen = (getattr(asset, "meta", None) or {}).get("shot")
    if seen in SHOTS:
        return str(seen)
    return "scene" if getattr(asset, "source", "") in ("page", "merchant") else "product"


def is_casual(asset: object) -> bool:
    """A snapshot, by the look of it: not a picture to set beside a studio shot."""
    return (getattr(asset, "meta", None) or {}).get("quality") == "casual"


def shows_use(asset: object) -> bool:
    """A product is plainly in use in this picture."""
    return (getattr(asset, "meta", None) or {}).get("in_use") is True


def _seen_in(parsed: dict[str, Any]) -> dict[str, Any]:
    """What a description said beyond its words, checked before it is kept."""
    from sendox_api.design import framing

    seen: dict[str, Any] = {}
    shot = str(parsed.get("shot") or "").strip().lower()
    if shot in SHOTS:
        seen["shot"] = shot
    marks = framing.marks_from(parsed)
    if marks is not None and marks.focus:
        seen["focus"] = list(marks.focus)
    if marks is not None and marks.heads:
        seen["heads"] = list(marks.heads)
    seen["in_use"] = parsed.get("in_use") is True
    quality = str(parsed.get("quality") or "").strip().lower()
    seen["quality"] = quality if quality in QUALITIES else ""
    return seen


def is_pinned(asset: object) -> bool:
    return bool((getattr(asset, "meta", None) or {}).get("pinned"))


def thumbnail(data: bytes) -> tuple[bytes, str] | None:
    """A small copy, for a call that bills by the pixel."""
    from PIL import Image as Pillow
    from PIL import UnidentifiedImageError

    try:
        image = Pillow.open(io.BytesIO(data)).convert("RGB")
    except (UnidentifiedImageError, OSError, ValueError):
        return None
    image.thumbnail((TAG_THUMBNAIL, TAG_THUMBNAIL))
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=80)
    return buffer.getvalue(), "image/jpeg"


def untagged(session: Session, limit: int = DEFAULT_BATCH) -> list[BrandAsset]:
    """Pictures worth paying to describe, widest first.

    Widest first because a design reaches for the big photographs, and if a
    budget runs out mid-catalogue the pictures that go undescribed should be
    the ones least likely to be asked for.
    """
    return list(
        session.scalars(
            select(BrandAsset)
            .where(
                BrandAsset.rejected.is_(None),
                # Never looked at, or looked at before a description said how
                # a picture may be cropped and how well it was taken.
                or_(BrandAsset.tagged_at.is_(None), ~BrandAsset.meta.has_key("quality")),
            )
            # Pictures from pages before pictures from products. What a
            # product's photograph shows is half-known already; a banner from
            # the home page could be a room or a slogan, and until it is
            # looked at the designer cannot be told which.
            .order_by((BrandAsset.source == "product").asc(), BrandAsset.width.desc())
            .limit(limit)
        )
    )


async def tag(
    settings: Settings, session: Session, tenant_id: uuid.UUID, limit: int = DEFAULT_BATCH
) -> dict[str, int]:
    """Describe a batch of pictures, cheaply and once.

    Lazy, because most pictures are never used and describing all of them
    up front is paying for a catalogue nobody reads. Cached on the row and
    keyed by the image's own bytes, so a re-crawl, a new URL for the same
    photograph, or a second workspace importing the same product never pays
    twice.
    """
    import json

    from sendox_api.clients import claude

    if not claude.is_configured(settings):
        return {"tagged": 0, "skipped": 0, "failed": 0}

    rows = untagged(session, limit)
    if not rows:
        return {"tagged": 0, "skipped": 0, "failed": 0}

    # The same bytes may already have been described for another row.
    seen = {
        row.sha256: row
        for row in session.scalars(
            select(BrandAsset).where(
                BrandAsset.tagged_at.is_not(None), BrandAsset.meta.has_key("quality")
            )
        )
    }

    counts = {"tagged": 0, "skipped": 0, "failed": 0}
    used = {"input": 0, "output": 0}
    # Several at once: a build waits on this, and twenty pictures one after
    # another is half a minute of waiting for answers that do not depend on
    # each other.
    gate = asyncio.Semaphore(TAG_AT_ONCE)

    async def look(client: httpx.AsyncClient, row: BrandAsset) -> None:
        async with gate:
            data = await fetch(client, row.url)
            small = thumbnail(data) if data else None
            if small is None:
                counts["failed"] += 1
                return
            try:
                completion = await claude.complete(
                    settings,
                    prompt="Describe this photograph.",
                    system=TAG_SYSTEM,
                    max_tokens=320,
                    model=settings.anthropic_small_model,
                    image=claude.Image(data=small[0], media_type=small[1]),
                )
            except (claude.ClaudeCallFailed, claude.ClaudeNotConfigured) as exc:
                log.info("assets.tag_failed", url=row.url[:60], error=str(exc)[:120])
                counts["failed"] += 1
                return
        used["input"] += completion.input_tokens
        used["output"] += completion.output_tokens
        try:
            text = completion.text.strip()
            start, end = text.find("{"), text.rfind("}")
            parsed = json.loads(text[start : end + 1])
        except (ValueError, TypeError):
            counts["failed"] += 1
            return
        row.subject = str(parsed.get("subject") or "")[:300] or None
        row.mood = str(parsed.get("mood") or "")[:120] or None
        # Reassigned, not mutated: a change inside a JSON value is
        # invisible to the session and would never be saved.
        kept = {k: v for k, v in (row.meta or {}).items() if k not in SEEN or k == "shot"}
        row.meta = {**kept, **_seen_in(parsed if isinstance(parsed, dict) else {})}
        row.tagged_at = datetime.now(UTC)
        counts["tagged"] += 1

    fresh: list[BrandAsset] = []
    first_of: dict[str, BrandAsset] = {}
    for row in rows:
        cached = seen.get(row.sha256)
        if cached is not None:
            row.subject, row.mood, row.tagged_at = cached.subject, cached.mood, cached.tagged_at
            # The kind of picture too: it was left behind, so the second
            # copy of a photograph fell back to a guess.
            seen_before = {k: v for k, v in (cached.meta or {}).items() if k in SEEN}
            row.meta = {**(row.meta or {}), **seen_before}
            counts["skipped"] += 1
        elif row.sha256 not in first_of:
            first_of[row.sha256] = row
            fresh.append(row)

    async with httpx.AsyncClient(
        timeout=REQUEST_TIMEOUT, follow_redirects=True, headers={"User-Agent": USER_AGENT}
    ) as client:
        await asyncio.gather(*(look(client, row) for row in fresh))
    input_tokens, output_tokens = used["input"], used["output"]

    session.flush()
    log.info(
        "assets.tagged",
        tenant=str(tenant_id),
        model=settings.anthropic_small_model,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        **counts,
    )
    return counts
