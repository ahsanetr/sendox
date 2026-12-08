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

from sendox_api.clients import site_regions
from sendox_api.services import locale as locale_reader
from sendox_api.services import site_colors, site_fonts
from sendox_api.services.site_colors import Roles
from sendox_api.services.site_fonts import Font

log = structlog.get_logger(__name__)

USER_AGENT = "SendoxBot/0.1 (+https://sendox.online/bot)"
REQUEST_TIMEOUT = httpx.Timeout(10.0, connect=5.0)

# Enough to hold a theme's main stylesheet without letting one pathological
# asset stall an ingest.
MAX_CSS_BYTES = 900_000
# The home page itself. It was read through the stylesheet limit, and half
# the shops tested are bigger than that: a storefront with a mega-menu and a
# few carousels is over a megabyte of HTML. What got cut was the end of the
# page — the footer, its logo and social links, and the structured data a
# theme prints last — and nothing said so.
MAX_HTML_BYTES = 4_000_000
MAX_IMAGE_BYTES = 3_000_000
# A theme splits its CSS over many files, and the one that states the fonts
# is rarely among the first: on Magic Spoon it is the seventh link on the
# page, behind a carousel library and the checkout's own styles. Three was
# enough for colours and found no fonts at all.
MAX_STYLESHEETS = 8

# Stylesheets that are on every Shopify page and say nothing about the brand.
NOT_THE_THEME = ("portable-wallets", "accelerated-checkout", "/checkouts/", "shopify_pay")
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
    # The typefaces the theme states, as `{"heading": Font, "body": Font}`,
    # already resolved to something an email can be set in.
    fonts: dict[str, Font] = field(default_factory=dict)
    color_roles: Roles = field(default_factory=Roles)
    # The header's logo is vector code written into the page rather than an
    # image file, so there is no address for an email to load it from.
    logo_is_inline_svg: bool = False
    # Whether every logo candidate could actually be downloaded and looked
    # at. A shop that throttles the image request has not told us it has no
    # logo, and treating the two alike wiped a correct logo from an earlier
    # crawl whenever a later one was rate-limited.
    logo_checked: bool = False
    # Whether the home page was read at all. Without it, "no logo found"
    # cannot be told from "could not look", and only the first is a reason to
    # drop a logo a previous crawl got wrong.
    read: bool = False
    # What language the shop writes in and what currency it sells in, read
    # from the same page rather than from a second request. Nothing knew
    # either before, so the claim checker matched only £$€ and a Norwegian
    # shop's "499 kr" was not a money claim at all.
    locale: locale_reader.Locale = field(default_factory=locale_reader.Locale)
    # Why nothing was read, when the page we were served was not the shop:
    # an interstitial, a password gate, a captcha. Kept so the operator UI
    # can say which, rather than showing a brand with no colours.
    notes: list[str] = field(default_factory=list)

    @property
    def empty(self) -> bool:
        return not self.colors and not self.logo_on_light and not self.logo_on_dark


def as_raster(url: str) -> str | None:
    """The same logo as a PNG, where the host can make one. None where it cannot.

    A logo saved as an SVG is the norm on newer themes, and an inbox will not
    show it: Gmail and Outlook both refuse SVG in an image tag, so storing the
    address as found puts a broken image at the top of every email. Shopify's
    image service converts on request — `format=png` on the same address —
    which turns the vector file into something an email can load, at a width
    of our choosing. Anyone else's server gives us no such handle.
    """
    parsed = urlparse(url)
    if not parsed.path.lower().endswith(".svg"):
        return url
    on_shopify = "/cdn/shop/" in parsed.path or parsed.netloc.endswith("cdn.shopify.com")
    if not on_shopify:
        return None
    kept = [
        part
        for part in parsed.query.split("&")
        if part and not part.startswith(("width=", "format=", "height=", "crop="))
    ]
    # Twice the widest a logo is ever shown, so it stays sharp on a phone.
    query = "&".join([*kept, "width=600", "format=png"])
    return parsed._replace(query=query).geturl()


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


# Where on the page a logo is believed. A storefront's header and footer are
# found by the wrappers Shopify itself puts around them, which are there on
# any theme; the semantic tags are the fallback for everything else.
_HEADER_REGION = (
    ".shopify-section-group-header-group",
    "[id^='shopify-section-header']",
    "header",
    ".header",
)
_FOOTER_REGION = (".shopify-section-group-footer-group", "footer")

# More images than this classed as a logo, outside the header, and they are
# other companies' logos rather than this one's.
MAX_OWN_LOGOS = 2


