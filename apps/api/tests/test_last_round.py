"""The last design round: names, colour families, fine print, grids and crops."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from PIL import Image

from sendox_api.design import blocks, framing, reference_kits, titles
from sendox_api.design.spec import (
    EmailSpec,
    FinePrint,
    Footer,
    GroupedProductGrid,
    HeroText,
    LogoHeader,
    ProductGroup,
    ProductRef,
)
from sendox_api.models import Product
from sendox_api.services import catalogue, designer, image_guard


def _row(title: str, **kwargs: Any) -> Product:
    return Product(
        tenant_id=None,
        shopify_product_id=title,
        title=title,
        variants=[],
        options={},
        **kwargs,
    )


def test_a_card_drops_what_every_card_says_at_both_ends() -> None:
    """`Putetrekk hvit - Dobbel` beside its siblings is "Hvit"."""
    names = titles.for_cards(
        ["Putetrekk hvit - Dobbel", "Putetrekk beige - Dobbel", "Putetrekk dyp grå - Dobbel"],
        heading="Velg fargen",
        english=False,
    )

    assert names == ["Hvit", "Beige", "Dyp grå"]


def test_a_colour_in_the_middle_of_a_title_still_makes_a_family() -> None:
    """Bosant's pillowcases end alike and differ before the dash."""
    rows = [
        _row("Putetrekk hvit - Dobbel"),
        _row("Putetrekk dyp grå - Dobbel"),
        _row("Putetrekk Morell - Dobbel"),
        _row("Tencel Blend Putetrekk siv - Dobbel"),
        _row("Tencel Blend Putetrekk sky - Dobbel"),
        _row("Heim Ullpledd Kastanje - brun/beige"),
        _row("Tencel Blend Laken - Sanddyne - lys brun"),
        _row("Tencel Blend Sengesett - Sanddyne - lys brun"),
    ]

    catalogue.assign_families(rows)

    assert [row.family_variant for row in rows[:3]] == ["hvit", "dyp grå", "Morell"]
    assert len({row.family_key for row in rows[:3]}) == 1
    assert rows[3].family_key == rows[4].family_key != rows[0].family_key
    assert rows[3].family_variant == "siv"
    assert [row.family_key for row in rows[5:]] == [None, None, None]


def _email(*sections: Any) -> EmailSpec:
    return EmailSpec(title="t", sections=[LogoHeader(), *sections, Footer()])


def test_an_offers_conditions_are_moved_to_the_end() -> None:
    spec = _email(
        HeroText(headline="30 % på putetrekk"),
        FinePrint(text="Gjelder kun putetrekk."),
        GroupedProductGrid(
            groups=[ProductGroup(heading="a", products=[ProductRef(product_id="1")])]
        ),
    )

    notes = designer.fine_print_last(spec)

    assert notes
    assert [section.block for section in spec.sections][-2:] == ["fine_print", "footer"]
    assert designer.fine_print_last(spec) == []


def _cards(count: int) -> list[Any]:
    return [
        SimpleNamespace(
            title=f"p{index}",
            url="https://shop.example/p",
            image_url="https://shop.example/p.jpg",
            price="100 kr",
            compare_at="",
            swatches=[],
            colour_names=[],
            badged=False,
        )
        for index in range(count)
    ]


def _grid(*sizes: int) -> GroupedProductGrid:
    refs = iter(range(100))
    return GroupedProductGrid(
        groups=[
            ProductGroup(
                heading=f"g{size}",
                products=[ProductRef(product_id=str(next(refs))) for _ in range(size)],
            )
            for size in sizes
        ]
    )


def test_a_grid_holds_one_size_of_card() -> None:
    """Three across only when every group is threes; never a row of three
    small cards over rows of two large ones."""
    kit = reference_kits.BOSANT
    mixed = blocks.grouped_product_grid(_grid(3, 2), kit, _cards(5))
    threes = blocks.grouped_product_grid(_grid(3, 3), kit, _cards(6))

    assert "33.33%" not in mixed
    assert threes.count("33.33%") == 6


def test_a_window_is_moved_to_hold_a_head_whole() -> None:
    # Centred it would start at 0.3 and cut a head that spans 0.1 to 0.25.
    assert framing.window(0.4, 0.5, (0.1, 0.25)) == 0.1
    # Nothing to respect: the window sits on its centre.
    assert abs(framing.window(0.4, 0.5) - 0.3) < 1e-9
    # A head longer than the window is centred in it rather than cut at one end.
    assert abs(framing.window(0.2, 0.9, (0.2, 0.6)) - 0.3) < 1e-9


def test_a_crop_keeps_the_face_a_centred_one_would_cut() -> None:
    """A tall portrait with the head at the very top, made square."""
    image = Image.new("RGB", (400, 1000), "white")
    marks = framing.marks_from({"focus": [0.5, 0.5], "heads": [0.3, 0.02, 0.7, 0.2]})

    box = image_guard.cropped(image, 1.0, marks).getbbox()
    kept = image_guard.cropped(image, 1.0, marks)

    assert box is not None and kept.size == (400, 400)
    # The window starts at or above the top of the head, room included.
    start = framing.window(0.4, 0.5, marks.along(1)[1]) if marks else 1.0
    assert start <= 0.02


def test_a_hero_photograph_is_placed_around_its_subject() -> None:
    marks = framing.Marks(focus=(0.5, 0.2), heads=(0.4, 0.05, 0.6, 0.25))

    # A 2:3 portrait in a 600 by 260 box shows a narrow band of its height.
    placed = framing.position(marks, 1.5, 600, 260)

    assert placed.startswith("object-position:50% ")
    assert float(placed.rsplit(" ", 1)[1].rstrip("%")) < 20
    assert framing.position(None, 1.5, 600, 260) == ""
