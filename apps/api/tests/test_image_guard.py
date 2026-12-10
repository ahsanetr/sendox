"""Every picture an email shows is checked, shaped and stored, or replaced."""

from __future__ import annotations

import asyncio
import io
import uuid
from types import SimpleNamespace
from typing import Any

from PIL import Image

from sendox_api.config import Settings
from sendox_api.design import reference_kits, renderer
from sendox_api.design.spec import EmailSpec, Look
from sendox_api.services import image_guard

KIT = reference_kits.LOUVERA


def png(
    width: int, height: int, *, cutout: bool = False, subject: tuple[int, int] | None = None
) -> bytes:
    image = Image.new("RGBA", (width, height), (0, 0, 0, 0) if cutout else (200, 190, 180, 255))
    if subject is not None:
        x, y = subject
        for dx in range(-30, 30):
            for dy in range(-30, 30):
                if 0 <= x + dx < width and 0 <= y + dy < height and (dx + dy) % 3:
                    image.putpixel((x + dx, y + dy), (20, 40, 90, 255))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def stored() -> tuple[dict[str, bytes], Any]:
    kept: dict[str, bytes] = {}

    def store(name: str, data: bytes) -> str:
        kept[name] = data
        return f"https://ours.test/assets/{name}"

    return kept, store


def prepared(
    spec: EmailSpec, pictures: dict[str, bytes | None], **kwargs: Any
) -> tuple[list[str], dict[str, bytes]]:
    kept, store = stored()

    async def fetch(url: str) -> bytes | None:
        return pictures.get(url)

    async def go() -> list[str]:
        async with image_guard.Preparer(
            Settings(env="test", log_level="WARNING"),
            uuid.uuid4(),
            KIT,
            origin="https://ours.test",
            fetch=fetch,
            store=store,
        ) as preparer:
            return await image_guard.prepare(preparer, spec, **kwargs)

    return asyncio.run(go()), kept


def catalogue(**images: str | None) -> dict[str, renderer.Product]:
    return {
        key: renderer.Product(
            title=f"Thing {key}", url=f"https://shop.test/{key}", image_url=url, price="1"
        )
        for key, url in images.items()
    }


# ------------------------------------------------------------- pictures


def test_a_cut_out_is_set_on_the_brands_light_panel() -> None:
    picture = image_guard.opened(png(400, 400, cutout=True))
    assert picture is not None and picture.transparent
    flat = image_guard.on_panel(picture, "#f5f3ee")
    assert flat.mode == "RGB"
    assert flat.getpixel((5, 5)) == (245, 243, 238)
    # A photograph that merely has an alpha channel is not a cut-out.
    assert not image_guard.opened(png(400, 400)).transparent  # type: ignore[union-attr]


def test_a_crop_keeps_the_subject_in_frame() -> None:
    # A wide picture whose subject is far to the right, cropped to a square.
    picture = image_guard.opened(png(900, 300, subject=(800, 150)))
    assert picture is not None
    square = image_guard.cropped(image_guard.on_panel(picture, "#fff"), 1.0)
    assert square.size == (300, 300)
    dark = sum(1 for pixel in square.getdata() if pixel[2] > pixel[0] + 30)
    assert dark > 1000, "the subject was cropped out"
    # A centred crop of the same picture would have had none of it.
    centre = image_guard.on_panel(picture, "#fff").crop((300, 0, 600, 300))
    assert sum(1 for pixel in centre.getdata() if pixel[2] > pixel[0] + 30) == 0


def test_a_tile_is_the_shape_the_design_chose_and_carries_its_badge() -> None:
    picture = image_guard.opened(png(800, 800))
    assert picture is not None
    plain = Image.open(io.BytesIO(image_guard.tile(picture, ratio=1.25, panel="#fff")))
    assert plain.size == (640, 800)
    marked = Image.open(
        io.BytesIO(
            image_guard.tile(
                picture,
                ratio=1.25,
                panel="#fff",
                badge="-30 %",
                badge_fill="#b00020",
                badge_ink="#fff",
            )
        )
    )
    red = sum(
        1 for pixel in marked.crop((0, 0, 200, 120)).getdata() if pixel[0] > 140 > pixel[1] + 60
    )
    assert red > 500
    assert image_guard.opened(b"not a picture") is None


def test_a_shop_picture_is_asked_for_at_the_size_it_is_shown() -> None:
    url = "https://cdn.shopify.com/s/files/1/a.jpg?v=3&width=4000&height=600&crop=center"
    assert image_guard.sized(url, 1200) == "https://cdn.shopify.com/s/files/1/a.jpg?v=3&width=1200"
    assert image_guard.sized("https://other.test/a.jpg", 1200) == "https://other.test/a.jpg"


# ------------------------------------------------------------- the chain


def _spec(*sections: dict[str, Any], look: Look | None = None) -> EmailSpec:
    return EmailSpec.model_validate(
        {
            "title": "t",
            "sections": [{"block": "logo_header"}, *sections, {"block": "footer"}],
            "look": (look or Look()).model_dump(),
        }
    )


