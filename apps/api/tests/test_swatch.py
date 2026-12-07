"""Reading a colourway's colour off its own photograph.

Shopify names a variant's colour and never gives a hex, so a real brand's
colour strip rendered as a heading with nothing under it — the dots have been
drawable since the block library was written and nothing could fill them.

The questions worth asking are about *doubt*, not about arithmetic. Any
function will return a colour for any picture; the ones that matter are
whether it says "I do not know" when the picture is a photograph of a made bed
rather than of the cloth, and whether it ever overwrites what the merchant
said. A dot in the wrong colour tells a customer something false about what
they are buying, which is worse than no dot at all.

The fixtures are generated images, so the test says what is in them. The
thresholds themselves were calibrated against fourteen real product
photographs; `tests/test_brand_eval.py` is the pattern for checking real ones
and this is not that.
"""

import io
from pathlib import Path

import pytest

from sendox_api.services import swatch


def _image(
    *,
    product: tuple[int, int, int] = (134, 173, 197),
    background: tuple[int, int, int] = (255, 255, 255),
    fill: float = 0.5,
    noise: int = 0,
    size: int = 200,
    blotch: tuple[int, int, int] | None = None,
    blotch_fill: float = 0.58,
    transparent: bool = False,
) -> bytes:
    """A packshot: a block of one colour on a background.

    `fill` is how much of the frame the product takes, `noise` how far the
    product's pixels wander from its colour — which is what tells a plain
    cloth from a striped one. `blotch` paints a small patch of something else
    inside it: a printed logo, a label, a bright highlight.
    """
    import random

    from PIL import Image as Pillow

    random.seed(7)
    mode = "RGBA" if transparent else "RGB"
    empty = (0, 0, 0, 0) if transparent else background
    canvas = Pillow.new(mode, (size, size), empty)
    pixels = canvas.load()
    assert pixels is not None
    side = int(size * fill)
    start = (size - side) // 2
    opaque = (255,) if transparent else ()
    for x in range(start, start + side):
        for y in range(start, start + side):
            pixels[x, y] = (
                *(max(0, min(255, channel + random.randint(-noise, noise))) for channel in product),
                *opaque,
            )
    if blotch is not None:
        # A third of the product, in one corner of it: enough to move a mean
        # and not enough to move a median. A fifth was not enough — the
        # highlight trim removed the whole patch before the median was taken,
        # so mean and median agreed and the test could not tell them apart.
        patch = max(1, int(side * blotch_fill))
        for x in range(start, start + patch):
            for y in range(start, start + patch):
                pixels[x, y] = (*blotch, *opaque)
    out = io.BytesIO()
    canvas.save(out, format="PNG")
    return out.getvalue()


# ----------------------------------------------------------- what it reads


def test_the_colour_of_a_plain_product_is_read_from_the_middle() -> None:
    found = swatch.sample(_image(product=(134, 173, 197)))

    assert found is not None
    assert found.hex == "#86adc5"
    assert found.trusted


def test_a_printed_logo_does_not_move_the_colour() -> None:
    """Median, not mean. A white label on a dark sheet pulls a mean several
    shades lighter; the median is still the sheet."""
    plain = swatch.sample(_image(product=(72, 50, 41), fill=0.8))
    # A red label, not a white one: white is within the tolerance of the
    # white background and gets dropped as background before the colour is
    # taken, so a white patch could not tell a mean from a median.
    labelled = swatch.sample(_image(product=(72, 50, 41), fill=0.8, blotch=(210, 60, 60)))

    assert plain is not None and labelled is not None
    assert labelled.hex == plain.hex == "#483229"


def test_the_white_background_does_not_drag_the_colour_pale() -> None:
    """A mean over the whole frame is the product averaged with its
    background, which for a packshot on white is a lighter product."""
    dark = swatch.sample(_image(product=(72, 50, 41), fill=0.4))

    assert dark is not None
    assert dark.hex == "#483229", "the background was averaged in"


def test_a_product_on_a_coloured_background_is_still_the_product() -> None:
    """Most shots are on white and some are on a tone. The frame says which,
    so nothing here assumes white."""
    found = swatch.sample(_image(product=(90, 120, 80), background=(230, 220, 200)))

    assert found is not None
    assert found.hex == "#5a7850"


def test_a_cut_out_shot_is_read_against_white_not_against_its_alpha() -> None:
    """A transparent background converts to black if the alpha is ignored —
    and a *dark* product on black is then indistinguishable from its own
    background, so the colour is thrown away as background and the answer is
    "we could not read this". A dark cut-out packshot is exactly the common
    case that would hit.
    """
    # Charcoal, which is a real colourway colour and within the background
    # tolerance of black: unflattened, this product *is* its own background.
    found = swatch.sample(_image(product=(25, 22, 20), fill=0.5, transparent=True))

    assert found is not None
    assert found.hex == "#191614"
    assert found.trusted, "the product was mistaken for its own background"


