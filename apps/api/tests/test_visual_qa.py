"""QA in two layers: what is measured is repaired, and nothing passes open."""

from __future__ import annotations

import io
import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

from sendox_api.config import Settings
from sendox_api.design import blocks, checks, hero_art, reference_kits, renderer, review
from sendox_api.design.review import Shot
from sendox_api.design.spec import Button, EmailSpec, HeroArt, HeroOverlay, HeroText

KIT = reference_kits.LOUVERA


def spec() -> EmailSpec:
    return EmailSpec.model_validate(
        {
            "title": "t",
            "sections": [
                {"block": "logo_header"},
                {"block": "hero_text", "headline": "30 % på alle putetrekk"},
                {"block": "section_intro", "heading": "Velg farge", "surface": "soft"},
                {
                    "block": "grouped_product_grid",
                    "groups": [
                        {
                            "heading": "",
                            "products": [
                                {"product_id": "a", "image_url": "https://ours/a-tile.jpg"},
                                {"product_id": "b"},
                            ],
                        }
                    ],
                },
                {"block": "lifestyle_image", "image_url": "https://shop/room.jpg"},
                {"block": "closing_cta", "heading": "60 dagers åpent kjøp"},
                {"block": "footer"},
            ],
        }
    )


def shot(tmp_path: Path, width: int = 375, **measured: Any) -> Shot:
    path = tmp_path / f"{width}.png"
    page = Image.new("RGB", (width, 800), (250, 250, 250))
    for x in range(40, 160):  # something drawn where a real picture would be
        for y in range(100, 220):
            page.putpixel((x, y), ((x * 7) % 255, (y * 5) % 255, 90))
    page.save(path)
    base: dict[str, Any] = {
        "width": width,
        "path": str(path),
        "height": 3000,
        "overflow": 0,
        "wrapped_buttons": (),
        "gaps": (),
        "stretched": (),
    }
    return Shot(**{**base, **measured})


def picture(
    band: int, *, loaded: bool = True, box: list[int] | None = None, **more: Any
) -> dict[str, Any]:
    return {
        "alt": "a pillowcase",
        "band": band,
        "loaded": loaded,
        "natural": [640, 640],
        "shown": [160, 160],
        "box": box or [40, 100, 120, 120],
        "product": True,
        **more,
    }


# ------------------------------------------------------- layer one: measured


def test_a_clean_measurement_finds_nothing(tmp_path: Path) -> None:
    assert checks.find([shot(tmp_path, pictures=(picture(4),), first_product=900)], spec()) == []


def test_every_measured_defect_is_found_once_with_its_band(tmp_path: Path) -> None:
    found = checks.find(
        [
            shot(
                tmp_path,
                height=9000,
                overflow=14,
                wrapped=((4, "Se putetrekket"), (4, "Se putetrekket")),
                pictures=(
                    picture(4, loaded=False),
                    picture(5, box=[200, 400, 120, 120]),  # a flat region: an empty box
                    picture(4, natural=[100, 100], shown=[160, 160]),
                ),
                faint=({"text": "Velg farge", "ratio": 2.1, "band": 3},),
                gaps=((6, 300),),
                first_product=2400,
            )
        ],
        spec(),
    )
    assert sorted(issue.key for issue in found) == [
        "button_wrap:4",
        "contrast:3",
        "first_product:0",
        "gap:0",
        "image_blank:5",
        "image_broken:4",
        "image_upscaled:4",
        "overflow:0",
        "too_long:0",
    ]
    assert all(issue.status == "open" for issue in found)


def test_what_can_be_repaired_is_repaired_in_the_design(tmp_path: Path) -> None:
    email = spec()
    issues = checks.find(
        [
            shot(
                tmp_path,
                height=9000,
                overflow=14,
                wrapped=((4, "Se putetrekket"),),
                pictures=(picture(4, loaded=False), picture(5, box=[200, 400, 120, 120])),
                faint=({"text": "Velg farge", "ratio": 2.1, "band": 3},),
            )
        ],
        email,
    )
    done = checks.repair(email, issues)
    status = {issue.key: issue.status for issue in issues}

    # A button on two lines: every button a step tighter.
    assert email.look.tight_buttons and status["button_wrap:4"] == "fixed"
    # Faint type on a tinted band: the band goes back on the page.
    assert email.sections[2].surface == "page" and status["contrast:3"] == "fixed"  # type: ignore[union-attr]
    # Too long: one step tighter, never straight to the tightest.
    assert email.look.density == "compact" and status["too_long:0"] == "fixed"
    # A product picture that did not show: the stored copy is dropped first,
    # and a card with none left loses its picture rather than show a hole.
    first, second = email.sections[3].groups[0].products  # type: ignore[union-attr]
    assert first.image_url == "" and not first.image_missing
    assert second.image_missing
    # A band that is only a picture, and the picture is an empty box: left out.
    assert "lifestyle_image" not in [section.block for section in email.sections]
    # Nothing can be done about overflow from here, and it stays open.
    assert status["overflow:0"] == "open"
    assert len(done) >= 4


