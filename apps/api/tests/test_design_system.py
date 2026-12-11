"""The block-based design system (plan phases 1 to 3).

The test that matters most here is `test_no_block_emits_a_colour_of_its_own`.
Everything else in this system is replaceable; that rule is the system. The
moment one block hard-codes a hue, a second brand needs a second block, and
the library stops being able to lay out anybody's email but the one it was
written for.

It is tested behaviourally rather than by reading the source. Grepping for
hex literals would pass a block that built `"#" + "1f3a2e"`, and would fail
on a comment. Rendering with a kit whose every colour is a distinctive
sentinel and then looking for anything else in the output cannot be fooled
either way.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import ValidationError

from sendox_api.config import Settings
from sendox_api.design import blocks, derive, reference_kits, references, renderer
from sendox_api.design.kit import BrandKit, Palette
from sendox_api.design.spec import Button, EmailSpec, HeroText, LogoHeader, Section

HEX = re.compile(r"#[0-9a-fA-F]{6}\b")


def sentinel_kit() -> BrandKit:
    """A kit whose colours are unmistakable and unlike each other."""
    palette = Palette(
        primary="#010101",
        on_primary="#020202",
        on_primary_muted="#030303",
        on_primary_faint="#040404",
        text="#050505",
        body="#060606",
        muted="#070707",
        faint="#080808",
        bg="#090909",
        canvas="#0a0a0a",
        tile="#0b0b0b",
        sale="#0c0c0c",
        was="#0d0d0d",
        swatch_border="#0e0e0e",
        button_bg="#0f0f0f",
        button_text="#101010",
    )
    kit = reference_kits.LOUVERA.model_copy(deep=True)
    kit.colors = palette
    return kit


def every_block() -> list[Section]:
    """One of every block, filled enough to render.

    Built from the renderer registry rather than hand-listed, so a block
    added without a fixture here fails loudly instead of quietly escaping
    the colour rule — which is the only way a hard-coded hue gets in.
    """
    from sendox_api.design import spec as m

    button = m.Button(label="Shop", url="https://shop.test")
    ref = m.ProductRef(product_id="p1")
    sections: list[Section] = [
        m.AnnouncementBar(text="Free delivery"),
        m.LogoHeader(),
        m.HeroOverlay(
            image_url="https://shop.test/a.jpg",
            eyebrow="Eyebrow",
            headline="A headline",
            body="Some body copy.",
            button=button,
        ),
        m.OfferRecap(eyebrow="20% off", detail="Across the range"),
        m.SectionIntro(eyebrow="Eyebrow", heading="A heading", body="Words."),
        m.LetterText(
            eyebrow="Eyebrow",
            heading="A heading",
            paragraphs=["One.", "Two."],
            bullets=["A", "B"],
            button=button,
        ),
        m.ProductGrid2(products=[ref, m.ProductRef(product_id="p2")], joiner="+"),
        m.ProductGrid3(products=[ref, m.ProductRef(product_id="p2")]),
        m.ProductFeature(product=ref, heading="A product", body="Words.", image_side="right"),
        m.ProductCardStack(products=[ref], badge="-40%"),
        m.GroupedProductGrid(
            groups=[m.ProductGroup(heading="Black", products=[ref, m.ProductRef(product_id="p2")])]
        ),
        m.SwatchStrip(heading="Ten colours", body="Same softness.", product=ref),
        m.LifestyleImage(image_url="https://shop.test/l.jpg", alt="A room"),
        m.HeroText(eyebrow="New", headline="Meet the range", body="Out now", button=button),
        m.PhotoPanel(
            image_url="https://shop.test/p.jpg",
            eyebrow="Some are",
            heading="Deep grey",
            body="Calm.",
            button=button,
        ),
        m.FeatureTiles(
            heading="In the box", titles=["5 pucks", "Cool mint"], details=["Per unit", ""]
        ),
        m.ImageRow(
            images=[
                m.Picture(image_url="https://shop.test/a.jpg"),
                m.Picture(image_url="https://shop.test/b.jpg"),
            ]
        ),
        m.NumberedSteps(heading="How", steps=["One", "Two", "Three"], style="list"),
        m.NumberedSteps(heading="How", steps=["One", "Two", "Three"], style="band"),
        m.CodeBox(label="Your code", code="SAVE10"),
        m.CodeBox(label="Your code", code="SAVE10", on_dark=True),
        m.ClosingCta(heading="Last chance", body="Ends Sunday.", code="SAVE10", button=button),
        m.DarkBannerCta(headline="Closing", body="Body.", code="SAVE10", button=button),
        m.FinePrint(text="Excludes sale items."),
        m.UspRow(),
        m.IconUspRow(),
        m.IconUspRow(on_dark=True),
        m.RatingRow(eyebrow="Loved", word_for_reviews="reviews"),
        m.Footer(),
    ]

    covered = {s.block for s in sections}
    missing = set(blocks.RENDERERS) - covered
    assert not missing, f"no colour-rule fixture for: {sorted(missing)}"
    return sections


def resolved() -> list[Any]:
    return [
        renderer.Product(
            title="A product",
            url="https://shop.test/p",
            image_url="https://shop.test/p.jpg",
            price="10 kr",
            compare_at="20 kr",
            swatches=[("#ffffff", "https://shop.test/p?c=white")],
        )
        for _ in range(2)
    ]


# ------------------------------------------------------- the rule itself


def test_no_block_emits_a_colour_of_its_own() -> None:
    """Every colour in the output must have come from the kit.

    This is the whole premise: Louvera sans-and-green and Bosant serif-and-
    charcoal are the same code reading different data. A stray hex here is a
    brand that cannot be rendered correctly, and it will be discovered by a
    merchant rather than by us.
    """
    kit = sentinel_kit()
    allowed = set(kit.colors.model_dump().values())

    for section in every_block():
        markup = blocks.render_section(section, kit, resolved())
        found = {m.group(0).lower() for m in HEX.finditer(markup)}
        # The white swatch in the fixture is product data, not block styling.
        stray = found - {c.lower() for c in allowed} - {"#ffffff"}
        assert not stray, f"{section.block} hard-codes {sorted(stray)}"


def test_the_head_takes_its_colours_from_the_kit_too() -> None:
    """The document head carries the type scale and the canvas, so a literal
    there is as damaging as one in a block."""
    kit = sentinel_kit()
    spec = EmailSpec(title="t", preview="p", sections=[LogoHeader()])
    markup = renderer.head(spec, kit) + renderer.to_mjml(spec, kit, {})
    allowed = {c.lower() for c in kit.colors.model_dump().values()}
    stray = {m.group(0).lower() for m in HEX.finditer(markup)} - allowed
    assert not stray, f"the head hard-codes {sorted(stray)}"


# -------------------------------------------------- the spec and renderers


def test_every_block_in_the_spec_has_a_renderer() -> None:
    """A block that validates and then cannot render is a 500 at send time."""
    from sendox_api.design import spec as spec_module

    declared = {
        model.model_fields["block"].default
        for model in spec_module.Section.__origin__.__args__  # type: ignore[attr-defined]
    }
    assert declared == set(blocks.RENDERERS), (
        f"spec and renderers disagree: {declared ^ set(blocks.RENDERERS)}"
    )


def test_a_section_naming_an_unknown_block_is_refused() -> None:
    with pytest.raises(ValidationError):
        EmailSpec.model_validate(
            {"title": "t", "sections": [{"block": "carousel", "headline": "x"}]}
        )


def test_a_hero_without_a_headline_is_refused() -> None:
    """The retry loop feeds validation errors back to the model, so they have
    to name the field."""
    with pytest.raises(ValidationError) as raised:
        EmailSpec.model_validate(
            {
                "title": "t",
                "sections": [{"block": "hero_overlay", "image_url": "https://x.test/a.jpg"}],
            }
        )
    assert "headline" in str(raised.value)


def test_a_missing_product_drops_its_card_rather_than_the_email() -> None:
    """An email missing one card is recoverable; an exception at send is not."""
    kit = reference_kits.LOUVERA
    markup = renderer.to_mjml(references.LOUVERA_FARSDAG, kit, {})
    assert "<mjml>" in markup
    assert "BØLGESTEN" not in markup


def _ids_named_anywhere(section: Section) -> set[str]:
    """Every product id in a section, found without asking the renderer.

    Walking the dumped model rather than calling `renderer._refs` is the
    whole point: a test that asks the code under test what it should find
    cannot fail when that code finds nothing.
    """
    found: set[str] = set()

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            if "product_id" in node:
                found.add(node["product_id"])
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(section.model_dump())
    return found


def test_every_product_a_spec_names_reaches_its_block() -> None:
    """Including a grouped block, whose refs are nested one level deeper.

    `to_mjml` used to read `section.products` alone, so the grouped grid
    resolved nothing and rendered as an empty string — a whole section
    silently missing from the email, with every test still green.
    """
    for slug, spec in references.REFERENCES.items():
        named = {pid for section in spec.sections for pid in _ids_named_anywhere(section)}
        if not named:
            continue
        products = {
            pid: renderer.Product(
                title=f"Product {pid}",
                url=f"https://shop.test/{pid}",
                image_url="https://shop.test/p.jpg",
            )
            for pid in named
        }
        markup = renderer.to_mjml(spec, reference_kits.LOUVERA, products)
        for pid in named:
            # By its link: the name on a card may be shortened to the part
            # its neighbours do not share.
            assert f"https://shop.test/{pid}" in markup, f"{slug} dropped {pid}"


# ------------------------------------------------------------ the kit


def test_a_workspace_with_no_brand_knowledge_still_gets_a_usable_kit() -> None:
    """Most workspaces have nothing on file on day one."""
    kit = BrandKit(name="New brand")
    assert kit.colors.primary
    assert kit.type.stack.count(",") >= 1


def test_the_darkest_readable_colour_becomes_the_primary() -> None:
    """The crawler returns hexes with no idea which is furniture and which is
    accent, so the role is computed."""
    assert derive._primary(["#eeeeee", "#1f3a2e", "#8fc5c2"]) == "#1f3a2e"


def test_an_all_pale_palette_falls_back_rather_than_making_an_unreadable_band() -> None:
    """A pale footer with white small print is worse than a neutral one."""
    assert derive._primary(["#eeeeee", "#f5f3ee"]) == derive.FALLBACK_PRIMARY


def test_overrides_do_not_reset_the_colours_they_do_not_mention() -> None:
    """A shallow update would blank the other fourteen, invisibly."""
    kit = reference_kits.LOUVERA
    merged = derive.apply_overrides(kit, {"colors": {"sale": "#123456"}})
    assert merged.colors.sale == "#123456"
    assert merged.colors.primary == kit.colors.primary
    assert merged.colors.tile == kit.colors.tile


def test_swatch_lookup_ignores_case() -> None:
    assert reference_kits.LOUVERA.swatch("beige") == "#cdb9a0"
    assert reference_kits.LOUVERA.swatch("nonexistent") is None


def test_two_kits_produce_visibly_different_markup_from_one_spec() -> None:
    """The claim the system rests on, as an assertion."""
    spec = references.LOUVERA_FARSDAG
    one = renderer.to_mjml(spec, reference_kits.LOUVERA, {})
    two = renderer.to_mjml(spec, reference_kits.BOSANT, {})

    assert one != two
    assert reference_kits.LOUVERA.colors.primary in one
    assert reference_kits.LOUVERA.colors.primary not in two
    # Serif versus sans, and italic versus upright, both from data.
    assert "Playfair Display" in two and "Playfair Display" not in one
    assert 'font-style="italic"' in one
    assert 'font-style="italic"' not in two


# ----------------------------------------------------------- the render


@pytest.mark.asyncio
async def test_the_reference_spec_compiles_strictly_and_fits() -> None:
    """Strict validation is the reason to compile through MJML at all, and
    Gmail clips past ~102KB — which hides the unsubscribe link."""
    settings = Settings(env="test")
    try:
        out = await renderer.render(settings, references.LOUVERA_FARSDAG, reference_kits.LOUVERA)
    except Exception:  # noqa: BLE001 - the sidecar is not always running
        pytest.skip("MJML sidecar not reachable")

    assert out.errors == []
    assert not out.too_big
    assert "<html" in out.html.lower()


# -------------------------------------------- compiled output (needs the sidecar)


def _mjml_up(settings: Settings) -> bool:
    try:
        return httpx.get(f"{settings.mjml_url}/health", timeout=2).status_code == 200
    except httpx.HTTPError:
        return False


@pytest.mark.integration
@pytest.mark.parametrize("slug", sorted(references.REFERENCES))
def test_every_reference_compiles_under_strict_validation(slug: str, settings: Settings) -> None:
    """The floor for the whole library, and the reason it is worth the sidecar.

    `grouped_product_grid` set `background-color` on an `mj-image`, which MJML
    rejects outright. Nothing caught it, because a separate bug meant the
    block resolved no products and returned an empty string — so it was never
    compiled. Strict validation over every reference is what closes that gap:
    a block only this test exercises cannot stay broken.
    """
    import asyncio

    if not _mjml_up(settings):
        pytest.skip("MJML sidecar not running")

    spec = references.REFERENCES[slug]
    kit = reference_kits.BOSANT if slug.startswith("bosant") else reference_kits.LOUVERA
    products = {
        pid: renderer.Product(
            title=f"Product {pid}",
            url=f"https://shop.test/{pid}",
            image_url="https://shop.test/p.jpg",
            price="10 kr",
            compare_at="20 kr",
        )
        for section in spec.sections
        for pid in _ids_named_anywhere(section)
    }
    out = asyncio.run(renderer.render(settings, spec, kit, products))

    assert out.errors == [], slug
    assert out.html
    assert out.bytes < renderer.MAX_HTML_BYTES, f"{slug} is {out.bytes} bytes"


@pytest.mark.integration
def test_no_button_wraps_and_nothing_overflows_a_phone(settings: Settings, tmp_path) -> None:  # type: ignore[no-untyped-def]
    """Renders every reference and measures it in a real browser at 375px.

    Measuring is the point. The grids used to wrap `HANDLE NÅ` one letter per
    line, and nothing in a string assertion would have said so — the markup
    was valid, the email compiled, and it only fell apart once a layout
    engine gave a 50% column 167px to work with.
    """
    import asyncio
    import shutil
    import subprocess

    if not _mjml_up(settings):
        pytest.skip("MJML sidecar not running")
    web = Path(__file__).resolve().parents[2] / "web"
    if not shutil.which("node") or not (web / "node_modules" / "playwright").exists():
        pytest.skip("node with playwright not available")

    for slug, spec in references.REFERENCES.items():
        kit = reference_kits.BOSANT if slug.startswith("bosant") else reference_kits.LOUVERA
        products = {
            pid: renderer.Product(
                title="Ultramykt håndkle",
                url=f"https://shop.test/{pid}",
                image_url="https://shop.test/p.jpg",
                price="479 kr",
                compare_at="798 kr",
            )
            for section in spec.sections
            for pid in _ids_named_anywhere(section)
        }
        out = asyncio.run(renderer.render(settings, spec, kit, products))
        (tmp_path / f"{slug}.html").write_text(out.html)

    done = subprocess.run(
        ["node", "scripts/email-mobile-check.mjs", str(tmp_path)],
        cwd=web,
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert done.returncode == 0, done.stdout + done.stderr


# ------------------------------------------------- the guidelines screen


def test_a_colour_that_is_not_a_hex_is_refused() -> None:
    """These go straight into MJML attributes, where a typo is dropped in
    silence and an email goes out with a band missing its colour."""
    with pytest.raises(ValueError, match="not a hex colour"):
        Palette(primary="#12345")
    with pytest.raises(ValueError, match="not a hex colour"):
        derive.apply_overrides(reference_kits.LOUVERA, {"colors": {"sale": "red"}})


def test_a_colour_is_stored_in_one_spelling() -> None:
    """A colour picker hands back upper case and a person types three digits."""
    palette = Palette(primary="#ABC", sale="1F3A2E")
    assert palette.primary == "#aabbcc"
    assert palette.sale == "#1f3a2e"


def test_headings_share_the_body_family_until_a_brand_says_otherwise() -> None:
    """The markup for every existing kit must not change by this existing."""
    kit = reference_kits.LOUVERA
    assert kit.type.heading_stack is None
    assert "font-family" not in blocks._heading(kit, "Hello", kit.colors.text)


def test_a_heading_family_reaches_the_headings_and_the_head() -> None:
    kit = derive.apply_overrides(
        reference_kits.LOUVERA,
        {
            "type": {
                "heading_family": "Lora",
                "heading_fallback": "Georgia, serif",
                "heading_google_href": "https://fonts.googleapis.com/css2?family=Lora",
            }
        },
    )
    assert "Lora, Georgia, serif" in blocks._heading(kit, "Hello", kit.colors.text)
    head = renderer.head(references.LOUVERA_FARSDAG, kit)
    assert 'name="Lora"' in head and 'name="Inter"' in head
    # The body copy is still the body family.
    assert f'<mj-all font-family="{kit.type.stack}"' in head.replace("&#x27;", "'")


def test_forgetting_an_override_leaves_the_others_and_no_empty_group() -> None:
    overrides = {"colors": {"sale": "#123456", "tile": "#eeeeee"}, "announcement": "Hi"}
    derive._forget(overrides, "colors.sale")
    assert overrides == {"colors": {"tile": "#eeeeee"}, "announcement": "Hi"}
    derive._forget(overrides, "colors.tile")
    derive._forget(overrides, "announcement")
    derive._forget(overrides, "colors.never_set")
    assert overrides == {}


# ------------------------------------------------- bars follow the button


def test_a_brands_bars_take_its_buttons_colour_even_when_it_is_pale() -> None:
    """ColourPop: pink buttons, a pink announcement bar, and we gave it black bars."""
    assert derive._band_from_button("#ff849e") == "#ff849e"
    assert derive._band_from_button("#283455") == "#283455"


def test_a_pale_neutral_button_is_not_a_brand_colour() -> None:
    assert derive._band_from_button("#eeeeee") is None
    assert derive._band_from_button(None) is None


def test_the_quiet_surface_is_the_tint_used_most_not_the_palest() -> None:
    """The list is ordered by use; the palest may be one error message's wash."""
    colours = ["#1a1a1a", "#f5ede0", "#fee7e7"]

    assert derive._tile(colours, "#1a1a1a") == "#f5ede0"