def test_product_photographs_are_cropped_badged_and_stored_as_ours() -> None:
    spec = _spec(
        {
            "block": "grouped_product_grid",
            "badge": "-30 %",
            "groups": [{"heading": "Sale", "products": [{"product_id": "a"}, {"product_id": "b"}]}],
        },
        look=Look(tile_ratio="portrait"),
    )
    pictures = {
        "https://shop.test/a.png": png(900, 900, cutout=True),
        "https://shop.test/b.png": None,
    }
    notes, kept = prepared(
        spec,
        pictures,
        pool=[],
        products=catalogue(a="https://shop.test/a.png", b="https://shop.test/b.png"),
    )
    first, second = spec.sections[1].groups[0].products  # type: ignore[union-attr]
    assert first.image_url.startswith("https://ours.test/assets/") and first.badged
    assert Image.open(io.BytesIO(next(iter(kept.values())))).size == (640, 800)
    # The one that would not load has a card and no picture.
    assert second.image_missing and not second.image_url
    assert any("Thing b" in note for note in notes)
    markup = renderer.to_mjml(
        spec, KIT, catalogue(a="https://shop.test/a.png", b="https://shop.test/b.png")
    )
    assert "https://shop.test/b.png" not in markup and 'src=""' not in markup
    assert markup.count('css-class="product-img"') == 1


def _row(url: str, shot: str = "scene") -> Any:
    return SimpleNamespace(
        url=url, name=url.rsplit("/", 1)[-1], meta={"shot": shot}, subject="x", source="page"
    )


def test_a_picture_that_will_not_load_is_replaced_by_another_of_its_kind(monkeypatch: Any) -> None:
    monkeypatch.setattr(image_guard.assets, "shot_of", lambda row: row.meta["shot"])
    spec = _spec({"block": "lifestyle_image", "image_url": "https://shop.test/gone.jpg"})
    pool = [
        _row("https://shop.test/gone.jpg"),
        _row("https://shop.test/pack.jpg", "product"),
        _row("https://shop.test/room.jpg"),
    ]
    notes, _ = prepared(
        spec, {"https://shop.test/room.jpg": png(1400, 900)}, pool=pool, products={}
    )
    assert spec.sections[1].image_url.startswith("https://ours.test/assets/")  # type: ignore[union-attr]
    assert "another of the brand's" in notes[0]


def test_with_no_other_picture_the_words_are_kept_and_the_box_is_not(monkeypatch: Any) -> None:
    monkeypatch.setattr(image_guard.assets, "shot_of", lambda row: row.meta["shot"])
    spec = _spec(
        {
            "block": "hero_overlay",
            "image_url": "https://shop.test/gone.jpg",
            "headline": "Soft all night",
        },
        {"block": "photo_panel", "image_url": "https://shop.test/small.jpg", "heading": "Bamboo"},
        {"block": "lifestyle_image", "image_url": "https://shop.test/gone2.jpg"},
    )
    notes, _ = prepared(spec, {"https://shop.test/small.jpg": png(200, 200)}, pool=[], products={})
    assert [section.block for section in spec.sections] == [
        "logo_header",
        "hero_text",
        "section_intro",
        "footer",
    ]
    assert spec.sections[1].headline == "Soft all night"  # type: ignore[union-attr]
    assert len(notes) == 3
    assert "image_url" not in renderer.to_mjml(spec, KIT, {})


def test_a_row_of_pictures_keeps_the_ones_that_load_in_one_shape() -> None:
    spec = _spec(
        {
            "block": "image_row",
            "images": [
                {"image_url": "https://shop.test/1.jpg"},
                {"image_url": "https://shop.test/2.jpg"},
                {"image_url": "https://shop.test/3.jpg"},
            ],
        }
    )
    pictures = {"https://shop.test/1.jpg": png(900, 600), "https://shop.test/3.jpg": png(600, 1200)}
    _, kept = prepared(spec, pictures, pool=[], products={})
    assert len(spec.sections[1].images) == 2  # type: ignore[union-attr]
    assert {Image.open(io.BytesIO(data)).size for data in kept.values()} == {(600, 600)}


def test_the_designer_is_told_what_there_is_to_show(monkeypatch: Any) -> None:
    monkeypatch.setattr(image_guard.assets, "shot_of", lambda row: row.meta["shot"])
    said = image_guard.counts_block(
        [_row("a"), _row("b"), _row("c", "product")], products=6, pictured=5
    )
    assert "2 scenes" in said and "1 product shots" in said and "0 graphics" in said
    assert "5 of the 6 products" in said


def test_only_pictures_that_answer_are_reachable() -> None:
    async def probe(url: str) -> bool:
        return "ok" in url

    answers = asyncio.run(
        image_guard.reachable(
            ["https://a.test/ok.jpg", "https://a.test/gone.jpg", "", "/local"], probe=probe
        )
    )
    assert answers == {"https://a.test/ok.jpg": True, "https://a.test/gone.jpg": False}


# ------------------------------------------------------------ near-twins