def test_a_repair_is_only_fixed_if_a_second_measurement_agrees(tmp_path: Path) -> None:
    email = spec()
    first = checks.find([shot(tmp_path, wrapped=((4, "Se putetrekket"),), overflow=9)], email)
    checks.repair(email, first)
    still = checks.find([shot(tmp_path, wrapped=((4, "Se putetrekket"),))], email)
    settled = {issue.key: issue for issue in checks.settle(first, still)}
    assert settled["button_wrap:4"].status == "open"
    assert "still measured" in settled["button_wrap:4"].note

    again = checks.find([shot(tmp_path, wrapped=((4, "Se putetrekket"),))], email)
    checks.repair(email, again)
    assert {i.key: i.status for i in checks.settle(again, [])} == {"button_wrap:4": "fixed"}


def test_the_critic_is_told_what_was_measured_and_what_became_of_it(tmp_path: Path) -> None:
    issues = checks.find([shot(tmp_path, overflow=9, wrapped=((4, "Se"),))], spec())
    checks.repair(spec(), issues)
    said = checks.as_block(issues)
    assert "`overflow:0` [open]" in said and "`button_wrap:4` [fixed]" in said
    assert "None." in checks.as_block([])


# ------------------------------------------------------- layer two: the look

ANSWER = """{
  "scores": {"hierarchy": 1, "spacing": 2, "hero": 2, "images": 2, "price": 2,
             "brand": 2, "cta": 2, "mobile": 2},
  "findings": [
    {"criterion": "hierarchy", "band": 6, "note": "band 6 repeats the hero",
     "fix": "rewrite", "field": "heading", "value": "Fri frakt og 60 dagers åpent kjøp"},
    {"criterion": "hierarchy", "band": 5, "note": "band 5 adds nothing", "fix": "drop_section"},
    {"criterion": "hierarchy", "band": 2, "note": "wants an animation", "fix": "animate",
     "why": "a moving hero"}
  ],
  "explained": [{"issue": "image_upscaled:4", "why": "small on purpose"}]
}"""


def test_the_look_returns_fixes_that_code_can_make() -> None:
    scores, findings = review.parse(ANSWER)
    assert scores["hierarchy"] == 1
    assert [finding.repair for finding in findings] == ["rewrite:6", "drop_section:5", ""]
    assert review.explanations(ANSWER) == {"image_upscaled:4": "small on purpose"}


def test_fixes_are_made_and_what_cannot_be_made_stays_open() -> None:
    email = spec()
    _, findings = review.parse(ANSWER)
    done = review.apply(email, findings, [])
    assert [finding.status for finding in findings] == ["fixed", "fixed", "open"]
    assert "lifestyle_image" not in [section.block for section in email.sections]
    closing = next(s for s in email.sections if s.block == "closing_cta")
    assert closing.heading == "Fri frakt og 60 dagers åpent kjøp"  # type: ignore[union-attr]
    assert len(done) == 2


def test_a_rewrite_cannot_bring_in_a_figure_or_touch_what_is_not_writing() -> None:
    email = spec()
    carrying = review.Finding(
        "cta", 1, "shorten", repair="rewrite:6", field="heading", value="Nå 64 % av"
    )
    not_words = review.Finding("cta", 1, "x", repair="rewrite:6", field="surface", value="dark")
    hero = review.Finding("hero", 1, "x", repair="drop_section:2")
    review.apply(
        email,
        [carrying, not_words, hero],
        [],
        unsourced=lambda text: ["64%"] if "64" in text else [],
    )
    assert [f.status for f in (carrying, not_words, hero)] == ["open", "open", "open"]
    assert email.sections[5].heading == "60 dagers åpent kjøp"  # type: ignore[union-attr]
    assert email.sections[1].block == "hero_text"


def test_a_step_is_only_ever_one_that_exists() -> None:
    email = spec()
    good = review.Finding("spacing", 1, "tighter", repair="set_density:0", value="compact")
    bad = review.Finding("spacing", 1, "tighter", repair="set_density:0", value="7px")
    review.apply(email, [good, bad], [])
    assert email.look.density == "compact"
    assert (good.status, bad.status) == ("fixed", "open")