# ----------------------------------------------------------------- surfaces


@pytest.mark.parametrize("surface", ["soft", "dark", "accent"])
def test_every_block_on_every_surface_still_takes_its_colours_from_the_kit(surface: str) -> None:
    """A band of colour is a role the kit answers, never a hex a block holds."""
    kit = sentinel_kit()
    allowed = {c.lower() for c in kit.colors.model_dump().values()} | {"#ffffff"}

    for section in every_block():
        if "surface" not in type(section).model_fields:
            continue
        placed = section.model_copy(update={"surface": surface})
        markup = blocks.render_section(placed, kit, resolved())
        stray = {m.group(0).lower() for m in HEX.finditer(markup)} - allowed
        assert not stray, f"{section.block} on {surface} hard-codes {sorted(stray)}"


def test_a_surface_changes_the_band_and_the_type_on_it() -> None:
    from sendox_api.design import spec as m

    kit = sentinel_kit()
    intro = m.SectionIntro(heading="Golden hour", body="For her.")

    page = blocks.render_section(intro, kit, [])
    soft = blocks.render_section(intro.model_copy(update={"surface": "soft"}), kit, [])
    dark = blocks.render_section(intro.model_copy(update={"surface": "dark"}), kit, [])

    assert f'background-color="{kit.colors.bg}"' in page
    assert f'background-color="{kit.colors.tile}"' in soft
    assert f'background-color="{kit.colors.primary}"' in dark
    # Light type on the dark band, or the heading is invisible.
    assert f'color="{kit.colors.on_primary}"' in dark
    assert f'color="{kit.colors.text}"' not in dark


