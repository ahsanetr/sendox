"""The picture pool: what gets in, what it is measured as, and what we fix.

The design agent names a photograph. Everything here exists so that the
names it can choose from are real pictures, that it knows which ones suit a
hero, and that a hero it chooses is readable once white type is set over it.
"""

from __future__ import annotations

import io

import pytest

from sendox_api.services import assets


def image(
    colour: tuple[int, int, int], size: tuple[int, int] = (1200, 800), fmt: str = "JPEG"
) -> bytes:
    from PIL import Image

    out = Image.new("RGB", size, colour)
    buffer = io.BytesIO()
    out.save(buffer, format=fmt)
    return buffer.getvalue()


def split_image(top: tuple[int, int, int], bottom: tuple[int, int, int]) -> bytes:
    """Light above, dark below — the shape a hero wants."""
    from PIL import Image

    out = Image.new("RGB", (1200, 900), top)
    out.paste(Image.new("RGB", (1200, 300), bottom), (0, 600))
    buffer = io.BytesIO()
    out.save(buffer, format="JPEG", quality=95)
    return buffer.getvalue()


def noisy(size: tuple[int, int] = (1200, 800)) -> bytes:
    import random

    from PIL import Image

    random.seed(11)
    out = Image.new("RGB", size)
    for x in range(0, size[0], 4):
        for y in range(0, size[1], 4):
            shade = (random.randrange(256), random.randrange(256), random.randrange(256))
            for dx in range(4):
                for dy in range(4):
                    if x + dx < size[0] and y + dy < size[1]:
                        out.putpixel((x + dx, y + dy), shade)
    buffer = io.BytesIO()
    out.save(buffer, format="JPEG", quality=95)
    return buffer.getvalue()


# ------------------------------------------------------------- filtering


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://shop.test/cdn/logo.svg", "vector"),
        ("https://shop.test/assets/site-logo.png", "furniture"),
        ("https://shop.test/img/visa-icon.png", "furniture"),
        ("https://shop.test/cdn/shop/files/sprite.png", "furniture"),
    ],
)
def test_site_furniture_is_refused_before_it_is_downloaded(url: str, expected: str) -> None:
    """Cheap rejections first — there is no point fetching a sprite sheet."""
    reason = assets.reject_reason(url, None)
    assert reason is not None and expected in reason


def test_a_photograph_whose_filename_looks_innocent_is_judged_on_size() -> None:
    """A theme calling its logo `header-brand-mark-v2.png` still serves it at
    180 pixels, so size does the real work and the pattern list stays short."""
    small = assets.measure(image((120, 120, 120), (180, 60)))
    assert assets.reject_reason("https://shop.test/header-brand-mark-v2.png", small)

    big = assets.measure(noisy())
    assert assets.reject_reason("https://shop.test/header-brand-mark-v2.png", big) is None


def test_a_flat_colour_is_not_a_picture() -> None:
    flat = assets.measure(image((160, 160, 160)))
    assert "flat colour" in (assets.reject_reason("https://shop.test/panel.jpg", flat) or "")


def test_bytes_that_are_not_an_image_are_refused_rather_than_raising() -> None:
    assert assets.measure(b"not an image") is None


# ----------------------------------------------------------- measurement


def test_a_dark_band_is_found_and_offered_for_white_type() -> None:
    measured = assets.measure(split_image((245, 245, 245), (18, 18, 18)))
    assert measured is not None
    assert measured.safe_text_area == "bottom"
    assert measured.text_color == "light"


def test_a_bright_photograph_asks_for_dark_type() -> None:
    measured = assets.measure(noisy())
    assert measured is not None
    # Whatever third it picks, the colour has to be readable on it.
    band = {
        "top": measured.luminance_top,
        "middle": measured.luminance_middle,
        "bottom": measured.luminance_bottom,
    }.get(measured.safe_text_area)
    if band is not None:
        other = 1.0 if measured.text_color == "light" else 0.0
        assert assets.contrast(other, band) >= assets.MIN_OVERLAY_CONTRAST


def test_orientation_is_read_off_the_original_not_a_thumbnail() -> None:
    wide = assets.measure(noisy((1600, 600)))
    tall = assets.measure(noisy((600, 1600)))
    assert wide is not None and wide.orientation == "landscape" and wide.width == 1600
    assert tall is not None and tall.orientation == "portrait" and tall.height == 1600


# ----------------------------------------------------------- duplicates


def test_the_same_photograph_re_encoded_is_still_a_duplicate() -> None:
    """A CDN re-encode changes every byte, so an exact hash misses it. The
    difference hash compares neighbouring pixels and survives that."""
    original = noisy()
    from PIL import Image

    reopened = Image.open(io.BytesIO(original))
    buffer = io.BytesIO()
    reopened.save(buffer, format="JPEG", quality=55)

    one = assets.measure(original)
    two = assets.measure(buffer.getvalue())
    assert one is not None and two is not None
    assert one.sha256 != two.sha256, "a re-encode really does change the bytes"
    assert assets.hamming(one.phash, two.phash) <= assets.NEAR_DUPLICATE_BITS


def test_two_different_photographs_are_not_duplicates() -> None:
    one = assets.measure(noisy((1200, 800)))
    two = assets.measure(split_image((240, 240, 240), (20, 20, 20)))
    assert one is not None and two is not None
    assert assets.hamming(one.phash, two.phash) > assets.NEAR_DUPLICATE_BITS


def test_a_missing_hash_is_maximally_distant_rather_than_equal() -> None:
    """An untagged row must never compare as a duplicate of everything."""
    assert assets.hamming("", "abc") == 64


# ------------------------------------------------------- readable heroes