def test_nothing_passes_with_anything_open() -> None:
    perfect = dict.fromkeys(review.RUBRIC, 2)
    one = review.Round(number=1, scores=perfect)
    assert one.passed

    one.issues = [checks.Issue("overflow", 0, 375, "9px wider than the screen")]
    assert not one.passed and one.open == ["overflow:0"]
    one.issues[0].status = "explained"
    assert one.passed

    one.findings = [review.Finding("cta", 1, "vague button")]
    assert not one.passed
    one.findings[0].status = "fixed"
    assert one.passed
    # A picture that did not load is not something a look can argue away.
    assert "image_broken" in checks.NEVER_EXPLAINED and "overflow" in checks.NEVER_EXPLAINED
    # And both layers are stored in the one shape a review keeps.
    assert [row["status"] for row in one.stored_findings()] == ["explained", "fixed"]


# ---------------------------------------------------------------- the hero


def _png(colour: tuple[int, int, int]) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (1200, 1280), colour).save(buffer, format="PNG")
    return buffer.getvalue()


_SHADE = re.compile(r"rgba\(\d+,\d+,\d+,([\d.]+)\) 0,")


def _shaded(html: str, behind: bytes) -> bytes:
    """What a browser would show behind the words: the picture under the shade asked for."""
    found = _SHADE.search(html)
    alpha = float(found.group(1)) if found else 0.0
    picture = Image.open(io.BytesIO(behind)).convert("RGB")
    wash = Image.new("RGB", picture.size, hero_art._rgb(KIT.colors.primary))
    buffer = io.BytesIO()
    Image.blend(picture, wash, alpha).save(buffer, format="PNG")
    return buffer.getvalue()


def _camera(
    behind: bytes, flipped: bytes | None = None, sizes: dict[float, float] | None = None
) -> Any:
    """A stand-in browser: a photograph behind the words, under whatever shade is asked for.

    `flipped` is what is behind them at the other end of the picture.
    """
    seen: list[tuple[str, float, bool]] = []

    def take(html: str) -> tuple[dict[str, Any], bytes, bytes]:
        found = _SHADE.search(html)
        split = "position:absolute;left:0;right:0" not in html
        other_end = "left:0;right:0;top:0" in html
        seen.append(
            ("split" if split else "overlay", float(found.group(1)) if found else 0.0, other_end)
        )
        size = 22.0 * (
            1.25 if "font-size:28px" in html else 1.12 if "font-size:25px" in html else 1.0
        )
        lines = [
            {
                "kind": "headline",
                "box": [60, 300, 480, 120],
                "size": 54,
                "color": "rgb(255, 255, 255)",
                "over": "ground" if split else "photo",
            },
            {
                "kind": "body",
                "box": [60, 440, 480, 60],
                "size": (sizes or {}).get(size, size),
                "color": "rgb(255, 255, 255)",
                "over": "ground" if split else "photo",
            },
        ]
        picture = flipped if other_end and flipped is not None else behind
        return (
            {"height": 640, "type": lines, "photo": True},
            _png((90, 90, 90)),
            _shaded(html, picture),
        )

    take.seen = seen  # type: ignore[attr-defined]
    return take


def _hero(**more: Any) -> HeroOverlay:
    return HeroOverlay(
        image_url="https://shop.test/room.jpg",
        eyebrow="Kun i helgen",
        headline="30 % på alle putetrekk",
        body="Seks rolige farger.",
        button=Button(label="Velg din farge", url="https://shop.test/putetrekk"),
        badge="-30 %",
        **more,
    )


def test_the_hero_is_composed_from_the_brand_kit_and_nothing_else() -> None:
    html = hero_art.page(_hero(), KIT, photo="https://shop.test/room.jpg", layout="overlay")
    for value in (
        KIT.colors.primary,
        KIT.colors.sale,
        KIT.type.family,
        "https://shop.test/room.jpg",
    ):
        assert value in html
    for words in (
        "Kun i helgen",
        "30 % på alle putetrekk",
        "Seks rolige farger.",
        "Velg din farge",
        "-30 %",
    ):
        assert words in html
    assert 'data-type="headline"' in html and 'data-type="button"' in html