def test_a_hero_with_no_photograph_keeps_its_button() -> None:
    """It used to fall back to a heading and a paragraph, and lose the ask."""
    from sendox_api.design import spec as m

    hero = m.HeroOverlay(
        image_url="",
        eyebrow="Black week",
        headline="Two colours.",
        button=m.Button(label="Find yours", url="https://shop.test/c"),
    )
    markup = blocks.render_section(hero, sentinel_kit(), [])

    assert "mj-hero" not in markup
    assert "Two colours." in markup and "Black week" in markup
    assert "Find yours" in markup and "https://shop.test/c" in markup


def test_four_pictures_are_a_two_by_two_and_stay_side_by_side() -> None:
    from sendox_api.design import spec as m

    row = m.ImageRow(images=[m.Picture(image_url=f"https://shop.test/{n}.jpg") for n in "abcd"])
    markup = blocks.render_section(row, sentinel_kit(), [])

    assert markup.count("<mj-section") == 2
    assert markup.count("<mj-group>") == 2, "ungrouped columns stack on a phone"
    assert markup.count("<mj-image") == 4

    # A picture with no address is left out, not drawn as a hole.
    holed = m.ImageRow(
        images=[m.Picture(image_url="https://shop.test/a.jpg"), m.Picture(image_url="")]
    )
    assert blocks.render_section(holed, sentinel_kit(), []).count("<mj-image") == 1