def has_inline_svg_logo(html: str, base_url: str) -> bool:
    """Whether the header's logo is an `<svg>` written into the page.

    Many themes do this: it is sharp at any size and needs no request. It
    also means there is no image file, and an email — which cannot run a
    page's CSS and whose clients mostly refuse SVG — has nothing to show.
    Knowing that is the difference between telling a merchant "we found no
    logo" and telling them why, and what to paste in instead.
    """
    tree = HTMLParser(html)
    host = urlparse(base_url).netloc.lower()
    for anchor in tree.css("a[href]"):
        href = (anchor.attributes.get("href") or "").strip()
        parsed = urlparse(href)
        is_home = href in ("/", "") or (
            parsed.netloc.lower() == host and parsed.path.strip("/") == ""
        )
        if not is_home or anchor.css_first("svg") is None:
            continue
        # An icon link home (a house, an arrow) is not a logo; a logo says so
        # or is the only thing in its link.
        words = " ".join(
            filter(
                None,
                (
                    anchor.attributes.get("aria-label"),
                    anchor.attributes.get("class"),
                    anchor.attributes.get("title"),
                    anchor.html or "",
                ),
            )
        ).lower()
        if "logo" in words and anchor.css_first("img") is None:
            return True
    return False


def _brand_words(brand: str, base_url: str) -> list[str]:
    """The words an image must carry to be this brand's rather than someone else's."""
    host = urlparse(base_url).netloc.lower().removeprefix("www.").split(".")[0]
    words = [word for word in re.split(r"[^a-z0-9]+", brand.lower()) if len(word) >= 3]
    if len(host) >= 3:
        words.append(host)
    return list(dict.fromkeys(words))


def logo_candidates(
    html: str,
    base_url: str,
    *,
    declared: str | None = None,
    brand: str = "",
) -> list[str]:
    """Image URLs that might be the brand's mark, best guess first.

    **Where an image sits matters more than what it is called.** The first
    version of this accepted any image on the page with "logo" in its
    filename, and on a shop with an "as seen in" strip that is every press
    logo on it: Hears came back as `designboom-vector-logo.png`, a magazine's
    mark, at the top of every email. A logo is the brand's own only in three
    places — where the shop declares it, in its header, or in its footer —
    and anywhere else it has to carry the brand's name to be believed.

    `declared` is the logo the shop names in its structured data, which is
    the setting the merchant filled in and so outranks everything inferred.
    """
    tree = HTMLParser(html)
    tiers: list[list[str]] = [[] for _ in range(7)]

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

    def says_logo(node: object, *, names: tuple[str, ...]) -> bool:
        attrs: dict[str, str | None] = node.attributes  # type: ignore[attr-defined]
        return "logo" in " ".join(filter(None, (attrs.get(name) for name in names))).lower()

    def merchandise(node: object) -> bool:
        """Whether the image is a product's picture rather than the shop's own.

        A header holds a mega-menu, and a mega-menu holds product cards. On
        ColourPop one of them was a brush whose alt text ends "...white handle
        with ColourPop logo", which made a product photograph the logo of a
        cosmetics brand. An image inside anything called a product, a card or
        a menu's contents is not the mark, whatever its description says.
        """
        current = getattr(node, "parent", None)
        for _ in range(8):
            if current is None:
                return False
            attrs = getattr(current, "attributes", {}) or {}
            words = f"{current.tag} {attrs.get('class') or ''} {attrs.get('id') or ''}".lower()
            if any(part in words for part in ("product", "mega", "megamenu", "card", "swiper")):
                return True
            current = getattr(current, "parent", None)
        return False

    def region(selectors: tuple[str, ...]) -> list[object]:
        # The first selector that matches, not all of them: on Shopify the
        # header group contains the `header` tag.
        for selector in selectors:
            nodes = tree.css(selector)
            if nodes:
                return list(nodes)
        return []

    # 0. What the shop itself declares as its logo.
    add(0, declared)

    header, footer = region(_HEADER_REGION), region(_FOOTER_REGION)

    # 1. In the header, and marked as the logo — by its own class, by what
    #    wraps it, or by linking home. Themes put the class on the wrapper as
    #    often as on the image, so both are read.
    for part in header:
        for selector in (
            "img[class*='logo']",
            "[data-logo-link] img",
            "[class*='logo'] img",
            "a[href='/'] img[src*='logo'], a[href='/'] img[data-src*='logo']",
        ):
            for node in part.css(selector):  # type: ignore[attr-defined]
                add(1, src_of(node))

    # 2. Marked as the logo in markup, wherever it is. A class or an id is the
    #    theme's statement about the element; a filename is only its name.
    for selector in (
        "[data-logo-link] img",
        'a[class*="logo"] img',
        '[class*="logo__img"] img',
        '[class*="header__logo"] img',
    ):
        for node in tree.css(selector):
            add(2, src_of(node))

    # The same statement made on the image itself — but only when few images
    # make it. A brand has one logo, perhaps two; a page where five images
    # are classed `logo` has a strip of other companies' logos on it ("as
    # seen in", "our partners"), and the theme calls every one of them a
    # logo. Taking the first of those is how a magazine's mark got here.
    marked = [
        src_of(node) for node in tree.css("img[class*='logo'], img[id*='logo']") if src_of(node)
    ]
    already = {url for bucket in tiers for url in bucket}
    others = {
        urljoin(base_url, (url or "").strip().split(",")[0].split(" ")[0]) for url in marked
    } - already
    if len(others) <= MAX_OWN_LOGOS:
        for url in marked:
            add(2, url)

    # 3. Anything else in the header whose file is called a logo, or which
    #    links home. The file's name and id, not its alt text: an alt is a
    #    sentence describing a picture, and a picture of a product can
    #    mention the logo printed on it.
    for part in header:
        for node in part.css("img"):  # type: ignore[attr-defined]
            if merchandise(node):
                continue
            if says_logo(node, names=("src", "data-src", "id")):
                add(3, src_of(node))
        for node in part.css('a[href="/"] img'):  # type: ignore[attr-defined]
            if not merchandise(node):
                add(3, src_of(node))

    # 4. The footer's copy of it.
    for part in footer:
        for node in part.css("img"):  # type: ignore[attr-defined]
            if says_logo(node, names=("class", "alt", "src", "data-src", "id")):
                add(4, src_of(node))

    # 5. Elsewhere on the page, only if it also carries the brand's name. An
    #    image called `logo` in the middle of a page is somebody's logo; the
    #    name is what says whose.
    words = _brand_words(brand, base_url)
    for node in tree.css("img"):
        attrs = node.attributes
        # The file's own name and its alt text, and not its whole address:
        # every image on hears.com has "hears" in its URL, which made a
        # magazine's logo look like it carried the brand's name.
        source = attrs.get("src") or attrs.get("data-src") or ""
        filename = urlparse(source.split(",")[0].split(" ")[0]).path.rsplit("/", 1)[-1]
        haystack = f"{attrs.get('alt') or ''} {filename}".lower()
        if merchandise(node):
            continue
        if "logo" in haystack and any(word in haystack for word in words):
            add(5, src_of(node))

    # 6. The touch icon — square and cropped, but genuinely the brand's mark.
    for node in tree.css('link[rel*="apple-touch-icon"], link[rel*="icon"]'):
        add(6, node.attributes.get("href"))

    # A share card is deliberately not a candidate any more. It is a
    # photograph far more often than a mark, and the photograph check that
    # was meant to catch that let a flat-coloured banner through.

    return [url for tier in tiers for url in tier][:MAX_LOGO_CANDIDATES]