def test_the_shade_is_only_as_dark_as_the_words_need() -> None:
    """A photograph that is already dark gets none; a lighter one gets the lightest that reads."""
    dark = _camera(_png((30, 30, 30)))
    drawn = hero_art.draw(Settings(env="test"), _hero(), KIT, photograph=dark)
    assert dark.seen == [("overlay", 0.0, False)]
    assert drawn.art.layout == "overlay" and drawn.art.contrast >= hero_art.MIN_CONTRAST

    grey = _camera(_png((140, 140, 140)))
    drawn = hero_art.draw(Settings(env="test"), _hero(), KIT, photograph=grey)
    assert drawn.art.layout == "overlay" and drawn.art.contrast >= hero_art.MIN_CONTRAST
    # Photographed bare, then drawn once with the shade worked out from it.
    assert [shot[0] for shot in grey.seen] == ["overlay", "overlay"]
    shade = grey.seen[-1][1]
    assert 0 < shade <= hero_art.MAX_SHADE
    # And no darker than that: a step lighter would not have read.
    lighter = _shaded(f"rgba(0,0,0,{round(shade - hero_art.SHADE_STEP, 2)}) 0,", _png((140,) * 3))
    line = [{"over": "photo", "box": [60, 300, 480, 120], "color": "rgb(255, 255, 255)"}]
    assert hero_art.lowest_contrast(lighter, line) < hero_art.MIN_CONTRAST * hero_art.MARGIN


def test_words_that_would_need_a_heavy_shade_come_off_the_photograph() -> None:
    camera = _camera(_png((245, 245, 245)))  # bright behind the words at both ends
    drawn = hero_art.draw(Settings(env="test"), _hero(), KIT, photograph=camera)
    assert drawn.art.layout == "split"
    assert drawn.art.contrast >= hero_art.MIN_CONTRAST
    # Never drawn under a heavy shade to find out: both ends bare, then beside it.
    assert camera.seen == [("overlay", 0.0, False), ("overlay", 0.0, True), ("split", 0.0, False)]


def test_a_hero_too_small_for_a_phone_is_drawn_larger() -> None:
    pages: list[str] = []

    def take(html: str) -> tuple[dict[str, Any], bytes, bytes]:
        pages.append(html)
        # Too small the first time it is drawn, big enough the second.
        body = 18.0 if len(pages) == 1 else 22.0
        lines = [
            {
                "kind": "body",
                "box": [60, 440, 480, 60],
                "size": body,
                "color": "rgb(255, 255, 255)",
                "over": "photo",
            },
        ]
        return {"height": 640, "type": lines, "photo": True}, _png((9, 9, 9)), _png((20, 20, 20))

    drawn = hero_art.draw(Settings(env="test"), _hero(), KIT, photograph=take)
    assert len(pages) == 2
    assert drawn.art.smallest_on_phone >= hero_art.MIN_ON_PHONE["body"]


def test_a_hero_whose_photograph_did_not_load_is_not_kept() -> None:
    def take(html: str) -> tuple[dict[str, Any], bytes, bytes]:
        return {"height": 640, "type": [], "photo": False}, _png((0, 0, 0)), _png((0, 0, 0))

    with pytest.raises(RuntimeError):
        hero_art.draw(Settings(env="test"), _hero(), KIT, photograph=take)


def test_a_drawn_hero_is_a_linked_picture_that_still_says_its_words() -> None:
    hero = _hero(art=HeroArt(url="https://ours.test/assets/abc-hero.jpg", height=640))
    markup = blocks.render_section(hero, KIT, [])
    assert 'src="https://ours.test/assets/abc-hero.jpg"' in markup
    assert 'href="https://shop.test/putetrekk"' in markup
    assert "Kun i helgen — 30 % på alle putetrekk — Seks rolige farger. — Velg din farge" in markup
    assert "mj-hero" not in markup
    # And type on colour, drawn, is the same.
    typed = HeroText(headline="Hello", art=HeroArt(url="https://ours.test/assets/x-hero.png"))
    assert "x-hero.png" in blocks.render_section(typed, KIT, [])
    # Without the picture, the hero is still an email's hero.
    assert "mj-hero" in renderer.to_mjml(EmailSpec(title="t", sections=[_hero()]), KIT, {})


# ------------------------------------------------- words on a busy picture


def _striped(dark: int, light: int) -> bytes:
    """What is behind the words: stripes, as wide apart as the two shades."""
    image = Image.new("RGB", (120, 128), (dark, dark, dark))
    for x in range(0, 120, 8):
        image.paste((light, light, light), (x, 0, x + 4, 128))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def test_words_that_read_but_sit_on_stripes_get_a_shade_that_calms_them() -> None:
    """Every pixel clears the contrast bar and the line still sits on a pattern."""
    stripes = _striped(10, 45)
    assert hero_art.lowest_contrast(stripes, [{"over": "photo", "box": [0, 0, 60, 64]}]) >= 4.5
    assert hero_art.busiest(stripes, [{"over": "photo", "box": [0, 0, 60, 64]}]) > hero_art.MAX_BUSY
    camera = _camera(stripes)
    drawn = hero_art.draw(Settings(env="test"), _hero(), KIT, photograph=camera)
    assert [shot[0] for shot in camera.seen] == ["overlay", "overlay"]
    assert 0 < camera.seen[-1][1] <= hero_art.MAX_SHADE
    assert drawn.art.layout == "overlay" and drawn.art.busy <= hero_art.MAX_BUSY