def test_a_full_footer_carries_the_shops_menu_socials_and_contact() -> None:
    from sendox_api.design import spec as m
    from sendox_api.design.kit import FooterLink

    kit = sentinel_kit().model_copy(
        update={
            "footer_nav": [
                FooterLink(label="Men", url="https://shop.test/men"),
                FooterLink(label="Women", url="https://shop.test/women"),
            ],
            "socials": [FooterLink(label="Instagram", url="https://instagram.com/shop")],
            "contact": "hello@shop.test",
        }
    )
    full = blocks.render_section(m.Footer(), kit, [])
    simple = blocks.render_section(m.Footer(style="simple"), kit, [])

    for words in ("Men", "Women", "Instagram", "hello@shop.test"):
        assert words in full
        assert words not in simple
    # And a brand whose site gave us none of it renders as it always did.
    bare = sentinel_kit()
    assert blocks.render_section(m.Footer(), bare, []) == blocks.render_section(
        m.Footer(style="simple"), bare, []
    )


def test_a_colour_strip_with_no_colours_is_not_drawn() -> None:
    """A heading promising a range over an empty band reads as a failed load."""
    from sendox_api.design import spec as m

    class OneColour:
        title, url, image_url, price, compare_at = "Mat", "", None, "979 kr", ""
        swatches: list[tuple[str, str]] = []  # noqa: RUF012
        colour_names: list[str] = []  # noqa: RUF012

    strip = m.SwatchStrip(heading="Every colour", product=m.ProductRef(product_id="p1"))
    assert blocks.render_section(strip, sentinel_kit(), [OneColour()]) == ""  # type: ignore[list-item]
    assert "Every colour" in blocks.render_section(strip, sentinel_kit(), resolved())