def _scene(seed: int, width: int = 900, height: int = 600) -> bytes:
    """A picture with something in it, different for each seed."""
    import random

    rng = random.Random(seed)
    image = Image.new("RGB", (width, height), (120, 120, 120))
    for _ in range(40):
        x, y = rng.randrange(width), rng.randrange(height)
        shade = rng.randrange(256)
        image.paste((shade, shade, shade), (x, y, min(x + 160, width), min(y + 120, height)))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _brighter(data: bytes) -> bytes:
    """The same photograph as a CDN might serve it again: resized, lighter."""
    image = Image.open(io.BytesIO(data)).resize((1200, 800)).point(lambda v: min(v + 12, 255))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def test_a_second_frame_of_the_same_photograph_is_not_shown_twice(monkeypatch: Any) -> None:
    monkeypatch.setattr(image_guard.assets, "shot_of", lambda row: row.meta["shot"])
    one = _scene(1)
    spec = _spec(
        {"block": "lifestyle_image", "image_url": "https://shop.test/bed.jpg"},
        {"block": "lifestyle_image", "image_url": "https://shop.test/bed-again.jpg"},
    )
    pool = [
        _row("https://shop.test/bed.jpg"),
        _row("https://shop.test/bed-again.jpg"),
        _row("https://shop.test/window.jpg"),
    ]
    pictures = {
        "https://shop.test/bed.jpg": one,
        "https://shop.test/bed-again.jpg": _brighter(one),
        "https://shop.test/window.jpg": _scene(2),
    }
    notes, kept = prepared(spec, pictures, pool=pool, products={})
    assert any("nearly the same photograph" in note for note in notes)
    assert len(kept) == 2  # the bed once, and the window in place of its twin
    # With no other picture to use, the twin's band goes instead.
    alone = _spec(
        {"block": "lifestyle_image", "image_url": "https://shop.test/bed.jpg"},
        {"block": "lifestyle_image", "image_url": "https://shop.test/bed-again.jpg"},
    )
    prepared(alone, pictures, pool=pool[:2], products={})
    assert [s.block for s in alone.sections].count("lifestyle_image") == 1


def test_the_designer_is_not_offered_two_frames_of_one_photograph(monkeypatch: Any) -> None:
    monkeypatch.setattr(image_guard.assets, "shot_of", lambda row: row.meta["shot"])

    def row(name: str, mark: str, shot: str = "scene") -> Any:
        return SimpleNamespace(url=name, name=name, phash=mark, meta={"shot": shot})

    pool = [
        row("bed", "ffff0000ffff0000"),
        row("bed-again", "ffff0000ffff0003"),  # two bits away
        row("window", "0f0f0f0f0f0f0f0f"),
        row("bed-on-white", "ffff0000ffff0000", "product"),  # another kind of picture
        row("unmeasured", ""),
    ]
    assert [r.name for r in image_guard.without_twins(pool)] == [
        "bed",
        "window",
        "bed-on-white",
        "unmeasured",
    ]


# ------------------------------------------------------ pictures with room


def _banner(plain: str = "left") -> bytes:
    """A website banner: one half flat black, a subject in the other."""
    import random

    rng = random.Random(7)
    image = Image.new("RGB", (1200, 600), (0, 0, 0))
    box = {
        "left": (600, 0, 1200, 600),
        "right": (0, 0, 600, 600),
        "top": (0, 300, 1200, 600),
        "bottom": (0, 0, 1200, 300),
    }[plain]
    for _ in range(300):
        x = rng.randrange(box[0], box[2] - 40)
        y = rng.randrange(box[1], box[3] - 40)
        shade = rng.randrange(60, 256)
        image.paste((shade, shade, shade), (x, y, x + 40, y + 40))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def test_a_picture_with_an_empty_half_is_known_for_one() -> None:
    for side in ("left", "right", "top", "bottom"):
        assert image_guard.plain_side(Image.open(io.BytesIO(_banner(side)))) == side
    # A photograph with something everywhere, and a flat panel, are neither.
    assert image_guard.plain_side(Image.open(io.BytesIO(_scene(3)))) == ""
    assert image_guard.plain_side(Image.new("RGB", (400, 300), (10, 10, 10))) == ""


def test_a_half_empty_picture_is_never_shown_as_it_is() -> None:
    spec = _spec({"block": "lifestyle_image", "image_url": "https://shop.test/banner.jpg"})
    _, kept = prepared(
        spec, {"https://shop.test/banner.jpg": _banner("left")}, pool=[], products={}
    )
    (data,) = kept.values()
    shown = Image.open(io.BytesIO(data))
    # Cropped to the half with the subject in it: no black rectangle beside it.
    assert shown.size[0] <= shown.size[1] * 1.1
    assert image_guard.plain_side(shown) == ""


def test_a_hero_sets_its_words_on_the_empty_part_of_its_picture() -> None:
    spec = _spec(
        {
            "block": "hero_overlay",
            "image_url": "https://shop.test/banner.jpg",
            "headline": "Hello",
            "align": "bottom",
        }
    )
    prepared(spec, {"https://shop.test/banner.jpg": _banner("top")}, pool=[], products={})
    assert spec.sections[1].align == "top"  # type: ignore[union-attr]