def test_the_other_end_of_the_photograph_is_tried_before_the_words_come_off() -> None:
    camera = _camera(_striped(10, 250), flipped=_png((25, 25, 25)))
    drawn = hero_art.draw(Settings(env="test"), _hero(), KIT, photograph=camera)
    assert camera.seen == [("overlay", 0.0, False), ("overlay", 0.0, True)]
    assert drawn.art.layout == "overlay"
    # Busy at both ends: the words are set beside the picture.
    nowhere = _camera(_striped(10, 250))
    assert hero_art.draw(Settings(env="test"), _hero(), KIT, photograph=nowhere).art.layout == (
        "split"
    )
    assert len(nowhere.seen) == 3


def test_qa_moves_a_drawn_heros_words_off_a_busy_photograph(tmp_path: Path) -> None:
    built = EmailSpec.model_validate(
        {
            "title": "t",
            "sections": [
                {"block": "logo_header"},
                _hero(
                    art=HeroArt(url="https://ours.test/a-hero.jpg", layout="overlay", busy=2.4)
                ).model_dump(),
                {"block": "footer"},
            ],
        }
    )
    issues = checks.find([shot(tmp_path)], built)
    assert [issue.code for issue in issues] == ["text_on_busy"]
    assert "text_on_busy" in checks.NEVER_EXPLAINED
    done = checks.repair(built, issues)
    hero = built.sections[1]
    assert hero.composition == "split" and hero.art is None  # type: ignore[union-attr]
    assert issues[0].status == "fixed" and done


def test_the_look_can_set_what_a_phone_shows_first_and_swap_a_products_photograph() -> None:
    built = EmailSpec.model_validate(
        {
            "title": "t",
            "sections": [
                {"block": "logo_header"},
                {"block": "hero_text", "headline": "Hello"},
                {
                    "block": "product_feature",
                    "product": {"product_id": "7"},
                    "image_side": "right",
                },
                {"block": "footer"},
            ],
        }
    )
    pool = [
        SimpleNamespace(url="https://shop.test/7-a.jpg", product_id="7", name="a"),
        SimpleNamespace(url="https://shop.test/7-b.jpg", product_id="7", name="b"),
    ]
    findings = [
        review.Finding("mobile", 1, "words first reads better", "set_mobile_order:3", value="text"),
        review.Finding("images", 1, "a near-twin of the band above", "swap_image:3"),
    ]
    done = review.apply(built, findings, pool)
    feature = built.sections[2]
    assert feature.mobile_order == "text"  # type: ignore[union-attr]
    assert feature.product.photo == "https://shop.test/7-b.jpg"  # type: ignore[union-attr]
    assert [finding.status for finding in findings] == ["fixed", "fixed"] and len(done) == 2


def test_a_hero_set_in_type_is_given_the_brands_photograph_when_it_has_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from sendox_api.services import designer

    monkeypatch.setattr(designer.assets, "shot_of", lambda row: row.shot)

    def row(name: str, shot: str, width: int = 1600) -> Any:
        return SimpleNamespace(
            url=f"https://shop.test/{name}.jpg",
            name=name,
            shot=shot,
            width=width,
            orientation="landscape",
        )

    def typed() -> EmailSpec:
        return EmailSpec.model_validate(
            {
                "title": "t",
                "sections": [
                    {"block": "logo_header"},
                    {"block": "hero_text", "headline": "Finn din farge", "eyebrow": "Guide"},
                    {"block": "footer"},
                ],
            }
        )

    built = typed()
    notes = designer._hero_takes_a_photograph(
        built, [row("pack", "product"), row("small", "scene", 500), row("room", "scene")]
    )
    hero = built.sections[1]
    assert hero.block == "hero_overlay" and notes
    assert hero.image_url.endswith("room.jpg") and hero.headline == "Finn din farge"  # type: ignore[union-attr]
    # No scene to use: type on colour is the honest hero.
    bare = typed()
    assert designer._hero_takes_a_photograph(bare, [row("pack", "product")]) == []
    assert bare.sections[1].block == "hero_text"