def _pixels(image: object) -> list[tuple[int, ...]]:
    """Every pixel, under whichever name this Pillow calls it.

    `getdata` is deprecated for removal in Pillow 14 and `get_flattened_data`
    does not exist before 13, and the pin allows both.
    """
    reader = getattr(image, "get_flattened_data", None) or image.getdata  # type: ignore[attr-defined]
    return list(reader())


# The width a logo is drawn at in an email, from `BrandKit.logo_width`. An
# image narrower than the slot it fills is upscaled, and upscaled artwork
# looks like a mistake rather than a brand.
MIN_LOGO_WIDTH = 120


def big_enough(data: bytes, least: int = MIN_LOGO_WIDTH) -> bool:
    """Whether this image can fill the slot a logo is drawn in.

    A favicon is never a logo, and this is not a theoretical worry: Brooklinen's
    footer carried `favicon.png?width=16&height=16` as its mark on a dark band,
    rendered at 120px. The design critic found it twice — "a 16px image shown
    at 120px, so it renders as a blurred smudge" — and it cost the brand a
    point on `images` in both reviews.

    Checked on the pixels rather than on the URL. A query string saying
    `width=600` is a request to a CDN, not a measurement, and the one on that
    favicon said 16.
    """
    from PIL import Image, UnidentifiedImageError

    try:
        image = Image.open(io.BytesIO(data))
    except (UnidentifiedImageError, OSError, ValueError):
        return False
    return image.width >= least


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


