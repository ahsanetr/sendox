"""Titles as cards say them, the bounded look, and products as a grid."""

from __future__ import annotations

from sendox_api.design import composer, look, reference_kits, renderer, titles
from sendox_api.design.plan import DesignPlan
from sendox_api.design.spec import (
    EmailSpec,
    GroupedProductGrid,
    Look,
    ProductCardStack,
    ProductGroup,
    ProductRef,
)

KIT = reference_kits.LOUVERA


# ---------------------------------------------------------------- titles


def test_a_title_typed_in_capitals_is_set_in_ordinary_case() -> None:
    assert titles.display("LUXE SATEEN SHEET SET") == "Luxe Sateen Sheet Set"
    # A language that does not capitalise every word is not made to.
    assert titles.display("PUTETREKK I BAMBUS", english=False) == "Putetrekk i bambus"
    # Short capitals and sizes are not shouting.
    assert titles.display("BAMBOO DUVET XL 2PK") == "Bamboo Duvet XL 2PK"


def test_a_name_inside_an_ordinary_title_is_left_as_typed() -> None:
    assert titles.display("Pillowcase, OEKO-TEX certified") == "Pillowcase, OEKO-TEX certified"


def test_a_title_does_not_say_its_own_name_twice() -> None:
    assert titles.display("Sheet Set Sheet Set - White") == "Sheet Set - White"
    assert titles.display("Candle - Default Title") == "Candle"


def test_cards_under_a_heading_do_not_each_repeat_the_category() -> None:
    names = ["Putetrekk i bambus - Hvit", "Putetrekk i bambus - Grå", "Putetrekk i bambus - Sand"]
    assert titles.for_cards(names, heading="Putetrekk", english=False) == ["Hvit", "Grå", "Sand"]


def test_cards_with_nothing_over_them_keep_the_word_that_names_them() -> None:
    names = ["Putetrekk i bambus - Hvit", "Putetrekk i bambus - Grå", "Putetrekk i bambus - Sand"]
    assert titles.for_cards(names, english=False) == names
    # Two products are not a pattern.
    assert titles.for_cards(names[:2], heading="Putetrekk", english=False) == names[:2]


def test_titles_with_nothing_in_common_are_left_alone() -> None:
    names = ["Linen duvet cover", "Wool throw", "Cotton towel"]
    assert titles.for_cards(names, heading="New in") == names


# ------------------------------------------------------------------ look


def test_a_look_moves_type_one_step_and_never_past_its_limits() -> None:
    large = look.kit_for(KIT, Look(type_scale="large"))
    small = look.kit_for(KIT, Look(type_scale="small"))
    size = lambda kit: float(kit.type.hero_size.removesuffix("px"))  # noqa: E731
    assert size(small) < size(KIT) < size(large)
    low, high = look.HERO_LIMITS
    assert low <= size(small) and size(large) <= high
    # Regular is the brand's own kit, untouched.
    assert look.kit_for(KIT, Look()) is KIT


def test_density_moves_a_bands_rhythm_and_leaves_its_sides_alone() -> None:
    band = '<mj-section background-color="#fff" padding="56px 30px 8px" css-class="mob-pad">'
    compact = look.respaced(band, Look(density="compact"))
    airy = look.respaced(band, Look(density="airy"))
    assert 'padding="40px 30px 8px 30px"' in compact
    assert 'padding="67px 30px 8px 30px"' in airy
    assert look.respaced(band, Look()) == band


def test_density_cannot_close_a_band_up_or_open_a_hole() -> None:
    low, high = look.PADDING_LIMITS
    tight = look.respaced('<mj-section padding="18px 0">', Look(density="compact"))
    wide = look.respaced('<mj-section padding="70px 0">', Look(density="airy"))
    assert f'padding="{max(low, 13)}px 0 {max(low, 13)}px 0"' in tight
    assert f'padding="{high}px 0 {high}px 0"' in wide


# ------------------------------------------------------------------ grid


def _catalogue(count: int) -> dict[str, renderer.Product]:
    return {
        str(n): renderer.Product(
            title=f"Putetrekk {name}",
            url=f"https://shop.test/{n}",
            image_url=f"https://shop.test/{n}.jpg",
            price="299 kr",
        )
        for n, name in enumerate(["hvit", "sand", "blå", "grå", "rosa", "sort"][:count])
    }


