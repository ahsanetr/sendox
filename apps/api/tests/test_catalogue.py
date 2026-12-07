"""Reading a shop's catalogue as a catalogue.

Three things a product list does not say by itself, and all three were missing
in a way that reached the email:

**What a thing used to cost.** The only record of a reduction was a sentence
glued to the front of the description. The renderer has had a `compare_at`
slot and a struck-through `was` colour since the block library was written and
nothing ever filled them, so no email this system rendered has shown a sale
price as a sale price.

**Which rows are one thing.** Eight colourways of one sheet set are eight rows
to Shopify and one product to a customer, and an email offered eight rows
showed the same pillowcase eight times.

**Where a group of products lives.** "All our sheets" wants the shop's sheets
page, and there was no table to find it in.

The fixtures are Shopify's own JSON shapes with product names of my own, not
copied from a shop.
"""

from typing import Any

from sendox_api.models import Collection, Product
from sendox_api.services import catalogue


def _raw(
    title: str = "Formsydd laken",
    *,
    options: list[dict[str, Any]] | None = None,
    variants: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """A product as `/products.json` serves it."""
    return {
        "id": 1,
        "title": title,
        "handle": "formsydd-laken",
        "options": options
        if options is not None
        else [{"name": "Farge", "values": ["Isblå", "Mokka"]}],
        "variants": variants
        if variants is not None
        else [
            {
                "id": 11,
                "title": "Isblå",
                "price": "499.00",
                "compare_at_price": "699.00",
                "option1": "Isblå",
                "available": True,
            },
            {
                "id": 12,
                "title": "Mokka",
                "price": "549.00",
                "compare_at_price": None,
                "option1": "Mokka",
                "available": True,
            },
        ],
    }


def _row(title: str, *, variants: list[dict[str, Any]] | None = None, **kwargs: Any) -> Product:
    return Product(
        tenant_id=None,
        shopify_product_id=kwargs.pop("pid", title),
        title=title,
        variants=variants or [],
        options=kwargs.pop("options", {}),
        **kwargs,
    )


# ------------------------------------------------------------- what it costs


def test_a_reduction_is_a_figure_and_not_a_sentence() -> None:
    """The failure this fixes: a block can strike through a number, and
    "On sale: 499.00 (was 699.00)." is prose."""
    variants = catalogue.read_variants(_raw())
    price, was, on_sale = catalogue.pricing(variants)

    assert (price, was, on_sale) == (499.0, 699.0, True)


def test_the_was_price_belongs_to_the_variant_whose_price_is_shown() -> None:
    """Pairing the cheapest price with the dearest compare-at would claim a
    saving nobody can buy."""
    variants = catalogue.read_variants(
        _raw(
            variants=[
                {"id": 1, "title": "S", "price": "100.00", "compare_at_price": "120.00"},
                {"id": 2, "title": "XL", "price": "300.00", "compare_at_price": "900.00"},
            ]
        )
    )
    price, was, _ = catalogue.pricing(variants)

    assert (price, was) == (100.0, 120.0)


def test_a_zero_compare_at_is_not_a_price_it_used_to_be() -> None:
    """Shopify writes 0 or null for "not reduced". Reading zero as a former
    price would strike through every price in the shop."""
    for empty in (None, "", "0", "0.00", 0):
        variants = catalogue.read_variants(
            _raw(variants=[{"id": 1, "price": "499.00", "compare_at_price": empty}])
        )
        _, was, on_sale = catalogue.pricing(variants)

        assert (was, on_sale) == (None, False), empty


def test_the_price_is_the_cheapest_variant_not_the_first() -> None:
    """A shop that lists its largest size first had its dearest price on the
    card and called it the product's."""
    variants = catalogue.read_variants(
        _raw(
            variants=[
                {"id": 1, "title": "King", "price": "899.00"},
                {"id": 2, "title": "Single", "price": "499.00"},
            ]
        )
    )

    assert catalogue.pricing(variants)[0] == 499.0


def test_a_product_with_no_priced_variant_has_no_price() -> None:
    assert catalogue.pricing([]) == (None, None, False)
    assert catalogue.pricing(catalogue.read_variants(_raw(variants=[{"id": 1}]))) == (
        None,
        None,
        False,
    )


def test_an_option_value_is_read_against_the_name_the_merchant_chose() -> None:
    variants = catalogue.read_variants(_raw())

    assert variants[0].options == {"Farge": "Isblå"}
    assert catalogue.read_options(_raw(), variants) == {"Farge": ["Isblå", "Mokka"]}


def test_options_can_be_rebuilt_from_the_variants_alone() -> None:
    """Some feeds name the options on the product and list the values only on
    the variants."""
    raw = _raw(options=[{"name": "Farge"}])
    variants = catalogue.read_variants(raw)

    assert catalogue.read_options(raw, variants) == {"Farge": ["Isblå", "Mokka"]}


def test_the_saving_is_a_fraction_or_nothing() -> None:
    reduced = _row("x", price=499.0, compare_at_price=699.0, on_sale=True)
    full = _row("y", price=499.0, on_sale=False)

    assert round(reduced.saving or 0, 3) == 0.286
    assert full.saving is None


# ---------------------------------------------------------- which rows are one


def test_colourways_of_one_thing_are_grouped() -> None:
    rows = [
        _row("Formsydd laken - Isblå"),
        _row("Formsydd laken - Mokka"),
        _row("Formsydd laken - Salvie"),
        _row("Ullteppe"),
    ]

    assigned = catalogue.assign_families(rows)

    assert assigned == 3
    assert {row.family_key for row in rows[:3]} == {"Formsydd laken"}
    assert [row.family_variant for row in rows[:3]] == ["Isblå", "Mokka", "Salvie"]
    assert rows[3].family_key is None, "a product with no siblings is in no family"


def test_the_colour_option_names_the_variant_where_the_shop_has_one() -> None:
    """The title says "Isblå" and so does the shop's Farge option; the option
    is the one that is structured, so it wins."""
    rows = [
        _row(
            "Formsydd laken - Isblaa",
            variants=[{"id": 1, "options": {"Farge": "Isblå"}}],
            options={"Farge": ["Isblå"]},
        ),
        _row(
            "Formsydd laken - Mokka",
            variants=[{"id": 2, "options": {"Farge": "Mokka"}}],
            options={"Farge": ["Mokka"]},
        ),
    ]

    catalogue.assign_families(rows, "nb")

    assert [row.family_variant for row in rows] == ["Isblå", "Mokka"]


def test_a_shop_that_calls_colour_something_else_is_read_in_its_language() -> None:
    """A Norwegian shop's option is "Farge". An English-only reader found no
    colour option at all and fell back to the title."""
    variants = [
        catalogue.Variant(id="1", title="", price=1.0, compare_at=None, options={"Farge": "Isblå"})
    ]

    assert catalogue.colour_of(variants, {"Farge": ["Isblå"]}, "nb") == ("Farge", "Isblå")
    assert catalogue.colour_of(variants, {"Størrelse": ["King"]}, "nb") == (None, None)


def test_a_hyphenated_word_is_not_a_family() -> None:
    """ "T-shirt" is one word, and splitting on a bare hyphen makes a family
    of nothing."""
    rows = [_row("T-shirt"), _row("T-shirt bomull")]

    assert catalogue.assign_families(rows) == 0


def test_a_long_tail_is_a_description_not_a_colourway() -> None:
    """A colourway is a word or two. "Laken - organic cotton, woven in
    Portugal" is a product whose title has a comma in it."""
    rows = [
        _row("Laken - organic cotton woven in Portugal"),
        _row("Laken - brushed cotton woven in Portugal"),
    ]

    assert catalogue.assign_families(rows) == 0


def test_rows_that_do_not_repeat_are_not_a_family() -> None:
    rows = [_row("Formsydd laken - Isblå")]

    assert catalogue.assign_families(rows) == 0
    assert rows[0].family_key is None


def test_identical_tails_are_not_colourways() -> None:
    """Twelve rows ending in the same word are not twelve colourways."""
    rows = [_row("Laken 90 - hvit", pid="a"), _row("Laken 140 - hvit", pid="b")]

    assert catalogue.assign_families(rows) == 0


def test_the_family_offers_the_cheapest_reduced_row() -> None:
    """An email about a sale that shows the one colour still at full price is
    an email about nothing."""
    full = _row("Laken - Mokka", price=400.0, on_sale=False)
    reduced = _row("Laken - Isblå", price=499.0, compare_at_price=699.0, on_sale=True)
    rows = [full, reduced]
    catalogue.assign_families(rows)

    family = catalogue.families(rows)[0]

    assert family.lead is reduced
    assert family.colours == ["Mokka", "Isblå"]


def test_a_row_in_no_family_is_a_family_of_one() -> None:
    """So a caller can walk families without knowing which rows were grouped."""
    rows = [_row("Ullteppe", pid="1"), _row("Pute", pid="2")]
    catalogue.assign_families(rows)

    found = catalogue.families(rows)

    assert [family.lead.title for family in found] == ["Ullteppe", "Pute"]
    assert all(family.colours == [] for family in found)


def test_grouping_keeps_the_order_the_rows_arrived_in() -> None:
    """The rows arrive ranked for this email, and regrouping must not
    reshuffle them."""
    rows = [
        _row("Pute", pid="1"),
        _row("Laken - Isblå", pid="2"),
        _row("Laken - Mokka", pid="3"),
        _row("Ullteppe", pid="4"),
    ]
    catalogue.assign_families(rows)

    assert [family.lead.title for family in catalogue.families(rows)] == [
        "Pute",
        "Laken - Isblå",
        "Ullteppe",
    ]


# ------------------------------------------------------- where a group lives


def _collection(title: str, *, ids: list[str] | None = None, url: str | None = "x") -> Collection:
    return Collection(
        tenant_id=None,
        shopify_collection_id=title,
        title=title,
        url=(f"https://shop.example/collections/{title.lower()}" if url else None),
        product_ids=ids or [],
        product_count=len(ids or []),
    )


def test_the_collection_the_brief_names_is_found() -> None:
    groups = [_collection("Håndklær"), _collection("Sengetøy"), _collection("Puter")]

    found = catalogue.best_collection(groups, "lag en e-post om alt sengetøy", language="nb")

    assert found is not None
    assert found.title == "Sengetøy"


def test_a_collection_holding_what_the_email_shows_wins_over_the_wording() -> None:
    """A brief naming three products that are all in one collection is about
    that collection, whatever words it used."""
    groups = [
        _collection("Tilbud", ids=["1", "2", "3"]),
        _collection("Sengetøy", ids=["9"]),
    ]
    shown = [_row("a", pid="1"), _row("b", pid="2"), _row("c", pid="3")]

    found = catalogue.best_collection(groups, "noe fint til helgen", products=shown)

    assert found is not None
    assert found.title == "Tilbud"


def test_an_email_about_no_collection_gets_none() -> None:
    """A call to action pointing at a page the email is not about reads as a
    mistake rather than as a choice."""
    groups = [_collection("Håndklær", ids=["9"])]

    assert catalogue.best_collection(groups, "a note about our delivery times") is None
    assert catalogue.best_collection([], "anything") is None


def test_a_collection_with_no_address_is_not_offered() -> None:
    """There is nothing to link to, and offering it would mean handing the
    agent a destination it cannot use."""
    groups = [_collection("Sengetøy", url=None)]

    assert catalogue.best_collection(groups, "alt sengetøy", language="nb") is None


def test_a_price_says_what_currency_it_is_in_and_says_it_their_way() -> None:
    """Two things were wrong. The public feed carries no currency, so all 60
    of a real shop's products stored null and a price rendered as a bare
    "345.00" — a number with no idea what it is. And the format was ours:
    "280.00 NOK" beside copy saying "280 kr" is what the design critic
    complained about three rounds running."""
    from sendox_api.services import designer

    bare = _row("Laken", price=345.0)
    stated = _row("Teppe", price=899.0, currency="GBP")

    assert designer._price_of(bare, "NOK") == "345\u00a0kr"
    assert designer._price_of(stated, "NOK") == "£899.00", "the row's own wins"
    assert designer._price_of(bare) == "345.00", "no currency anywhere is still a price"
    assert designer._price_of(_row("x"), "NOK") == "price not set"