async def _stylesheets(
    client: httpx.AsyncClient, html: str, base_url: str, pace: float = 0.0
) -> str:
    """Inline styles, plus the first few same-origin stylesheets.

    `pace` is seconds to wait between requests. Zero — a merchant's own crawl,
    which they asked for — fetches them together. The evaluation snapshotter
    passes one second, because it visits seven shops that did not ask for
    anything and eight parallel requests to each is not a polite way to do it.
    """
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
        if any(part in absolute for part in NOT_THE_THEME) or absolute in hrefs:
            continue
        if host == origin or "shopify" in host:
            hrefs.append(absolute)
        if len(hrefs) >= MAX_STYLESHEETS:
            break

    if pace > 0:
        fetched: list[bytes | None] = []
        for href in hrefs:
            await asyncio.sleep(pace)
            fetched.append(await _get(client, href, MAX_CSS_BYTES))
    else:
        fetched = list(await asyncio.gather(*(_get(client, href, MAX_CSS_BYTES) for href in hrefs)))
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


# Pages a shop serves instead of its shop. A bot that reads one of these
# reads nothing about the brand — but it does read *something*, and that is
# the danger: a gate page has a black button and no name, so the brand would
# be recorded as nameless with a black palette and nobody would know the page
# was never the shop.
#
# Found by the evaluation: gymshark.com answers SendoxBot with a 70 KB page
# that has no title at all, and detection dutifully returned name="" and
# #000000 for a brand whose buttons are #0d1012.
#
# Every marker here is one a real storefront cannot contain. The first draft
# of this list keyed on `shopify.exit_interstitial`, which is in *every*
# Shopify page's script bundle — it would have refused all seven shops in the
# evaluation, which is how it was caught.
_NOT_A_STOREFRONT = (
    ("Enter store using password", "the shop is password-protected"),
    ("/.well-known/captcha/", "the shop served a captcha"),
    ("cf-browser-verification", "the shop served a browser check"),
)


def not_a_storefront(html: str) -> str | None:
    """Why this page is not a shop's home page, if it is not.

    Deliberately narrow. The tests are markers the platform puts in a gate
    page, and the absence of a title — never an inference from the page being
    thin, because a real storefront is allowed to be one headline and
    refusing those would lose a brand its colours for no reason.
    """
    for marker, reason in _NOT_A_STOREFRONT:
        if marker in html:
            return reason
    # A storefront has a title. Nothing a customer is shown does not.
    if "<title" not in html.lower() and "og:site_name" not in html:
        return "the page has no title, so it is not a page a customer is shown"
    return None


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
        body = await _get(client, origin, MAX_HTML_BYTES)
        if body is None:
            log.info("brand_identity.unreachable", origin=origin)
            return identity
        html = body.decode("utf-8", "replace")
        refusal = not_a_storefront(html)
        if refusal:
            # `read` stays false: nothing here is this brand's, and recording
            # an interstitial's palette is worse than recording nothing.
            log.info("brand_identity.not_a_storefront", origin=origin, reason=refusal)
            identity.notes.append(refusal)
            return identity
        identity.read = True
        facts = site_regions.read_home(html, origin)

        # Read before the chrome is stripped: the signals live in the head and
        # in the platform's own scripts, which the text crawl removes.
        identity.locale = locale_reader.detect(html)
        # What the shop calls itself, which is not what the workspace is
        # called. Until this was read, every email signed itself with the
        # workspace name — so a sandbox workspace called "Bosant (real)" sent
        # emails footed "BOSANT (REAL)", and the design critic flagged it as
        # an unfinished placeholder two rounds running. It is the same signal
        # the evaluation already checks: og:site_name, then the shop's own
        # structured data, then its title.
        if facts.name:
            identity.locale._offer("display_name", facts.name, locale_reader.STRUCTURED)

        # --- colours
        css = await _stylesheets(client, html, origin)

        # --- fonts, from the same stylesheets
        identity.fonts = site_fonts.read(css)
        if identity.fonts:
            identity.sources["fonts"] = "theme stylesheet"
        else:
            # No stylesheet says which font is for what, but the page may
            # still load one — and a font a shop goes to the trouble of
            # loading is the one it is set in.
            identity.fonts = site_fonts.from_font_links(html)
            if identity.fonts:
                identity.sources["fonts"] = "the web font your site loads"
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

        # The swatches a merchant picks from: colours the stylesheet uses,
        # roles first. The merchant's own theme settings still lead where the
        # shop serves them; the declared-anywhere list is only the fallback
        # for a stylesheet that uses no variables at all.
        used = site_colors.palette(css)
        if identity.sources.get("colors") == "theme settings_data.json":
            colours = colours + [c for c in used if c not in colours]
        elif used:
            colours = used
        identity.colors = colours[:12]
        # What each colour is for, where the stylesheet says. The list above
        # is every colour declared, apps' included; this is the part of it
        # the theme is explicit about.
        identity.color_roles = site_colors.read(css)
        if not identity.color_roles.empty:
            identity.sources["color_roles"] = "what your theme uses each colour for"

        # --- logo
        declared = facts.logo_url or None
        identity.logo_is_inline_svg = has_inline_svg_logo(html, origin)
        tried: set[str] = set()
        unreachable = 0
        for found in logo_candidates(html, origin, declared=declared, brand=facts.name):
            # A vector file is swapped for the PNG its host can make of it, or
            # passed over: an address an inbox cannot show is not a logo we
            # have, it is one we know about.
            raster = as_raster(found)
            if raster is None:
                identity.logo_is_inline_svg = True
                continue
            # The same file at three widths is one logo, asked for once.
            if raster in tried:
                continue
            tried.add(raster)
            url = raster
            data = await _get(client, url, MAX_IMAGE_BYTES)
            if not data:
                # Not "this is not a logo" — "we could not look". The two
                # must not be confused: see `logo_checked`.
                unreachable += 1
                continue
            if data[:200].lstrip().startswith((b"<svg", b"<?xml")):
                # Asked for a PNG and given the vector anyway.
                identity.logo_is_inline_svg = True
                continue
            elif not big_enough(data):
                # A real logo asset is at least as wide as the slot it fills.
                # Anything smaller is a favicon, a sprite or an icon, and
                # filing one as the brand's mark puts a smudge on every email.
                log.info("brand_identity.logo_too_small", url=url)
                continue
            elif looks_like_a_mark(data):
                surface = classify_image(data)
            else:
                log.debug("brand_identity.not_a_mark", url=url)
                continue
            if surface == "light" and identity.logo_on_light is None:
                identity.logo_on_light = url
                identity.sources["logo_on_light"] = (
                    "the logo your shop declares" if found == declared else "storefront header"
                )
            elif surface == "dark" and identity.logo_on_dark is None:
                identity.logo_on_dark = url
                identity.sources["logo_on_dark"] = (
                    "the logo your shop declares" if found == declared else "storefront header"
                )
            if identity.logo_on_light and identity.logo_on_dark:
                break

        identity.logo_checked = unreachable == 0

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


