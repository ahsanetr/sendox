"""Read a brand's palette and logo off its own storefront.

Without this, derivation has nothing to work from. The crawler captures what
a shop *says* — its pages, its products, its voice — and none of what it
*looks like*, so every kit derived from a real workspace came out the same
neutral charcoal, and two different brands produced two identical-looking
emails. That is the single thing standing between the block library and a
brand that has never typed a hex code.

Three sources, in the order they deserve to be trusted:

  CSS custom properties. Every modern Shopify theme declares its scheme as
  `--color-foreground`, `--color-background`, `--color-button` and so on, so
  the values are both present and already named by role. Shopify writes them
  as bare `18, 18, 18` triplets, meant to be read through `rgb(var(--x))`,
  which is why the parser accepts that shape as well as `#rrggbb` and
  `rgb()`.

  The theme's `settings_data.json`, when the theme happens to serve it. It is
  the merchant's own colour picker, so it beats anything inferred — but most
  themes 404 it, hence third place by availability rather than by quality.

  `<meta name="theme-color">`, which is one colour and usually the header's,
  but is at least deliberate.

The logo is harder than finding a URL, because the same mark is published in
two versions and only one of them works on a white header. A white-on-
transparent PNG dropped onto `colors.bg` renders as nothing at all — which
is exactly what happened to the Louvera fixture. So each candidate is
downloaded and its ink inspected, and the result is filed as the one that
belongs on a light surface or the one that belongs on a dark one.

Everything here is best-effort against somebody else's HTML. A miss returns
None and the merchant gets to fill the field in; a wrong guess that silently
becomes the brand's identity is the worse outcome, so the thresholds are set
to abstain rather than to reach.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import re
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlparse

import httpx
import structlog

# selectolax 1.0 deprecated the modest backend; lexbor follows HTML5 properly.
from selectolax.lexbor import LexborHTMLParser as HTMLParser

log = structlog.get_logger(__name__)

USER_AGENT = "SendoxBot/0.1 (+https://sendox.online/bot)"
REQUEST_TIMEOUT = httpx.Timeout(10.0, connect=5.0)

# Enough to hold a theme's main stylesheet without letting one pathological
# asset stall an ingest.
MAX_CSS_BYTES = 900_000
MAX_IMAGE_BYTES = 3_000_000
MAX_STYLESHEETS = 3
MAX_LOGO_CANDIDATES = 8

# Distinct colours, after quantising to 16 levels a channel, that still read
# as artwork. A wordmark lands in single figures; a product photograph runs
# into the hundreds.
MAX_MARK_COLOURS = 60

# Custom properties worth reading. A theme declares dozens; these are the ones
# that carry brand decisions rather than spacing or z-index.
COLOUR_PROPERTY = re.compile(
    r"--(?:[\w-]*?)"
    r"(color|colour|brand|accent|primary|secondary|button|background|foreground|text|link)"
    r"([\w-]*)\s*:\s*([^;}]+)",
    re.IGNORECASE,
)

HEX = re.compile(r"#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})\b")
RGB_FUNC = re.compile(r"rgba?\(\s*(\d{1,3})\s*[,\s]\s*(\d{1,3})\s*[,\s]\s*(\d{1,3})")
# Shopify's shape: `--color-foreground: 18, 18, 18;`
BARE_TRIPLET = re.compile(r"^\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})\s*$")

# Colours every site has and no site chose.
IGNORED = {"#ffffff", "#000000", "#fff", "#000", "transparent", "inherit", "currentcolor"}


@dataclass
class Identity:
    """What a storefront reveals about how it looks."""

    colors: list[str] = field(default_factory=list)
    logo_on_light: str | None = None
    logo_on_dark: str | None = None
    # Where each answer came from, so the operator UI can say "we read this
    # off your theme" rather than presenting a guess as a fact.
    sources: dict[str, str] = field(default_factory=dict)

    @property
    def empty(self) -> bool:
        return not self.colors and not self.logo_on_light and not self.logo_on_dark


# ----------------------------------------------------------------- colours


def _normalise(raw: str) -> str | None:
    """One colour expression to `#rrggbb`, or None if it is not a colour."""
    value = raw.strip().strip(";").strip()
    if not value or value.lower() in IGNORED:
        return None

    triplet = BARE_TRIPLET.match(value)
    if triplet:
        parts = [int(p) for p in triplet.groups()]
    else:
        func = RGB_FUNC.search(value)
        if func:
            parts = [int(p) for p in func.groups()]
        else:
            found = HEX.search(value)
            if not found:
                return None
            digits = found.group(0)[1:]
            if len(digits) == 3:
                digits = "".join(c * 2 for c in digits)
            parts = [int(digits[i : i + 2], 16) for i in (0, 2, 4)]

    if any(p > 255 for p in parts):
        return None
    hex_value = "#{:02x}{:02x}{:02x}".format(*parts)
    return None if hex_value in IGNORED else hex_value


def colours_from_css(css: str) -> list[str]:
    """Brand colours declared as custom properties, most-used first.

    Ordered by how often a theme repeats a value, because a scheme's real
    accent is referenced from many rules while a one-off is referenced once.
    """
    counts: dict[str, int] = {}
    for match in COLOUR_PROPERTY.finditer(css):
        colour = _normalise(match.group(3))
        if colour:
            counts[colour] = counts.get(colour, 0) + 1
    return sorted(counts, key=lambda c: (-counts[c], c))


def colours_from_settings(payload: object) -> list[str]:
    """Every colour in a theme's `settings_data.json`, at any depth.

    The shape differs per theme — `current` may be a named preset or a dict
    of settings — so this walks rather than reaching for known keys.
    """
    found: dict[str, int] = {}

    def walk(node: object) -> None:
        if isinstance(node, dict):
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)
        elif isinstance(node, str):
            colour = _normalise(node)
            if colour and (node.strip().startswith("#") or BARE_TRIPLET.match(node)):
                found[colour] = found.get(colour, 0) + 1

    walk(payload)
    return sorted(found, key=lambda c: (-found[c], c))


# -------------------------------------------------------------------- logo


def logo_candidates(html: str, base_url: str) -> list[str]:
    """Image URLs that might be the brand's mark, best guess first.

    Tiered rather than flat, because "an image in the header" catches a
    mega-menu full of product photography, and `og:image` is a social share
    card that is usually a lifestyle shot. Bosant's real mark is found by
    none of the obvious attributes — its class is `is-loading` and its alt is
    the brand name — and only by the anchor wrapping it (`data-logo-link`)
    and the word in its filename.
    """
    tree = HTMLParser(html)
    tiers: list[list[str]] = [[] for _ in range(5)]

    def add(tier: int, url: str | None) -> None:
        if not url:
            return
        absolute = urljoin(base_url, url.strip().split(",")[0].split(" ")[0])
        if not absolute.startswith(("http://", "https://")):
            return
        if any(absolute in bucket for bucket in tiers):
            return
        tiers[tier].append(absolute)

    def src_of(node: object) -> str | None:
        attrs: dict[str, str | None] = node.attributes  # type: ignore[attr-defined]
        return attrs.get("src") or attrs.get("data-src") or attrs.get("srcset")

    # 1. Wrapped in something that says, in markup, "this is the logo".
    for selector in (
        "[data-logo-link] img",
        'a[class*="logo"] img',
        '[class*="logo__img"] img',
        '[class*="header__logo"] img',
    ):
        for node in tree.css(selector):
            add(0, src_of(node))

    # 2. The word itself, in any attribute including the filename.
    for node in tree.css("img"):
        attrs = node.attributes
        haystack = " ".join(
            filter(
                None,
                (
                    attrs.get("class"),
                    attrs.get("alt"),
                    attrs.get("id"),
                    attrs.get("src"),
                    attrs.get("data-src"),
                ),
            )
        ).lower()
        if "logo" in haystack:
            add(1, src_of(node))

    # 3. The image a header links home with.
    for node in tree.css('header a[href="/"] img, .header a[href="/"] img'):
        add(2, src_of(node))

    # 4. The touch icon — square and cropped, but genuinely the brand's mark.
    for node in tree.css('link[rel*="apple-touch-icon"], link[rel*="icon"]'):
        add(3, node.attributes.get("href"))

    # 5. A share card. Last, and only reached if nothing above survived the
    #    photograph check, because it is a photograph more often than not.
    for node in tree.css('meta[property="og:image"], meta[name="og:image"]'):
        add(4, node.attributes.get("content"))

    return [url for tier in tiers for url in tier][:MAX_LOGO_CANDIDATES]


def _pixels(image: object) -> list[tuple[int, ...]]:
    """Every pixel, under whichever name this Pillow calls it.

    `getdata` is deprecated for removal in Pillow 14 and `get_flattened_data`
    does not exist before 13, and the pin allows both.
    """
    reader = getattr(image, "get_flattened_data", None) or image.getdata  # type: ignore[attr-defined]
    return list(reader())


def looks_like_a_mark(data: bytes) -> bool:
    """Whether an image is flat artwork rather than a photograph.

    Both of Bosant's first answers were product shots that happened to sit
    in the header, and filing a photograph as the brand's logo is worse than
    having no logo — it would be stamped on every email. A logo is drawn
    from a handful of flat colours; a photograph is thousands. Counting
    distinct colours after a coarse quantise separates the two cleanly
    without needing to know what either depicts.
    """
    from PIL import Image, UnidentifiedImageError

    try:
        image = Image.open(io.BytesIO(data)).convert("RGB")
    except (UnidentifiedImageError, OSError, ValueError):
        return False
    image.thumbnail((80, 80))
    quantised = {(r >> 4, g >> 4, b >> 4) for r, g, b in _pixels(image)}
    return len(quantised) <= MAX_MARK_COLOURS


def _luminance(r: int, g: int, b: int) -> float:
    """Perceived lightness, 0 to 1. The same weights the contrast maths uses."""
    return (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255


def classify_svg(markup: str) -> str | None:
    """Which surface an SVG mark belongs on, from the colours it paints with."""
    colours = [
        _normalise(value)
        for value in re.findall(r'(?:fill|stroke)\s*[:=]\s*["\']?([^"\';>\s]+)', markup)
    ]
    inks = [c for c in colours if c]
    # `fill="#fff"` was filtered out by IGNORED, so white has to be counted
    # separately — for a logo, white *is* the signal.
    white = len(
        re.findall(r'(?:fill|stroke)\s*[:=]\s*["\']?(?:#fff(?:fff)?|white)\b', markup, re.I)
    )
    if white and not inks:
        return "dark"
    if not inks:
        return None
    mean = sum(_luminance(int(c[1:3], 16), int(c[3:5], 16), int(c[5:7], 16)) for c in inks) / len(
        inks
    )
    return "dark" if mean > 0.65 else "light"


def classify_image(data: bytes) -> str | None:
    """Whether a logo belongs on a light surface or a dark one.

    `"light"` means the artwork is dark ink and needs a light background;
    `"dark"` means it is white-on-transparent and needs a dark one.

    Returns None rather than guessing when the mark is mid-toned, because a
    mid-grey logo reads acceptably on both and the merchant's own choice
    should win over a coin flip.
    """
    from PIL import Image, UnidentifiedImageError

    try:
        image = Image.open(io.BytesIO(data)).convert("RGBA")
    except (UnidentifiedImageError, OSError, ValueError):
        return None

    # Thumbnail first: a logo's character does not live in its full
    # resolution, and this keeps the pixel loop bounded whatever is served.
    image.thumbnail((120, 120))
    pixels = list(_pixels(image))
    ink = [(r, g, b) for r, g, b, a in pixels if a > 128]
    if not ink:
        return None

    transparent = len(pixels) - len(ink)
    mean = sum(_luminance(r, g, b) for r, g, b in ink) / len(ink)

    if transparent > len(pixels) * 0.1:
        # Real transparency, so the visible pixels are the mark itself.
        if mean > 0.65:
            return "dark"
        if mean < 0.45:
            return "light"
        return None

    # Opaque: the artwork carries its own background, and that background —
    # sampled at the corners — is the surface it already suits.
    width, height = image.size
    corners = [
        image.getpixel(xy)
        for xy in ((0, 0), (width - 1, 0), (0, height - 1), (width - 1, height - 1))
    ]
    sampled = [c for c in corners if isinstance(c, tuple) and len(c) >= 3]
    if not sampled:
        return None
    corner_mean = sum(_luminance(c[0], c[1], c[2]) for c in sampled) / len(sampled)
    return "light" if corner_mean > 0.5 else "dark"


# ----------------------------------------------------------------- the fetch


async def _get(client: httpx.AsyncClient, url: str, limit: int) -> bytes | None:
    try:
        response = await client.get(url)
    except httpx.HTTPError:
        return None
    if response.status_code != 200:
        return None
    content = response.content
    return content[:limit] if content else None


async def _stylesheets(client: httpx.AsyncClient, html: str, base_url: str) -> str:
    """Inline styles, plus the first few same-origin stylesheets."""
    tree = HTMLParser(html)
    css = "\n".join(node.text() for node in tree.css("style"))

    origin = urlparse(base_url).netloc
    hrefs: list[str] = []
    for node in tree.css('link[rel="stylesheet"], link[rel*="stylesheet"]'):
        href = node.attributes.get("href")
        if not href:
            continue
        absolute = urljoin(base_url, href)
        host = urlparse(absolute).netloc
        # A theme's own CSS, or the CDN it is served from. Someone else's
        # font service has no brand colours in it.
        if host == origin or "shopify" in host:
            hrefs.append(absolute)
        if len(hrefs) >= MAX_STYLESHEETS:
            break

    fetched = await asyncio.gather(*(_get(client, href, MAX_CSS_BYTES) for href in hrefs))
    for body in fetched:
        if body:
            css += "\n" + body.decode("utf-8", "replace")
    return css


def settings_data_urls(html: str, base_url: str) -> list[str]:
    """Where this theme's `settings_data.json` would live, if it is served.

    Derived from any asset URL in the page, because the theme id is in the
    path (`/cdn/shop/t/12/assets/…`) and is not otherwise discoverable.
    """
    out: list[str] = []
    for match in re.finditer(r'["\'](//[^"\']*?/t/\d+/assets/)[^"\']*["\']', html):
        candidate = "https:" + match.group(1) + "settings_data.json"
        if candidate not in out:
            out.append(candidate)
    out.append(urljoin(base_url, "/assets/settings_data.json"))
    return out[:2]


async def discover(origin: str) -> Identity:
    """Read the palette and logo off a storefront's home page.

    One page, a few stylesheets and a handful of small images — deliberately
    a much lighter touch than the content crawl, because this runs against
    somebody's live shop.
    """
    identity = Identity()
    async with httpx.AsyncClient(
        timeout=REQUEST_TIMEOUT,
        follow_redirects=True,
        headers={"User-Agent": USER_AGENT},
    ) as client:
        body = await _get(client, origin, MAX_CSS_BYTES)
        if body is None:
            log.info("brand_identity.unreachable", origin=origin)
            return identity
        html = body.decode("utf-8", "replace")

        # --- colours
        css = await _stylesheets(client, html, origin)
        colours = colours_from_css(css)
        if colours:
            identity.sources["colors"] = "theme CSS custom properties"

        for url in settings_data_urls(html, origin):
            raw = await _get(client, url, MAX_CSS_BYTES)
            if not raw:
                continue
            try:
                import json

                from_settings = colours_from_settings(json.loads(raw))
            except (ValueError, TypeError):
                continue
            if from_settings:
                # The merchant's own colour picker outranks anything inferred.
                colours = from_settings + [c for c in colours if c not in from_settings]
                identity.sources["colors"] = "theme settings_data.json"
                break

        tree = HTMLParser(html)
        for node in tree.css('meta[name="theme-color"]'):
            themed = _normalise(node.attributes.get("content") or "")
            if themed and themed not in colours:
                colours.append(themed)
                identity.sources.setdefault("colors", "meta theme-color")

        identity.colors = colours[:12]

        # --- logo
        for url in logo_candidates(html, origin):
            data = await _get(client, url, MAX_IMAGE_BYTES)
            if not data:
                continue
            if url.lower().endswith(".svg") or data[:200].lstrip().startswith(b"<svg"):
                surface = classify_svg(data.decode("utf-8", "replace"))
            elif looks_like_a_mark(data):
                surface = classify_image(data)
            else:
                log.debug("brand_identity.not_a_mark", url=url)
                continue
            if surface == "light" and identity.logo_on_light is None:
                identity.logo_on_light = url
                identity.sources["logo_on_light"] = "storefront header"
            elif surface == "dark" and identity.logo_on_dark is None:
                identity.logo_on_dark = url
                identity.sources["logo_on_dark"] = "storefront header"
            if identity.logo_on_light and identity.logo_on_dark:
                break

    log.info(
        "brand_identity.discovered",
        origin=origin,
        colors=len(identity.colors),
        on_light=bool(identity.logo_on_light),
        on_dark=bool(identity.logo_on_dark),
    )
    return identity


# ------------------------------------------- the same mark on a dark band


# How much of a mark's ink may deviate from its average hue before it stops
# being monochrome. A wordmark in one colour recolours cleanly; a logo with
# a coloured emblem in it does not, and inverting that produces something
# the brand would not recognise.
MONOCHROME_SPREAD = 0.12


def is_monochrome(data: bytes) -> bool:
    """Whether a mark is drawn in a single colour.

    Only a monochrome mark can be recoloured safely. Anything with two
    colours in it — an emblem beside a wordmark, a gradient — comes back
    from a naive recolour looking like a printing error, and the brand name
    set in type is a better answer than that.
    """
    from PIL import Image, UnidentifiedImageError

    try:
        image = Image.open(io.BytesIO(data)).convert("RGBA")
    except (UnidentifiedImageError, OSError, ValueError):
        return False
    image.thumbnail((80, 80))
    ink = [(r, g, b) for r, g, b, a in _pixels(image) if a > 128]
    if not ink:
        return False

    # Saturation, not hue: a mark drawn in greys and one drawn in a single
    # flat colour are both monochrome, and hue is meaningless for the first.
    spreads = []
    for r, g, b in ink:
        high, low = max(r, g, b), min(r, g, b)
        spreads.append(0.0 if high == 0 else (high - low) / high)
    average = sum(spreads) / len(spreads)
    return all(abs(s - average) <= MONOCHROME_SPREAD * 2 for s in spreads[::7])


def recolour(data: bytes, to: tuple[int, int, int] = (255, 255, 255)) -> bytes | None:
    """The same mark, drawn in one colour, keeping its transparency.

    Every visible pixel becomes the target colour at its original alpha, so
    the shape and its anti-aliased edges survive exactly. This is only ever
    called on a mark that has been found monochrome.
    """
    from PIL import Image, UnidentifiedImageError

    try:
        image = Image.open(io.BytesIO(data)).convert("RGBA")
    except (UnidentifiedImageError, OSError, ValueError):
        return None

    solid = Image.new("RGBA", image.size, (*to, 255))
    solid.putalpha(image.getchannel("A"))
    buffer = io.BytesIO()
    solid.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()


async def ensure_dark_logo(
    settings: object, session: object, profile: object, origin: str
) -> str | None:
    """A white version of the brand's mark, for the footer's dark band.

    Only when the mark is monochrome. A logo with two colours in it comes
    back from a recolour looking like a printing error, and the footer
    already has a good answer for that case — the brand name set in type.

    Returns the URL, or None when the brand keeps the wordmark.
    """
    from sendox_api.services import assets

    existing = getattr(profile, "logo_on_dark_url", None)
    if existing:
        return str(existing)
    light = getattr(profile, "logo_url", None)
    if not light:
        return None

    async with httpx.AsyncClient(
        timeout=REQUEST_TIMEOUT, follow_redirects=True, headers={"User-Agent": USER_AGENT}
    ) as client:
        data = await _get(client, str(light), MAX_IMAGE_BYTES)
    if data is None:
        return None

    if not is_monochrome(data):
        log.info("brand_identity.logo_not_monochrome", reason="keeping the wordmark")
        return None

    white = recolour(data)
    if white is None:
        return None

    digest = hashlib.sha256(data).hexdigest()[:24]
    url = assets.store_derived(
        settings,  # type: ignore[arg-type]
        profile.tenant_id,  # type: ignore[attr-defined]
        f"logo-{digest}-dark.png",
        white,
        origin,
        content_type="image/png",
    )
    profile.logo_on_dark_url = url  # type: ignore[attr-defined]
    sources = dict(getattr(profile, "identity_sources", None) or {})
    sources["logo_on_dark"] = "recoloured from the light mark"
    profile.identity_sources = sources  # type: ignore[attr-defined]
    session.flush()  # type: ignore[attr-defined]
    log.info("brand_identity.dark_logo_made", url=url)
    return url