def test_words_that_cannot_be_read_on_a_photograph_are_set_beneath_it() -> None:
    """White type on a pale picture used to be reported in a warning and sent."""
    from sendox_api.design import spec as m
    from sendox_api.services import designer

    hero = m.HeroOverlay(
        image_url="https://shop.test/pale.jpg",
        eyebrow="The duvet cover sale",
        headline="Every way you sleep",
        button=m.Button(label="Shop", url="https://shop.test"),
    )
    spec = EmailSpec(title="t", sections=[LogoHeader(), hero, m.Footer()])
    designer._words_off_the_photograph(spec, [hero])

    assert [s.block for s in spec.sections] == [
        "logo_header",
        "lifestyle_image",
        "hero_text",
        "footer",
    ]
    photo, words = spec.sections[1], spec.sections[2]
    assert photo.image_url == "https://shop.test/pale.jpg"  # type: ignore[union-attr]
    assert words.headline == "Every way you sleep"  # type: ignore[union-attr]
    assert words.button is not None and words.surface == "page"  # type: ignore[union-attr]


# ------------------------------------------------------------- batch two


def test_tiles_say_what_this_email_needs_said_in_a_row_or_two_by_two() -> None:
    from sendox_api.design import spec as m

    tiles = m.FeatureTiles(
        titles=["Save 20%", "Your schedule", "Gifts", "Pause any time"],
        details=["On every order", "", "With your orders"],
        mark="number",
    )
    row = blocks.render_section(tiles, sentinel_kit(), [])
    grid = blocks.render_section(tiles.model_copy(update={"layout": "grid"}), sentinel_kit(), [])

    for words in ("Save 20%", "Pause any time", "On every order", "01", "04"):
        assert words in row and words in grid
    # Four in a row are a row at full width and one under another on a phone:
    # a quarter of 375 pixels breaks a word in half. Two by two stays grouped.
    assert row.count("<mj-group>") == 0 and grid.count("<mj-group>") == 2
    pair = blocks.render_section(
        tiles.model_copy(update={"titles": tiles.titles[:2]}), sentinel_kit(), []
    )
    assert pair.count("<mj-group>") == 1
    assert f'inner-background-color="{sentinel_kit().colors.tile}"' in grid
    # No mark asked for, none drawn.
    bare = blocks.render_section(tiles.model_copy(update={"mark": "none"}), sentinel_kit(), [])
    assert "01" not in bare