# A near-black rather than black: on a white header a pure black mark is
# harsher than anything the brand drew.
INK = (17, 17, 17)


async def ensure_logo_variants(
    settings: object, session: object, profile: object, origin: str
) -> dict[str, str]:
    """Make whichever of the two logos is missing, from the one that was found.

    A brand publishes one mark and, if we are lucky, both versions of it. An
    email needs both: a dark one for the white header and a light one for the
    footer's band. With only one, the other slot showed the brand's name set
    in type — correct, and visibly not the brand's logo.

    Only for a mark in a single colour, where recolouring gives the version
    the brand would have drawn. A logo with an emblem in it comes back from a
    recolour looking like a printing error, and is left alone.

    Returns the slots it filled, as `{"logo_on_dark": url}`.
    """
    from sendox_api.services import assets

    light = getattr(profile, "logo_url", None)
    dark = getattr(profile, "logo_on_dark_url", None)
    if bool(light) == bool(dark):
        return {}

    have, slot, colour, suffix = (
        (light, "logo_on_dark", (255, 255, 255), "dark")
        if light
        else (dark, "logo_on_light", INK, "light")
    )
    async with httpx.AsyncClient(
        timeout=REQUEST_TIMEOUT, follow_redirects=True, headers={"User-Agent": USER_AGENT}
    ) as client:
        data = await _get(client, str(have), MAX_IMAGE_BYTES)
    if data is None or not is_monochrome(data):
        log.info("brand_identity.logo_variant_skipped", slot=slot, fetched=data is not None)
        return {}
    made = recolour(data, colour)
    if made is None:
        return {}

    digest = hashlib.sha256(data).hexdigest()[:24]
    url = assets.store_derived(
        settings,  # type: ignore[arg-type]
        profile.tenant_id,  # type: ignore[attr-defined]
        f"logo-{digest}-{suffix}.png",
        made,
        origin,
        content_type="image/png",
    )
    if slot == "logo_on_dark":
        profile.logo_on_dark_url = url  # type: ignore[attr-defined]
    else:
        profile.logo_url = url  # type: ignore[attr-defined]
    sources = dict(getattr(profile, "identity_sources", None) or {})
    sources[slot] = "recoloured from your logo"
    profile.identity_sources = sources  # type: ignore[attr-defined]
    session.flush()  # type: ignore[attr-defined]
    log.info("brand_identity.logo_variant_made", slot=slot, url=url)
    return {slot: url}