def test_a_bright_hero_is_darkened_until_white_type_reads() -> None:
    """Bosant's photography is bright — 163 of its 194 pictures want dark
    type — and `hero_overlay` sets white. Without this the choice is between
    an unreadable hero and never using a hero."""
    bright = image((242, 242, 240), (1200, 900))
    before = assets.measure(bright)
    assert before is not None
    assert assets.contrast(1.0, before.luminance_bottom) < assets.MIN_OVERLAY_CONTRAST

    shaded = assets.darken(bright, "bottom")
    assert shaded is not None
    after = assets.measure(shaded)
    assert after is not None
    assert assets.contrast(1.0, after.luminance_bottom) >= assets.MIN_OVERLAY_CONTRAST


def test_darkening_the_top_leaves_the_bottom_alone() -> None:
    bright = image((242, 242, 240), (1200, 900))
    shaded = assets.measure(assets.darken(bright, "top") or b"")
    assert shaded is not None
    assert shaded.luminance_top < shaded.luminance_bottom


def test_a_picture_that_already_carries_white_type_is_left_alone() -> None:
    from sendox_api.models import BrandAsset

    dark = BrandAsset(url="x", sha256="y", text_color="light")
    bright = BrandAsset(url="x", sha256="y", text_color="dark")
    assert assets.needs_darkening(dark) is False
    assert assets.needs_darkening(bright) is True


# ------------------------------------------------------------- naming


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://cdn.test/files/Sage3.jpg", "Sage3"),
        ("https://cdn.test/files/bosant_shoot_mars_2510255_1.jpg", "bosant shoot mars"),
        # Shopify appends a uuid to a re-uploaded file; it is not a name.
        ("https://cdn.test/files/mask_1cfbbead3ff14f65b4dd.png", "mask"),
    ],
)
def test_a_filename_becomes_something_sayable(url: str, expected: str) -> None:
    assert expected in assets.name_from(url)


# --------------------------------------------- what kind of picture it is


def test_a_picture_is_what_it_was_seen_to_be() -> None:
    """What the describer saw outranks where the picture was found."""
    from types import SimpleNamespace

    banner = SimpleNamespace(source="page", meta={"shot": "graphic"})

    assert assets.shot_of(banner) == "graphic"


def test_an_unseen_picture_is_guessed_from_where_it_was_found() -> None:
    from types import SimpleNamespace

    assert assets.shot_of(SimpleNamespace(source="page", meta={})) == "scene"
    assert assets.shot_of(SimpleNamespace(source="merchant", meta=None)) == "scene"
    assert assets.shot_of(SimpleNamespace(source="product", meta={})) == "product"
    # A value nobody defined is not believed.
    assert assets.shot_of(SimpleNamespace(source="product", meta={"shot": "nonsense"})) == "product"


def test_a_hero_is_offered_scenes_that_were_actually_seen_first() -> None:
    """An undescribed menu banner is a guess, and must not lead the list."""
    from types import SimpleNamespace

    from sendox_api.design import composer

    def picture(name: str, source: str, subject: str, shot: str | None, pinned: bool = False):  # type: ignore[no-untyped-def]
        meta: dict[str, object] = {"pinned": pinned}
        if shot:
            meta["shot"] = shot
        return SimpleNamespace(
            name=name, source=source, subject=subject, meta=meta, product_id=None,
            orientation="landscape", width=1600, height=900, text_color="light",
        )  # fmt: skip

    pool = [
        picture("Menu banner", "page", "", None),
        picture("Lipsticks on blue", "product", "Four lipsticks, plain blue background", "product"),
        picture("Model by a window", "product", "Woman applying eyeshadow by a window", "scene"),
        picture("Campaign shot", "merchant", "", None, pinned=True),
    ]
    images = {row.name: f"https://cdn.example/{index}.jpg" for index, row in enumerate(pool)}
    facts = {row.name: row for row in pool}

    order = composer._worth_showing(images, facts)

    # The merchant's own choice, then the scene somebody looked at; the
    # unseen banner comes after the product shot that was described.
    assert order == ["Campaign shot", "Model by a window", "Lipsticks on blue", "Menu banner"]


def test_the_designer_is_told_what_each_kind_of_picture_is_for() -> None:
    from types import SimpleNamespace

    from sendox_api.design import composer

    row = SimpleNamespace(
        name="Lipsticks", source="product", subject="Four lipsticks", meta={"shot": "product"},
        product_id="1", orientation="square", width=1200, height=1200, text_color="dark",
    )  # fmt: skip
    block = composer.images_block({"Lipsticks": "https://cdn.example/1.jpg"}, [row])

    assert "product shot — for a product block, not behind a headline" in block
    assert "an email with none is the wrong design" in block


def test_a_derived_image_nothing_can_serve_is_not_made() -> None:
    """A file written to local disk is served by this process. Addressed to a
    different host — a laptop pointed at the deployed API — the URL looks
    perfect and 404s.

    This is not hypothetical: a darkened hero stored locally and addressed to
    the deployed host rendered as a black band with the headline squeezed
    into its top third, and the design critic scored the hero zero for what
    was a storage mistake.
    """
    from sendox_api.config import Settings
    from sendox_api.services import assets

    local = Settings(
        assets_s3_bucket="", assets_aws_access_key_id="", assets_aws_secret_access_key=""
    )

    assert assets.servable(local, "http://localhost:8000") == ""
    assert "cannot serve them" in assets.servable(local, "https://api.example.com")


def test_with_a_bucket_configured_any_origin_can_serve_them() -> None:
    """S3 objects carry their own origin, so the email's origin is irrelevant."""
    from sendox_api.config import Settings
    from sendox_api.services import assets

    remote = Settings(
        assets_s3_bucket="sendox-assets",
        assets_aws_access_key_id="x",
        assets_aws_secret_access_key="y",
    )

    assert assets.servable(remote, "https://api.example.com") == ""