def test_a_photo_panel_is_a_message_beside_a_picture_and_nothing_without_one() -> None:
    from sendox_api.design import spec as m

    panel = m.PhotoPanel(
        image_url="https://shop.test/grey.jpg",
        heading="Some are deep grey.",
        button=m.Button(label="I am grey", url="https://shop.test/grey"),
        image_side="right",
    )
    markup = blocks.render_section(panel, sentinel_kit(), [])
    # The picture is written first, which is what a phone shows first, and
    # the row is laid out right to left so it sits on the right at full width.
    assert markup.index("grey.jpg") < markup.index("Some are deep grey.")
    assert 'direction="rtl"' in markup
    words_first = blocks.render_section(
        panel.model_copy(update={"mobile_order": "text"}), sentinel_kit(), []
    )
    assert words_first.index("Some are deep grey.") < words_first.index("grey.jpg")
    assert 'direction="rtl"' not in words_first
    left = blocks.render_section(
        panel.model_copy(update={"image_side": "left"}), sentinel_kit(), []
    )
    assert 'direction="rtl"' not in left
    assert "I am grey" in markup and "https://shop.test/grey" in markup
    assert (
        blocks.render_section(panel.model_copy(update={"image_url": ""}), sentinel_kit(), []) == ""
    )


def test_steps_as_cards_carry_a_number_and_a_name_each() -> None:
    from sendox_api.design import spec as m

    steps = m.NumberedSteps(
        steps=["A nutrient-rich gel.", "Long-lasting protection.", "A fragrance."],
        titles=["Cleanse", "Deodorize", "Elevate"],
        style="cards",
    )
    markup = blocks.render_section(steps, sentinel_kit(), [])
    for words in ("01", "03", "Cleanse", "Elevate", "Long-lasting protection."):
        assert words in markup
    assert markup.count(f'inner-background-color="{sentinel_kit().colors.tile}"') == 3


