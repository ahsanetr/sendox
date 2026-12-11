"""Every picture an email shows, checked and made ours before it is shown.

A design names a photograph; an email shows one. Between the two, the
picture can have been taken down, can be a cut-out on a transparent
background that renders as a product floating on grey, can be a portrait
squeezed into a square tile, or can simply be on somebody else's server on
the day it has a bad day. This module is everything that happens between
the naming and the showing.

Two moments:

**Before the design.** Every picture about to be offered to the designer is
asked for (`reachable`). One that does not answer is not offered, and the
designer is told how many usable pictures of each kind there are
(`counts_block`), so it designs sections it can fill.

**When the email is built** (`prepare`). Every picture the design used is
fetched, checked — it decodes, it is big enough for where it is shown — and
copied to our storage at the size it is shown at. A product photograph is
cropped to the email's tile shape around what the picture is of, set on a
light panel if it was a cut-out, and given its band's badge. What cannot be
shown is replaced by the next thing down a chain that ends in the section
being left out: another picture of the same kind, the block's own no-picture
form, then nothing. The chain never ends in an empty box.

Only `<img>` sources of the brand's own shop are ever fetched here: pictures
the sync and the crawl already recorded. No link is followed.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import httpx
import structlog

from sendox_api.config import Settings
from sendox_api.design import framing
from sendox_api.design import look as look_module
from sendox_api.services import asset_store, assets, product_images

log = structlog.get_logger(__name__)

# How many pictures are asked for at once, and how long each may take.
AT_ONCE = 10
PROBE_TIMEOUT = httpx.Timeout(8.0, connect=4.0)

# The widest a picture is ever shown is the email itself, and twice that is
# what a sharp phone wants. Nothing is stored larger.
FULL_WIDTH = 1200
TILE_WIDTH = 640

# Smaller than this, at the width it is shown, a photograph is being
# stretched. A tile is half the email; a band is all of it.
MIN_TILE = 240
MIN_BAND = 500

# How much the crop leans toward what the picture is of rather than its
# centre. All the way is a crop that chases a bright reflection.
FOCAL_PULL = 0.65

Fetch = Callable[[str], Awaitable[bytes | None]]
Probe = Callable[[str], Awaitable[bool]]

# Section fields that hold one photograph, and blocks whose pictures are a row.
PICTURE_BLOCKS = ("hero_overlay", "lifestyle_image", "photo_panel")

# How many of a perceptual hash's 64 bits two photographs in one email may
# share before they are the same photograph to a reader. Looser than the
# library's own bar (`assets.NEAR_DUPLICATE_BITS`): two frames of one made
# bed are worth keeping as a choice, and are not worth showing twice in one
# scroll.
TWIN_BITS = 10


@dataclass
class Opened:
    """One fetched picture, decoded."""

    image: Any  # PIL.Image
    width: int
    height: int
    transparent: bool
    sha: str


# ------------------------------------------------------------- asking


def sized(url: str, width: int) -> str:
    """The same picture at about the width it will be shown, where the host can.

    Shopify's CDN resizes on a `width` parameter. Asking for 1200 pixels of a
    6000-pixel original is the difference between checking sixty pictures in
    two seconds and downloading a quarter of a gigabyte to do it.
    """
    parsed = urlparse(url)
    if "cdn.shopify.com" not in parsed.netloc and "/cdn/shop/" not in parsed.path:
        return url
    # A stored address may already ask for a size and a crop. Changing the
    # width alone would keep its height and have the host crop the picture
    # to a shape nobody chose.
    query = [
        (key, value)
        for key, value in parse_qsl(parsed.query)
        if key not in ("width", "height", "crop")
    ]
    query.append(("width", str(width)))
    return urlunparse(parsed._replace(query=urlencode(query)))


async def _probe(client: httpx.AsyncClient, url: str) -> bool:
    try:
        response = await client.head(url)
        if response.status_code in (403, 405, 501):
            # A host that will not answer HEAD is asked for the first bytes.
            response = await client.get(url, headers={"Range": "bytes=0-1023"})
    except httpx.HTTPError:
        return False
    kind = response.headers.get("content-type", "").lower()
    return response.status_code in (200, 206) and (kind.startswith("image/") or not kind)


async def reachable(urls: Iterable[str], *, probe: Probe | None = None) -> dict[str, bool]:
    """Which of these pictures answer right now.

    No cookies, no redirects to anywhere but the picture itself, a neutral
    user agent, and an answer that is an image or it does not count.
    """
    wanted = list(dict.fromkeys(url for url in urls if url and url.startswith("http")))
    if not wanted:
        return {}
    gate = asyncio.Semaphore(AT_ONCE)

    async def ask(one: Probe, url: str) -> tuple[str, bool]:
        async with gate:
            return url, await one(url)

    if probe is not None:
        return dict(await asyncio.gather(*(ask(probe, url) for url in wanted)))
    async with httpx.AsyncClient(
        timeout=PROBE_TIMEOUT,
        follow_redirects=True,
        headers={"User-Agent": assets.USER_AGENT},
    ) as client:

        async def over_http(url: str) -> bool:
            return await _probe(client, sized(url, 64))

        return dict(await asyncio.gather(*(ask(over_http, url) for url in wanted)))


def counts_block(pool: list[Any], *, products: int, pictured: int) -> str:
    """How many usable pictures there are, by kind, for the designer to plan with."""
    kinds: dict[str, int] = {}
    for row in pool:
        kind = assets.shot_of(row)
        kinds[kind] = kinds.get(kind, 0) + 1
    said = {
        "scene": "scenes (a hero, a lifestyle band, a photo panel)",
        "product": "product shots (shown by product blocks)",
        "detail": "close-ups (supporting pictures)",
        "graphic": "graphics with their own lettering",
    }
    lines = [
        "# What there is to show",
        "",
        "Checked just now: these load and are big enough to use.",
    ]
    for kind, label in said.items():
        lines.append(f"- {kinds.get(kind, 0)} {label}")
    lines.append(f"- {pictured} of the {products} products listed have a photograph")
    lines += [
        "",
        "Design only what these can fill. A block that needs a scene is not for an "
        "email with none; a row of pictures needs that many. A section whose picture "
        "cannot be shown is left out of the email, so a design that depends on one "
        "it does not have is a shorter email than you planned.",
    ]
    return "\n".join(lines)


# ------------------------------------------------------------ pictures


def opened(data: bytes | None) -> Opened | None:
    """The picture, decoded, or None if the bytes are not one."""
    from PIL import Image as Pillow
    from PIL import UnidentifiedImageError

    if not data:
        return None
    try:
        image = Pillow.open(io.BytesIO(data))
        image.load()
    except (UnidentifiedImageError, OSError, ValueError):
        return None
    transparent = False
    if image.mode in ("RGBA", "LA") or (image.mode == "P" and "transparency" in image.info):
        alpha = image.convert("RGBA").getchannel("A")
        lowest = alpha.getextrema()[0]
        # Nearly opaque everywhere is a photograph saved with an alpha
        # channel, not a cut-out.
        transparent = isinstance(lowest, int | float) and lowest < 200
    return Opened(
        image=image,
        width=image.size[0],
        height=image.size[1],
        transparent=transparent,
        sha=hashlib.sha256(data).hexdigest(),
    )


def _rgb(hex_value: str, default: tuple[int, int, int] = (245, 243, 238)) -> tuple[int, int, int]:
    text = (hex_value or "").strip().lstrip("#")
    if len(text) == 3:
        text = "".join(char * 2 for char in text)
    try:
        return (int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16))
    except (ValueError, IndexError):
        return default


def on_panel(picture: Opened, panel: str) -> Any:
    """The picture as opaque pixels: a cut-out is set on the brand's light panel.

    A transparent packshot shown as it is takes whatever is behind it — the
    grey of a dark-mode client, the white of another — and a JPEG of it has
    black where the transparency was. On a panel of the brand's own tile
    colour it is a product photograph.
    """
    from PIL import Image as Pillow

    image = picture.image
    if image.mode in ("RGBA", "LA", "P"):
        layer = image.convert("RGBA")
        backdrop = Pillow.new("RGBA", layer.size, (*_rgb(panel), 255))
        backdrop.alpha_composite(layer)
        return backdrop.convert("RGB")
    return image.convert("RGB")


def focal_point(image: Any) -> tuple[float, float]:
    """Where the picture's subject is, as fractions across and down.

    The weighted centre of where the detail is: a product on a plain
    background has all its edges on the product, a room has them on the
    furniture. Pulled part of the way back to the middle, because detail is
    also where a patterned rug or a window frame is.
    """
    from PIL import ImageFilter

    small = image.convert("L").resize((48, 48))
    edges = small.filter(ImageFilter.FIND_EDGES)
    # The filter reads the picture's own border as an edge on all four
    # sides, which is a vote for the middle from every picture.
    pixels = [
        0 if index % 48 in (0, 47) or index // 48 in (0, 47) else value
        for index, value in enumerate(edges.getdata())
    ]
    total = float(sum(pixels))
    if total <= 0:
        return 0.5, 0.5
    across = sum((index % 48) * value for index, value in enumerate(pixels)) / total / 47
    down = sum((index // 48) * value for index, value in enumerate(pixels)) / total / 47
    return (
        0.5 + (across - 0.5) * FOCAL_PULL,
        0.5 + (down - 0.5) * FOCAL_PULL,
    )


def cropped(image: Any, ratio: float, marks: framing.Marks | None = None) -> Any:
    """The picture at `ratio` (height over width), keeping its subject in frame.

    `marks` is what was seen in the picture when it was described: where the
    eye goes, and the box holding every head. With them the crop is centred
    on the subject and never runs through a face it could have kept whole;
    without them it is centred on where the picture's detail is.
    """
    width, height = image.size
    if not width or not height:
        return image
    current = height / width
    if abs(current - ratio) < 0.02:
        return image
    across, down = focal_point(image)
    if current > ratio:
        # Too tall: keep the width, take a window of the height.
        keep = round(width * ratio)
        focus, whole = marks.along(1) if marks else (None, None)
        start = framing.window(keep / height, down if focus is None else focus, whole)
        top = min(round(start * height), height - keep)
        return image.crop((0, top, width, top + keep))
    keep = round(height / ratio)
    focus, whole = marks.along(0) if marks else (None, None)
    start = framing.window(keep / width, across if focus is None else focus, whole)
    left = min(round(start * width), width - keep)
    return image.crop((left, 0, left + keep, height))


def badged(image: Any, text: str, *, fill: str, ink: str) -> Any:
    """The picture with a small label in its top left corner.

    Drawn on the picture because no mail client will reliably position one
    thing over another. Sized from the picture, so it is the same label on a
    640px tile as on a 1200px one.
    """
    from PIL import ImageDraw, ImageFont

    label = text.strip()
    if not label:
        return image
    out = image.copy()
    draw = ImageDraw.Draw(out)
    width = out.size[0]
    size = max(round(width * 0.045), 14)
    try:
        font = ImageFont.load_default(size=size)
    except TypeError:  # an older Pillow: the fixed-size face is still a label
        font = ImageFont.load_default()
    left, top, right, bottom = draw.textbbox((0, 0), label, font=font)
    pad_x, pad_y = round(size * 0.6), round(size * 0.38)
    inset = round(width * 0.04)
    box = (
        inset,
        inset,
        inset + (right - left) + 2 * pad_x,
        inset + (bottom - top) + 2 * pad_y,
    )
    draw.rounded_rectangle(box, radius=round(size * 0.25), fill=_rgb(fill, (30, 30, 30)))
    draw.text(
        (inset + pad_x - left, inset + pad_y - top),
        label,
        font=font,
        fill=_rgb(ink, (255, 255, 255)),
    )
    return out


def _jpeg(image: Any, widest: int) -> bytes:
    if image.size[0] > widest:
        image = image.resize((widest, round(image.size[1] * widest / image.size[0])))
    buffer = io.BytesIO()
    image.convert("RGB").save(buffer, format="JPEG", quality=86, optimize=True, progressive=True)
    return buffer.getvalue()


def tile(
    picture: Opened,
    *,
    ratio: float,
    panel: str,
    badge: str = "",
    badge_fill: str = "",
    badge_ink: str = "",
    marks: framing.Marks | None = None,
) -> bytes:
    """A product photograph as a card shows it."""
    image = cropped(on_panel(picture, panel), ratio, marks)
    if image.size[0] > TILE_WIDTH:
        image = image.resize((TILE_WIDTH, round(image.size[1] * TILE_WIDTH / image.size[0])))
    if badge.strip():
        image = badged(image, badge, fill=badge_fill, ink=badge_ink)
    return _jpeg(image, TILE_WIDTH)


def band(
    picture: Opened,
    *,
    panel: str,
    ratio: float | None = None,
    marks: framing.Marks | None = None,
) -> bytes:
    """A photograph as a full-width band shows it."""
    image = on_panel(picture, panel)
    if ratio is not None:
        image = cropped(image, ratio, marks)
    return _jpeg(image, FULL_WIDTH)


# ------------------------------------------------------------ preparing


def _named(sha: str, kind: str, *parts: object) -> str:
    """A name that is the same for the same picture made the same way."""
    recipe = hashlib.sha256("|".join([sha, *map(str, parts)]).encode()).hexdigest()
    return f"{recipe[:24]}-{kind}.jpg"


class Preparer:
    """One email's pictures: fetched once each, stored once each."""

    def __init__(
        self,
        settings: Settings,
        tenant_id: Any,
        kit: Any,
        *,
        origin: str,
        fetch: Fetch | None = None,
        store: Callable[[str, bytes], str] | None = None,
    ) -> None:
        self.settings = settings
        self.tenant_id = tenant_id
        self.kit = kit
        self.origin = origin
        self._fetch = fetch
        self._store = store
        self._seen: dict[str, Opened | None] = {}
        # What was seen in each of the brand's pictures, by address without
        # its query: where a crop may fall. Filled from the pool.
        self.marks: dict[str, framing.Marks] = {}
        self._client: httpx.AsyncClient | None = None
        # Why nothing made here could be served, if so: then pictures are
        # still checked and still fall back, and only the copying is skipped.
        self.unservable = "" if store is not None else assets.servable(settings, origin)

    async def __aenter__(self) -> Preparer:
        if self._fetch is None:
            self._client = httpx.AsyncClient(
                timeout=assets.REQUEST_TIMEOUT,
                follow_redirects=True,
                headers={"User-Agent": assets.USER_AGENT},
            )
        return self

    async def __aexit__(self, *_: object) -> None:
        if self._client is not None:
            await self._client.aclose()

    def know(self, pool: list[Any]) -> None:
        """Take from the pool what a crop of each picture has to respect."""
        for row in pool:
            marks = framing.marks_from(getattr(row, "meta", None))
            address = str(getattr(row, "url", "") or "").split("?", 1)[0]
            if marks is not None and address:
                self.marks[address] = marks

    def marks_of(self, url: str) -> framing.Marks | None:
        return self.marks.get((url or "").split("?", 1)[0])

    async def open(self, url: str, widest: int = FULL_WIDTH) -> Opened | None:
        if not url or not url.startswith("http"):
            return None
        if url not in self._seen:
            if self._fetch is not None:
                data = await self._fetch(url)
            else:
                assert self._client is not None
                data = await assets.fetch(self._client, sized(url, widest))
            self._seen[url] = opened(data)
        return self._seen[url]

    def keep(self, name: str, data: bytes) -> str:
        if self._store is not None:
            return self._store(name, data)
        key = asset_store.asset_key(self.tenant_id, name)
        if asset_store.configured(self.settings) and asset_store.exists(self.settings, key):
            return asset_store.public_url(self.settings, key)
        return assets.store_derived(self.settings, self.tenant_id, name, data, self.origin)