# -------------------------------------------------------------- what it doubts


def test_a_fold_shadow_does_not_make_a_plain_sheet_look_patterned() -> None:
    """Every product shot has a dark fold in it, and a plain sheet with one
    must still read as plain. A median colour and a spread measured as a
    median distance are both robust to it — which is why the first version's
    explicit trimming of the darkest and lightest tenth turned out to change
    no answer and was removed."""
    folded = swatch.sample(
        _image(product=(200, 180, 160), fill=0.9, blotch=(30, 26, 22), blotch_fill=0.3)
    )

    assert folded is not None
    assert folded.hex == "#c8b4a0"
    assert folded.trusted, "the shadow was read as part of the cloth"


def test_a_patterned_product_is_not_reduced_to_one_dot() -> None:
    """A striped duvet cover has a median colour and it is not "the colour of
    this product". The photograph of a made bed that came back brown for a
    colour called "Sky" is the real case this is for."""
    found = swatch.sample(_image(product=(120, 120, 120), noise=110, fill=0.8))

    assert found is not None
    assert not found.trusted
    assert "patterned" in found.reason or "uniform" in found.reason


def test_a_product_filling_almost_nothing_lowers_confidence_without_deciding_it() -> None:
    """The most reliable reading in the calibration set — an ice-blue sheet
    with a spread of 8 — filled 6% of the frame. Treating coverage as the
    answer would have thrown it away."""
    tiny = swatch.sample(_image(fill=0.08))

    assert tiny is not None
    assert tiny.confidence < 1.0
    assert tiny.trusted, "a tight reading of a small area is still a reading"


def test_a_picture_that_is_all_background_says_so() -> None:
    found = swatch.sample(_image(fill=0.0))

    assert found is not None
    assert found.confidence == 0.0
    assert not found.trusted
    assert "background" in found.reason


def test_something_that_is_not_an_image_is_nothing_rather_than_a_colour() -> None:
    """Which is a different answer from "a colour we are unsure of"."""
    assert swatch.sample(b"this is not a picture") is None
    assert swatch.sample(b"") is None


def test_a_picture_too_small_to_read_is_reported_not_guessed() -> None:
    found = swatch.sample(_image(size=6))

    assert found is not None
    assert found.confidence == 0.0
    assert "too small" in found.reason


@pytest.mark.parametrize("confidence,expected", [(0.0, False), (0.54, False), (0.55, True)])
def test_the_bar_for_drawing_a_dot_is_one_number(confidence: float, expected: bool) -> None:
    assert (
        swatch.Sampled(hex="#000000", confidence=confidence, reason="", coverage=1.0).trusted
        is expected
    )


# ------------------------------------------------- against real photographs
#
# Five colourway shots from a real bed-linen shop, saved at 400px (96 KB in
# total). Generated fixtures cannot stand in for these: flat colour with a
# hard-edged patch behaved identically with and without the shadow trim,
# while on real photographs the trim is the difference between nine and
# eleven of fourteen colours being confident enough to draw.

REAL = Path(__file__).parent / "fixtures" / "colourways"

# What a person reading the photographs says each one is, and whether a dot
# in that colour would be honest.
EXPECTED = {
    # Plain cloth, cleanly shot: a dot.
    "sollys.jpg": ("#e3d3a2", True),
    "manelys.jpg": ("#c4b8a1", True),
    "kastanje.jpg": ("#483229", True),
    # Too little of the frame is the cloth, and what there is is not uniform.
    "havre-beige.jpg": ("#b6b2ae", False),
    # A photograph of a made bed, not of the cloth. Comes back brown for a
    # colour the shop calls "Sky", which is the whole reason confidence
    # exists here.
    "sky.jpg": ("#533f36", False),
}


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_a_real_colourway_photograph_reads_as_a_person_would_say(name: str) -> None:
    found = swatch.sample((REAL / name).read_bytes())
    colour, trusted = EXPECTED[name]

    assert found is not None
    assert found.hex == colour
    assert found.trusted is trusted, found.reason


def test_the_shadow_trim_earns_its_place_on_real_photographs() -> None:
    """Without it, two of these three stop being confident enough to draw —
    and it made no difference at all on a generated fixture, which is why
    this test reads real files."""
    kept = [
        name
        for name in ("sollys.jpg", "manelys.jpg", "kastanje.jpg")
        if (sampled := swatch.sample((REAL / name).read_bytes())) and sampled.trusted
    ]

    assert len(kept) == 3

    before = swatch.TRIM
    try:
        swatch.TRIM = 0.0
        without = [
            name
            for name in ("sollys.jpg", "manelys.jpg", "kastanje.jpg")
            if (sampled := swatch.sample((REAL / name).read_bytes())) and sampled.trusted
        ]
    finally:
        swatch.TRIM = before

    assert len(without) < 3, "the trim changes nothing, so it should be deleted"
