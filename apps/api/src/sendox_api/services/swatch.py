"""What colour a colourway actually is, read off its own photograph.

A product card can show the colours a thing comes in as a row of dots, and the
block library has been able to draw them since it was written. Nothing could
fill them in: Shopify gives a variant a colour *name* — "Isblå", "Havre-
beige" — and never a hex, and the only place a name-to-hex map existed was the
hand-written reference kits. So a real brand's colour strip rendered as a
heading with nothing under it.

The one place the colour is written down is the photograph of that colourway.
This reads it from there.

**Median, not mean.** A mean over a product shot drags toward the white
background and toward any label printed on the cloth; the median of what is
left after the background is removed is the cloth itself.

**The background is measured, not assumed.** Most product shots are on white,
some are on a tone, and a few are a room. The frame around the edge of the
picture says which, and pixels close to it are dropped as background rather
than averaged into the answer.

**Confidence is reported, never guessed around.** A striped duvet cover and a
photograph of a made bed both produce a colour, and neither is "the colour of
this product". A wide spread of surviving pixels means we do not know, and the
caller shows the colour's name without a dot — because a dot in the wrong
colour tells a customer something false about what they are buying, while a
missing dot tells them nothing at all.
"""

from __future__ import annotations

import io
import re
import uuid
from dataclasses import dataclass
from typing import Any

import structlog
from sqlalchemy import select
from sqlalchemy.orm import Session

log = structlog.get_logger(__name__)

# The middle of the picture, where a packshot puts the product.
CENTRE = (0.25, 0.25, 0.75, 0.75)

# How wide a frame around the edge is read as background.
FRAME = 0.06

# How close to the background a pixel has to be to count as background,
# as a distance in RGB space (0-441).
BACKGROUND_NEAR = 40.0

# The darkest and lightest tenth of what is left: the fold's shadow and the
# light's highlight.
TRIM = 0.10

# Below this, the caller shows the colour's name and no dot.
TRUSTED = 0.55

# How spread out the surviving pixels may be before the answer stops meaning
# anything. Measured, not guessed: fourteen real colourway photographs from a
# bed-linen shop gave spreads of 8 to 42 for the twelve where the colour came
# out right, and 66 and 94 for the two that are photographs of a made bed
# rather than of the cloth — which came back brown for a colour called "Sky".
# So the band between them is where confidence falls away.
TIGHT = 25.0
LOOSE = 65.0

# Below this much of the middle, what was read is mostly not the product. It
# lowers confidence rather than deciding it: the tightest reading in that set
# — an ice-blue sheet with a spread of 8 — filled only 6% of the frame, and
# punishing it for that would throw away the most reliable answer there.
ENOUGH_SEEN = 0.10


@dataclass(frozen=True)
class Sampled:
    """A colour read off a photograph, and how much to believe it."""

    hex: str
    confidence: float
    # Why it is as confident as it is, in words a merchant can act on.
    reason: str
    # What fraction of the centre of the picture was actually the product.
    coverage: float

    @property
    def trusted(self) -> bool:
        return self.confidence >= TRUSTED

    def as_dict(self) -> dict[str, Any]:
        return {
            "hex": self.hex,
            "confidence": round(self.confidence, 3),
            "reason": self.reason,
            "coverage": round(self.coverage, 3),
        }


Pixel = tuple[int, int, int]


def _rgb(raw: Any) -> Pixel:
    """One pixel as three channels. Pillow's accessor is untyped and its
    tuple's length depends on the mode, so the narrowing happens here once."""
    return (int(raw[0]), int(raw[1]), int(raw[2]))


def _median(values: list[int]) -> int:
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) // 2


def _distance(one: Pixel, two: Pixel) -> float:
    return float(sum((a - b) ** 2 for a, b in zip(one, two, strict=True)) ** 0.5)


def _spread(pixels: list[Pixel], middle: Pixel) -> float:
    """The median distance from the median colour.

    Median rather than standard deviation for the same reason as the colour
    itself: one bright logo in the corner of a plain grey sheet should not be
    able to say the sheet is not plain.
    """
    if not pixels:
        return 0.0
    return float(_median([int(_distance(pixel, middle)) for pixel in pixels]))