def _ours(url: str, preparer: Preparer) -> bool:
    """Already a picture this system made and stores."""
    if "/assets/" not in url:
        return False
    base = (preparer.settings.assets_public_base_url or "").rstrip("/")
    bucket = preparer.settings.assets_s3_bucket or ""
    return (
        url.startswith(preparer.origin.rstrip("/"))
        or bool(base and url.startswith(base))
        or bool(bucket and bucket in url)
    )


# How little a half of a picture may vary, in 255ths, and still be called
# empty: one flat colour, as a designer leaves for a headline. Tight on
# purpose — a sky or a wall has a gradient in it and is part of a photograph.
PLAIN_SPREAD = 8
# And how much the other half has to vary for the picture to have a subject.
SUBJECT_SPREAD = 40

OPPOSITE = {"left": "right", "right": "left", "top": "bottom", "bottom": "top"}


def plain_side(image: Any) -> str:
    """Which half of this picture is empty, if one is: left, right, top or bottom.

    A website banner is drawn with half of it left blank for a headline —
    black on the left, the product on the right. Shown on its own in an
    email that is a picture of half a product beside a black rectangle. A
    picture like that is a background for words, or it is cropped to what
    is in it; it is never set down as it is.
    """
    size = 48
    small = image.convert("L").resize((size, size))
    pixels = list(small.getdata())
    half = size // 2

    def spread(keep: Callable[[int, int], bool]) -> int:
        values = sorted(
            pixels[row * size + col] for row in range(size) for col in range(size) if keep(row, col)
        )
        edge = max(len(values) // 20, 1)
        return int(values[-edge] - values[edge - 1])

    halves: dict[str, Callable[[int, int], bool]] = {
        "left": lambda row, col: col < half,
        "right": lambda row, col: col >= half,
        "top": lambda row, col: row < half,
        "bottom": lambda row, col: row >= half,
    }
    for side, keep in halves.items():
        if spread(keep) <= PLAIN_SPREAD and spread(halves[OPPOSITE[side]]) >= SUBJECT_SPREAD:
            return side
    return ""


def subject_of(picture: Opened, plain: str) -> Opened:
    """The half of the picture that has something in it."""
    width, height = picture.image.size
    box = {
        "left": (width // 2, 0, width, height),
        "right": (0, 0, width // 2, height),
        "top": (0, height // 2, width, height),
        "bottom": (0, 0, width, height // 2),
    }[plain]
    kept = picture.image.crop(box)
    return Opened(
        image=kept,
        width=kept.size[0],
        height=kept.size[1],
        transparent=picture.transparent,
        sha=f"{picture.sha}-{plain}",
    )


def twin_of(mark: str, shown: Iterable[str]) -> bool:
    """Whether a picture with this hash is one already in the email, near enough.

    A hash with no bits set is a picture with nothing in it to compare — a
    flat panel, a plain backdrop — and says nothing about being a twin.
    """
    if not mark or not int(mark, 16):
        return False
    return any(assets.hamming(mark, other) <= TWIN_BITS for other in shown)


def without_twins(pool: list[Any]) -> list[Any]:
    """The pool, best first, without a second frame of a photograph already in it.

    For what the designer is offered: two near-identical pictures on the
    list are an invitation to use both. Compared within a kind only — a
    product on white and the same product in a room are different pictures
    that can hash alike.
    """
    kept: list[Any] = []
    marks: dict[str, list[str]] = {}
    for row in pool:
        mark = str(getattr(row, "phash", "") or "")
        kind = assets.shot_of(row)
        if twin_of(mark, marks.get(kind, [])):
            continue
        if mark:
            marks.setdefault(kind, []).append(mark)
        kept.append(row)
    return kept


async def _band_picture(
    preparer: Preparer,
    url: str,
    *,
    ratio: float | None = None,
    shown: list[str] | None = None,
    words_on: list[str] | None = None,
) -> tuple[str, str]:
    """(the address to show, why not) for one full-width photograph.

    `shown` is the hashes of the photographs already in this email. One that
    is nearly the same picture again is refused like one that did not load,
    and what is shown is added to it.

    A picture with an empty half is cropped to the half with something in
    it. `words_on` is given by a hero, which can use an empty top or bottom
    instead: the side is appended to it and the picture is kept whole.
    """
    if _ours(url, preparer):
        return url, ""
    picture = await preparer.open(url)
    if picture is None:
        return "", "it did not load"
    if picture.width < MIN_BAND:
        return "", f"it is only {picture.width}px wide"
    if shown is not None:
        mark = assets.perceptual_hash(picture.image)
        if twin_of(mark, shown):
            return "", "it is nearly the same photograph as one already in the email"
        shown.append(mark)
    marks = preparer.marks_of(url)
    empty = plain_side(picture.image)
    if empty in ("top", "bottom") and words_on is not None:
        words_on.append(empty)
    elif empty:
        if preparer.unservable or picture.width // 2 < MIN_BAND // 2:
            return "", f"its {empty} half is empty, and it cannot be shown on its own"
        picture = subject_of(picture, empty)
        # Half the picture is a different picture: its marks no longer hold.
        marks = None
    if preparer.unservable:
        return url, ""
    panel = preparer.kit.colors.tile
    name = _named(
        picture.sha,
        "copy",
        ratio or "",
        panel if picture.transparent else "",
        *([marks.key] if marks and ratio else []),
    )
    return preparer.keep(name, band(picture, panel=panel, ratio=ratio, marks=marks)), ""


def _other_picture(pool: list[Any], used: set[str], like: str) -> Iterable[str]:
    """The pool's other pictures of the same kind as `like`, best first."""
    from_pool = next((row for row in pool if getattr(row, "url", "") == like), None)
    kind = assets.shot_of(from_pool) if from_pool is not None else "scene"
    for row in pool:
        url = getattr(row, "url", "") or ""
        if url and url not in used and assets.shot_of(row) == kind:
            yield url


def _without_picture(section: Any) -> Any:
    """The same words in the block's own no-picture form, or None for none."""
    from sendox_api.design.spec import HeroText, SectionIntro

    if section.block == "hero_overlay":
        return HeroText(
            eyebrow=section.eyebrow,
            headline=section.headline,
            body=section.body,
            button=section.button,
            badge=section.badge,
        )
    if section.block == "photo_panel":
        return SectionIntro(
            eyebrow=section.eyebrow,
            heading=section.heading,
            body=section.body,
            surface=section.surface,
        )
    return None


async def prepare(
    preparer: Preparer,
    spec: Any,
    *,
    pool: list[Any],
    products: dict[str, Any],
) -> list[str]:
    """Check and store every picture this email shows. Returns what was changed.

    Edits the spec in place: a picture's address becomes ours, a product
    reference gains its prepared tile, a section whose picture cannot be
    shown becomes its no-picture form or is removed.
    """
    notes: list[str] = []
    kit = preparer.kit
    preparer.know(pool)
    ratio = look_module.TILE_RATIO.get(getattr(spec.look, "tile_ratio", "square"), 1.0)
    used = {
        str(getattr(section, "image_url", "") or "")
        for section in spec.sections
        if getattr(section, "image_url", "")
    }
    kept: list[Any] = []
    # The hashes of the photographs already placed, so no band shows a
    # near-twin of one above it. Product cards are not held to this: two
    # colours of one pillowcase are meant to look alike.
    marks: list[str] = []

    for section in spec.sections:
        # ---- one photograph
        first = str(getattr(section, "image_url", "") or "")
        if section.block in PICTURE_BLOCKS and first:
            # A hero sets its words on an empty top or bottom, where the
            # picture left room for them.
            room: list[str] | None = [] if section.block == "hero_overlay" else None
            shown, why = await _band_picture(preparer, first, shown=marks, words_on=room)
            if shown and room:
                section.align = room[0]
            if not shown:
                for other in _other_picture(pool, used, first):
                    shown, _ = await _band_picture(preparer, other, shown=marks)
                    if shown:
                        used.add(other)
                        notes.append(
                            f"the {section.block} photograph could not be shown ({why}), "
                            "so another of the brand's was used"
                        )
                        break
            if shown:
                section.image_url = shown
                kept.append(section)
                continue
            plain = _without_picture(section)
            if plain is not None:
                notes.append(
                    f"the {section.block} photograph could not be shown ({why}) and there "
                    "was no other to use, so its words are set without one"
                )
                kept.append(plain)
            else:
                notes.append(
                    f"left out the {section.block} band: its photograph could not be shown ({why})"
                )
            continue

        # ---- a row of photographs, all one shape
        if section.block == "image_row":
            good = []
            for one in section.images:
                shown, _ = await _band_picture(preparer, one.image_url, ratio=1.0, shown=marks)
                if shown:
                    good.append(one.model_copy(update={"image_url": shown}))
            if len(good) >= 2:
                if len(good) < len(section.images):
                    notes.append("a picture in a row could not be shown and was left out of it")
                section.images = good
                kept.append(section)
            else:
                notes.append("left out a row of pictures: fewer than two of them could be shown")
            continue

        # ---- product photographs
        from sendox_api.design import renderer

        refs = renderer.refs(section)
        if refs:
            badge = str(getattr(section, "badge", "") or "")
            for ref in refs:
                product = products.get(ref.product_id)
                source = getattr(ref, "photo", "") or (
                    (getattr(product, "image_url", "") or "") if product else ""
                )
                # A card's photograph arrives cut square about its middle. Where
                # somebody's head is in it, the whole photograph is opened
                # instead and cut here, around them.
                framed = preparer.marks_of(source)
                picture = None
                if framed is not None and framed.heads and source:
                    picture = await preparer.open(
                        product_images.original(source) or source, TILE_WIDTH * 2
                    )
                if picture is None:
                    framed = None
                    picture = await preparer.open(source, TILE_WIDTH * 2) if source else None
                if picture is None or picture.width < MIN_TILE:
                    ref.image_missing = True
                    ref.image_url, ref.badged = "", False
                    if product is not None:
                        notes.append(
                            f"the photograph of {getattr(product, 'title', 'a product')} "
                            "could not be shown, so its card has none"
                        )
                    continue
                ref.image_missing = False
                if preparer.unservable:
                    continue
                made = tile(
                    picture,
                    ratio=ratio,
                    panel=kit.colors.tile,
                    badge=badge,
                    badge_fill=kit.colors.sale,
                    badge_ink=kit.colors.button_text,
                    marks=framed,
                )
                name = _named(
                    picture.sha,
                    "tile",
                    ratio,
                    kit.colors.tile,
                    badge,
                    kit.colors.sale,
                    *([framed.key] if framed else []),
                )
                ref.image_url = preparer.keep(name, made)
                ref.badged = bool(badge.strip())
        kept.append(section)

    spec.sections = kept
    if preparer.unservable:
        log.info("image_guard.not_copied", reason=preparer.unservable)
    if notes:
        log.info("image_guard.changed", notes=notes[:6])
    return notes
