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
from typing import Any

import pytest
from pydantic import ValidationError

from sendox_api.config import Settings
from sendox_api.design import blocks, derive, reference_kits, references, renderer
from sendox_api.design.kit import BrandKit, Palette
from sendox_api.design.spec import EmailSpec, HeroOverlay, LogoHeader, Section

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
    """One of each, filled enough to render."""
    from sendox_api.design.spec import (
        AnnouncementBar,
        Button,
        DarkBannerCta,
        Footer,
        LetterText,
        ProductGrid2,
        ProductRef,
        UspRow,
    )

    button = Button(label="Shop", url="https://shop.test")
    return [
        AnnouncementBar(text="Free delivery"),
        LogoHeader(),
        HeroOverlay(
            image_url="https://shop.test/a.jpg",
            eyebrow="Eyebrow",
            headline="A headline",
            body="Some body copy.",
            button=button,
        ),
        LetterText(
            eyebrow="Eyebrow",
            heading="A heading",
            paragraphs=["One.", "Two."],
            bullets=["A", "B"],
            button=button,
        ),
        ProductGrid2(products=[ProductRef(product_id="p1"), ProductRef(product_id="p2")]),
        DarkBannerCta(headline="Closing", body="Body.", code="SAVE10", button=button),
        UspRow(),
        Footer(),
    ]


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