def test_a_grid_is_two_across_on_a_phone_too() -> None:
    section = GroupedProductGrid(
        groups=[
            ProductGroup(
                heading="Velg farge", products=[ProductRef(product_id=str(n)) for n in range(4)]
            ),
            ProductGroup(heading="", products=[ProductRef(product_id="4")]),
        ],
        button_label="Kjøp",
        badge="-30 %",
    )
    markup = renderer.to_mjml(EmailSpec(title="t", sections=[section]), KIT, _catalogue(5))
    # Pairs held together, so a phone shows two cards and not one.
    assert markup.count("<mj-group>") == 3
    # The fifth card is half a row, not a row.
    assert markup.count('<mj-column width="50%"') == 5
    assert markup.count('<mj-column width="25%"') == 2
    # The badge is drawn on the photograph or not shown: never a label
    # floating over the card.
    assert markup.count("-30 %") == 0
    assert "Hvit" in markup and "Putetrekk hvit" not in markup.replace('alt="', "")


def test_a_badge_is_on_the_photograph_or_nowhere() -> None:
    section = GroupedProductGrid(
        groups=[
            ProductGroup(
                heading="Sale",
                products=[
                    ProductRef(product_id="0", image_url="https://cdn.test/a.jpg", badged=True),
                    ProductRef(product_id="1"),
                ],
            )
        ],
        badge="-30 %",
    )
    markup = renderer.to_mjml(EmailSpec(title="t", sections=[section]), KIT, _catalogue(2))
    assert "https://cdn.test/a.jpg" in markup
    assert markup.count("-30 %") == 0


def test_a_card_whose_photograph_is_missing_is_a_card_without_one() -> None:
    catalogue = _catalogue(2)
    catalogue["1"].image_url = None
    section = ProductCardStack(products=[ProductRef(product_id="0"), ProductRef(product_id="1")])
    markup = renderer.to_mjml(EmailSpec(title="t", sections=[section]), KIT, catalogue)
    assert markup.count('<mj-image css-class="product-img"') == 1
    assert 'src=""' not in markup
    assert "Putetrekk sand" in markup


def test_four_products_are_assembled_as_a_grid_whatever_held_them() -> None:
    names = [f"Putetrekk {n}" for n in ("hvit", "sand", "blå", "grå", "rosa")]
    ids = {name: str(index) for index, name in enumerate(names)}
    for block in composer.ROWS_OF_PRODUCTS:
        design = DesignPlan.model_validate(
            {
                "idea": "five pillowcases",
                "sections": [
                    {"block": "logo_header", "purpose": "who"},
                    {
                        "block": block,
                        "purpose": "the five",
                        "props": {"badge": "-30 %"},
                        "products": names,
                    },
                    {"block": "footer", "purpose": "sign off"},
                ],
            }
        )
        spec = composer.to_spec(design, {}, KIT, product_ids=ids)
        grid = spec.sections[1]
        assert grid.block == "grouped_product_grid", block
        assert [len(group.products) for group in grid.groups] == [4, 1]  # type: ignore[union-attr]
        assert grid.badge == "-30 %"  # type: ignore[union-attr]

    # Three are two and one, not three full-width cards on a phone.
    design.sections[1].products = names[:3]
    three = composer.to_spec(design, {}, KIT, product_ids=ids).sections[1]
    assert three.block == "grouped_product_grid"
    # Two are still two side by side.
    design.sections[1].products = names[:2]
    assert composer.to_spec(design, {}, KIT, product_ids=ids).sections[1].block == block


def test_every_band_carries_its_position_into_the_markup() -> None:
    spec = EmailSpec.model_validate(
        {
            "title": "t",
            "sections": [
                {"block": "logo_header"},
                {"block": "hero_text", "headline": "Hello"},
                {"block": "footer"},
            ],
        }
    )
    markup = renderer.to_mjml(spec, KIT, {})
    for index in (1, 2, 3):
        assert f"sx-{index}" in markup