def test_a_grid_card_is_pressed_itself_and_carries_a_quiet_link_not_a_button() -> None:
    from sendox_api.design import spec as m

    grid = m.GroupedProductGrid(
        groups=[m.ProductGroup(heading="For him", products=[m.ProductRef(product_id="p1")])]
    )
    plain = blocks.render_section(grid, sentinel_kit(), resolved())
    asked = blocks.render_section(
        grid.model_copy(update={"button_label": "Pick me"}), sentinel_kit(), resolved()
    )
    assert "<mj-button" not in plain and "<mj-button" not in asked
    # The name and the photograph go to the product; the label is a link.
    assert "Pick me</a>" in asked and "Pick me" not in plain
    assert plain.count('href="') >= 2


@pytest.mark.parametrize("surface", ["dark", "accent"])
def test_a_card_on_a_coloured_band_is_never_pale_under_light_type(surface: str) -> None:
    """The first step cards on a dark surface were light words on a light card."""
    from sendox_api.design import spec as m

    kit = sentinel_kit()
    steps = m.NumberedSteps(steps=["One.", "Two."], titles=["A", "B"], style="cards")
    markup = blocks.render_section(steps.model_copy(update={"surface": surface}), kit, [])
    assert f'inner-background-color="{kit.colors.tile}"' not in markup


# ------------------------------------------------- the footer suits its logo


def _footer_of(**changes: object) -> str:
    from sendox_api.design import blocks
    from sendox_api.design.kit import BrandKit
    from sendox_api.design.spec import Footer

    brand = BrandKit(name="Bosant", site_url="https://shop.test").model_copy(update=changes)
    return blocks.render_section(Footer(), brand, [])


def test_a_logo_made_for_a_white_page_gets_a_pale_footer_not_a_white_box() -> None:
    """The dark band with the logo on a white plate in the middle of it read
    as a sticker. The footer changes colour; the logo is left alone."""
    from sendox_api.design.kit import BrandKit

    plain = BrandKit(name="Bosant", site_url="https://shop.test")
    footer = _footer_of(logo_url="https://cdn.test/logo.png")

    assert "container-background-color" not in footer
    assert f'background-color="{plain.colors.tile}"' in footer
    assert f'background-color="{plain.colors.primary}"' not in footer
    # And the small print is the colour that reads on a pale band.
    assert plain.colors.on_primary_faint not in footer


def test_a_logo_drawn_for_dark_keeps_the_dark_footer() -> None:
    from sendox_api.design.kit import BrandKit

    plain = BrandKit(name="Bosant", site_url="https://shop.test")
    footer = _footer_of(
        logo_url="https://cdn.test/logo.png", logo_on_dark_url="https://cdn.test/light.png"
    )

    assert "https://cdn.test/light.png" in footer and "https://cdn.test/logo.png" not in footer
    assert f'background-color="{plain.colors.primary}"' in footer


def test_a_workspaces_label_is_not_what_the_brand_is_called() -> None:
    from sendox_api.design import derive

    for label, name in (
        ("Bosant (real)", "Bosant"),
        ("Acme [staging]", "Acme"),
        ("Bosant", "Bosant"),
        ("Marks (and) Spencer", "Marks (and) Spencer"),
    ):
        assert derive._LABEL_NOTE.sub("", label).strip() == name


# --------------------------------------------- a button beside a photograph


def test_a_button_beside_a_photograph_stays_on_one_line() -> None:
    """ "SE ALLE PUTETREKK" in 13px capitals at 2px tracking is wider than
    half an email, and it wrapped."""
    from sendox_api.design import blocks
    from sendox_api.design.kit import BrandKit
    from sendox_api.design.spec import Button, PhotoPanel

    brand = BrandKit(name="Bosant", site_url="https://shop.test")
    label = "Se alle putetrekk"
    panel = PhotoPanel(
        image_url="https://cdn.test/bed.jpg",
        heading="Et nytt putetrekk",
        button=Button(label=label, url="https://shop.test/putetrekk"),
    )

    markup = blocks.render_section(panel, brand, [])

    assert "white-space:nowrap" in markup
    # Fitted: whatever it was set in, it is no wider than the column.
    padding, size, tracking, fits = blocks._fitted(brand.button, label, blocks.PANEL_BUTTON_ROOM)
    assert fits
    assert (
        blocks._label_width(
            label,
            size=blocks._px(size),
            spacing=blocks._px(tracking),
            side=blocks._px(padding.split()[-1]),
            upper=brand.button.uppercase,
        )
        <= blocks.PANEL_BUTTON_ROOM
    )
    assert 'padding="6px 0 0"' in markup