def sample(data: bytes) -> Sampled | None:
    """The colour of the product in this photograph, or nothing.

    Returns None only when the bytes are not a readable image. A picture this
    cannot make sense of comes back with a low confidence and a reason, which
    is a different thing from a picture that will not open.
    """
    from PIL import Image as Pillow
    from PIL import UnidentifiedImageError

    try:
        image = Pillow.open(io.BytesIO(data))
        image.load()
    except (UnidentifiedImageError, OSError, ValueError):
        return None

    # Flattened onto white, because a cut-out product shot is a PNG with a
    # transparent background and its alpha reads as black.
    rgba = image.convert("RGBA")
    flat = Pillow.new("RGB", rgba.size, (255, 255, 255))
    flat.paste(rgba, mask=rgba.split()[3])
    flat.thumbnail((160, 160))
    width, height = flat.size
    if width < 8 or height < 8:
        return Sampled("#000000", 0.0, "the picture is too small to read a colour from", 0.0)

    pixels = flat.load()
    if pixels is None:  # pragma: no cover - Pillow always gives one here
        return None

    # --- what the background is, from the frame around the edge
    edge = max(1, int(min(width, height) * FRAME))
    border: list[Pixel] = []
    for x in range(width):
        for y in (*range(edge), *range(height - edge, height)):
            border.append(_rgb(pixels[x, y]))
    for y in range(height):
        for x in (*range(edge), *range(width - edge, width)):
            border.append(_rgb(pixels[x, y]))
    background = (
        (
            _median([p[0] for p in border]),
            _median([p[1] for p in border]),
            _median([p[2] for p in border]),
        )
        if border
        else (255, 255, 255)
    )

    # --- the centre, minus anything that looks like the background
    left, top, right, bottom = (
        int(width * CENTRE[0]),
        int(height * CENTRE[1]),
        int(width * CENTRE[2]),
        int(height * CENTRE[3]),
    )
    centre = [_rgb(pixels[x, y]) for x in range(left, right) for y in range(top, bottom)]
    if not centre:
        return Sampled("#000000", 0.0, "the picture has no middle to read", 0.0)

    cloth = [p for p in centre if _distance(p, background) > BACKGROUND_NEAR]
    coverage = len(cloth) / len(centre)
    if not cloth:
        return Sampled(
            _hex(background),
            0.0,
            "the middle of the picture is the same colour as its background, so there is "
            "nothing here to read as the product",
            0.0,
        )

    # The darkest and lightest tenth go: one is the shadow in the fold, the
    # other the highlight where the light hits. Measured, and worth it — on
    # fourteen real colourway photographs, trimming takes the number we are
    # confident enough to draw from nine to eleven. A fixture of flat colour
    # with one hard-edged dark patch showed no difference at all, which is
    # why the test for this uses real photographs.
    by_light = sorted(cloth, key=lambda p: p[0] + p[1] + p[2])
    cut = int(len(by_light) * TRIM)
    body = by_light[cut : len(by_light) - cut] or by_light

    middle = (
        _median([p[0] for p in body]),
        _median([p[1] for p in body]),
        _median([p[2] for p in body]),
    )
    spread = _spread(body, middle)

    # --- how much to believe it
    #
    # Two independent doubts, multiplied: how much of the middle was actually
    # product, and how much one colour it was. A patterned fabric fails the
    # second however cleanly it was shot.
    tightness = 1.0 if spread <= TIGHT else max(0.0, (LOOSE - spread) / (LOOSE - TIGHT))
    seen = min(1.0, coverage / ENOUGH_SEEN)
    confidence = round(tightness * (0.5 + 0.5 * seen), 3)

    if spread > LOOSE:
        reason = "the product is patterned or multi-coloured, so one dot would misrepresent it"
    elif coverage < ENOUGH_SEEN:
        reason = "the product fills very little of the picture, so most of what was read is not it"
    elif confidence >= TRUSTED:
        reason = "read from the middle of the photograph, with its background removed"
    else:
        reason = "the colour of the photograph is not uniform enough to be sure of one dot"

    return Sampled(hex=_hex(middle), confidence=confidence, reason=reason, coverage=coverage)


def _hex(colour: Pixel) -> str:
    return "#{:02x}{:02x}{:02x}".format(*colour)


# ----------------------------------------------------- reading a whole family


async def read_colours(
    session: Session, tenant_id: uuid.UUID, *, pace: float = 0.0
) -> dict[str, int]:
    """Sample every colourway that has a photograph and no merchant answer.

    Returns a count of what happened, for the job row. Never raises: a shop
    that will not serve one image leaves that colour as a name, which is the
    state everything already handles.

    A merchant's own hex is left alone. They are looking at the product, we
    are looking at a photograph of it, and a crawl that overwrote their
    correction would be the one thing worse than having no colour at all.
    """
    import asyncio

    import httpx

    from sendox_api.models import Product
    from sendox_api.services import assets

    rows = [
        row
        for row in session.scalars(
            select(Product).where(Product.family_key.is_not(None)).order_by(Product.title)
        )
        if row.image_url and row.swatch_source != "merchant"
    ]
    tally = {"looked": len(rows), "read": 0, "trusted": 0, "unreadable": 0}
    if not rows:
        return tally

    async with httpx.AsyncClient(
        timeout=assets.REQUEST_TIMEOUT,
        follow_redirects=True,
        headers={"User-Agent": assets.USER_AGENT},
    ) as client:
        for index, row in enumerate(rows):
            if index and pace:
                await asyncio.sleep(pace)
            data = await assets.fetch(client, row.image_url or "")
            found = sample(data) if data else None
            if found is None:
                tally["unreadable"] += 1
                continue
            row.swatch_hex = found.hex
            row.swatch_confidence = found.confidence
            row.swatch_source = "sampled"
            row.swatch_note = found.reason[:300]
            tally["read"] += 1
            tally["trusted"] += 1 if found.trusted else 0

    session.flush()
    log.info("swatch.read_colours", tenant=str(tenant_id), **tally)
    return tally


def correct(session: Session, tenant_id: uuid.UUID, *, title: str, hex_value: str) -> int:
    """The merchant's own answer for a colourway, which wins and stays won.

    Applied to every row of that colour within the family, because a brand
    that says "Isblå is #87adc5" is telling us about the colour and not about
    one row of the catalogue.
    """
    from sendox_api.models import Product

    cleaned = hex_value.strip().lower()
    if not re.fullmatch(r"#[0-9a-f]{6}", cleaned):
        raise ValueError("a colour has to be a six-digit hex, like #87adc5")

    row = session.scalars(select(Product).where(Product.title == title)).first()
    if row is None:
        raise ValueError(f"no product called {title!r}")

    changed = 0
    for sibling in session.scalars(
        select(Product).where(
            Product.family_key == row.family_key,
            Product.family_variant == row.family_variant,
        )
        if row.family_key
        else select(Product).where(Product.title == title)
    ):
        sibling.swatch_hex = cleaned
        sibling.swatch_confidence = 1.0
        sibling.swatch_source = "merchant"
        sibling.swatch_note = "you chose this colour"
        changed += 1
    session.flush()
    log.info("swatch.corrected", tenant=str(tenant_id), colour=row.family_variant, rows=changed)
    return changed