def test_a_widely_tracked_button_is_set_tighter_rather_than_wrapped() -> None:
    from sendox_api.design import blocks
    from sendox_api.design.kit import ButtonStyle

    loud = ButtonStyle(letter_spacing="4px", inner_padding="16px 32px")
    label = "Se alle putetrekk"
    assert blocks._label_width(label, size=13, spacing=4, side=32, upper=True) > 244

    padding, _size, tracking, fits = blocks._fitted(loud, label, 244)

    assert fits
    assert blocks._px(tracking) < 4
    # The height of the button is the brand's; only its width was the problem.
    assert padding.startswith("16px ")


def test_a_label_too_long_for_any_setting_is_left_to_wrap() -> None:
    from sendox_api.design import blocks
    from sendox_api.design.kit import BrandKit

    brand = BrandKit(name="Bosant", site_url="https://shop.test")
    *_, fits = blocks._fitted(brand.button, "Se alle putetrekkene i hele høstkolleksjonen", 244)
    assert not fits


def test_a_button_on_a_light_brand_band_has_a_label_that_reads() -> None:
    """A brand whose main colour is light sets its band's type dark, and the
    inverse button used to carry a dark label on that dark fill."""
    from sendox_api.design import spec as m
    from sendox_api.services.email_styling import contrast_ratio

    kit = sentinel_kit()
    light = kit.model_copy(
        update={
            "colors": kit.colors.model_copy(
                update={"primary": "#ff849e", "on_primary": "#111111", "text": "#000000"}
            )
        }
    )
    banner = m.DarkBannerCta(
        headline="Keep it colourful", button=m.Button(label="Find yours", url="https://s.test/")
    )
    dark = kit.model_copy(
        update={
            "colors": kit.colors.model_copy(
                update={"primary": "#1c1c1c", "on_primary": "#ffffff", "text": "#111111"}
            )
        }
    )
    for chosen in (dark, light):
        markup = blocks.render_section(banner, chosen, [])
        found = re.search(r'<mj-button[^>]* background-color="([^"]+)" color="([^"]+)"', markup)
        assert found is not None
        assert contrast_ratio(found.group(2), found.group(1)) >= 4.5, found.groups()


def test_a_label_too_long_for_its_card_is_a_link_not_a_broken_button() -> None:
    from sendox_api.design import spec as m

    kit = reference_kits.LOUVERA
    products = [
        renderer.Product(
            title="Hotellputetrekk",
            url="https://shop.test/1",
            image_url="https://shop.test/1.jpg",
            price="690 kr",
        )
    ]
    short = blocks.render_section(
        m.ProductFeature(product=m.ProductRef(product_id="1"), button_label="Se den"), kit, products
    )
    long = blocks.render_section(
        m.ProductFeature(
            product=m.ProductRef(product_id="1"), button_label="Se hotellputetrekket nå"
        ),
        kit,
        products,
    )
    assert "<mj-button" in short and "white-space:nowrap" in short
    assert "<mj-button" not in long and "Se hotellputetrekket nå</a>" in long


def test_a_button_label_the_site_cannot_be_read_in_is_replaced() -> None:
    from sendox_api.services.email_styling import contrast_ratio

    kit = reference_kits.LOUVERA
    pink = kit.model_copy(
        update={
            "colors": kit.colors.model_copy(
                update={"button_bg": "#ff849e", "button_text": "#ffffff"}
            )
        }
    )
    mended = renderer.readable(pink)
    assert mended.colors.button_bg == "#ff849e"
    assert contrast_ratio(mended.colors.button_text, "#ff849e") >= 4.5
    # A label that already reads is left exactly as the brand set it.
    assert renderer.readable(kit) is kit
    spec = EmailSpec(
        title="t",
        sections=[
            HeroText(
                headline="Hello", surface="page", button=Button(label="Go", url="https://s.test/")
            )
        ],
    )
    assert 'color="#ffffff"' not in renderer.to_mjml(spec, pink, {}).split("<mj-button", 1)[1][:400]
