"""What a shop's own site shows that its emails should: its button, its rating, no orphans."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from sendox_api.design import blocks, derive, reference_kits, story
from sendox_api.design.kit import BrandKit, Rating
from sendox_api.design.spec import (
    Button,
    ClosingCta,
    EmailSpec,
    GroupedProductGrid,
    HeroText,
    LetterText,
    LogoHeader,
    ProductGroup,
    ProductRef,
    RatingRow,
)
from sendox_api.services import brand_look, site_buttons, site_proof

# ------------------------------------------------------------------ buttons


def test_the_primary_button_is_read_from_what_the_theme_calls_it() -> None:
    css = """
    :root { --btn-radius: 6px; --btn-font-weight: 500; --btn-uppercase: none;
            --shopify-accelerated-checkout-button-border-radius: 40px; }
    .btn { border-radius: var(--btn-radius); font-weight: var(--btn-font-weight); }
    .btn:hover { border-radius: 0; }
    """
    shape = site_buttons.read(css)
    assert shape.radius == "6px"  # the theme's, not the payment provider's
    assert shape.font_weight == "500"
    assert shape.uppercase is False
    assert shape.evidence["radius"] == "--btn-radius"


def test_a_rule_about_the_primary_button_outranks_one_about_buttons() -> None:
    css = """
    .button { border-radius: 2px; text-transform: none; }
    .button { border-radius: 2px; }
    .button--primary { border-radius: 999px; text-transform: uppercase; letter-spacing: .1em; }
    #signup .button { border-radius: 9px; }
    """
    shape = site_buttons.read(css)
    assert shape.radius == "50px"  # a pill, as round as an email draws one
    assert shape.uppercase is True
    assert shape.letter_spacing == "1.3px"


def test_a_stylesheet_that_says_nothing_about_buttons_says_nothing() -> None:
    assert site_buttons.read("body { color: #111; } .card { border-radius: 8px }").empty


def test_every_button_in_an_email_is_the_brands_one_button() -> None:
    profile = SimpleNamespace(
        site_facts={
            "look": {
                "button": {
                    "radius": "6px",
                    "uppercase": False,
                    "font_weight": "500",
                    "letter_spacing": "0px",
                    "fill": "#224466",
                },
                "rating": {"value": 4.7, "count": 8704, "subject": "", "source": "u"},
            }
        }
    )
    update = derive._look(profile, BrandKit(name="Shop"))  # type: ignore[arg-type]
    kit = BrandKit(name="Shop").model_copy(update=update)
    assert kit.button.radius == "6px" and kit.button.uppercase is False
    assert kit.colors.button_bg == "#224466" and kit.colors.button_text == "#ffffff"
    assert kit.rating == Rating(value=4.7, count=8704, source="u")

    button = Button(label="Shop the sale", url="https://shop.test")
    close = blocks.render_section(ClosingCta(heading="Go", button=button, pill=True), kit, [])
    letter = blocks.render_section(
        LetterText(heading="Hi", paragraphs=["One."], button=button), kit, []
    )
    # The closing call to action is not a pill of its own: one radius, one case.
    for markup in (close, letter):
        assert 'border-radius="6px"' in markup and 'text-transform="none"' in markup
    assert "30px" not in close.split("border-radius=")[1][:8]


# ------------------------------------------------------------------- rating


def test_a_rating_is_read_exactly_or_not_at_all() -> None:
    read = site_proof.in_text
    assert read("4,7 av 5, 8\xa0704 anmeldelser av Bosant totalt")[0].pair == (4.7, 8704)
    assert read("Rated 5.0 out of 5 stars 11 Reviews")[0].pair == (5.0, 11)
    assert read("Customer rating: 4.75 out of 5, from 1,204 reviews.")[0].pair == (4.75, 1204)
    # A slogan is not a count, and a score with no count is not proof.
    for slogan in (
        "Rated 4.9/5 based on 3021+ reviews",
        "4,9/5 stars | 200k+ reviews",
        "4,6 av 5 · 2 600+ anmeldelser på Trustpilot",
        "Rated 4.9/5 by happy customers",
        "9 of 12 reviews mention softness",
    ):
        assert read(slogan) == []


def test_structured_data_is_read_and_a_product_rating_keeps_its_name() -> None:
    html = """<html><head><title>Sollys laken | Shop</title>
    <script type="application/ld+json">{"@type":"Product","name":"Sollys laken",
    "aggregateRating":{"ratingValue":"4.8","reviewCount":"312"}}</script></head>
    <body><p>4,7 av 5 \u2013 8 704 anmeldelser totalt</p></body></html>"""
    found = site_proof.read(html)
    assert {rating.pair for rating in found} == {(4.8, 312), (4.7, 8704)}

    # Printed on two pages: the shop's. Printed on one: that product's, by name.
    other = site_proof.read("<p>4,7 av 5 \u2013 8 704 anmeldelser totalt</p>")
    shop = site_proof.settle([("a", "Sollys laken | Shop", found), ("b", "B", other)])
    assert shop is not None and shop.pair == (4.7, 8704) and shop.subject == ""
    one = site_proof.settle([("a", "Sollys laken | Shop", [found[0]])])
    assert one is not None and one.pair == (4.8, 312) and one.subject == "Sollys laken"
    assert site_proof.settle([("a", "A", [])]) is None


def test_the_rating_block_draws_the_shops_figures_and_never_rounds() -> None:
    kit = reference_kits.LOUVERA.model_copy(
        update={
            "rating": Rating(value=4.75, count=8704, source="https://s.test/p"),
            "language": "nb",
        }
    )
    markup = blocks.render_section(RatingRow(word_for_reviews="anmeldelser"), kit, [])
    assert "4,75" in markup and "4,8" not in markup
    assert "8\xa0704 anmeldelser" in markup and 'href="https://s.test/p"' in markup
    # A shop that publishes no rating shows none, whatever the design asked for.
    bare = reference_kits.LOUVERA.model_copy(update={"rating": None})
    assert blocks.render_section(RatingRow(word_for_reviews="reviews"), bare, []) == ""


def test_the_look_is_read_again_only_when_it_is_old() -> None:
    assert brand_look.due(None)
    assert brand_look.due(SimpleNamespace(site_facts={}))  # type: ignore[arg-type]
    fresh = {"look": {"read_at": "2999-01-01T00:00:00+00:00"}}
    assert not brand_look.due(SimpleNamespace(site_facts=fresh))  # type: ignore[arg-type]
    old = {"look": {"read_at": "2020-01-01T00:00:00+00:00"}}
    assert brand_look.due(SimpleNamespace(site_facts=old))  # type: ignore[arg-type]


# ------------------------------------------------------------------- grids


def _card(index: int) -> Any:
    from sendox_api.design import renderer

    return renderer.Product(title=f"Product {index}", url=f"https://s.test/{index}", price="1")


def test_three_products_are_one_row_of_three() -> None:
    grid = GroupedProductGrid(
        groups=[
            ProductGroup(heading="Three", products=[ProductRef(product_id=str(i)) for i in "123"])
        ]
    )
    markup = blocks.render_section(grid, reference_kits.LOUVERA, [_card(i) for i in range(3)])
    assert markup.count('width="33.33%"') == 3
    assert 'width="50%"' not in markup and 'width="25%"' not in markup


# ------------------------------------------------------------------- voice


def _email(headline: str, body: str = "") -> EmailSpec:
    return EmailSpec(title="t", sections=[LogoHeader(), HeroText(headline=headline, body=body)])


def test_a_customers_voice_nobody_said_is_found_with_or_without_quotation_marks() -> None:
    spoken = story.customer_voice(_email("I thought I was just tired"), "", "en")
    assert spoken == ["I thought I was just tired"]
    assert story.customer_voice(_email("“My ears finally rest.”"), "", "en")
    # The brand speaking to the reader is not a customer.
    assert not story.customer_voice(
        _email("You thought you were just tired", "We hear you."), "", "en"
    )
    assert not story.customer_voice(_email("Sleep in silence", "We made these for you."), "", "en")


def test_a_real_review_and_a_signed_letter_may_say_i() -> None:
    material = "Reviews: I thought I was just tired, until I tried these. — Maria"
    assert not story.customer_voice(
        _email("I thought I was just tired, until I tried these."), material, "en"
    )
    letter = EmailSpec(
        title="t",
        sections=[LogoHeader(), LetterText(heading="A note", paragraphs=["I started this shop."])],
    )
    assert not story.customer_voice(letter, "", "en")


def test_first_person_is_a_property_of_the_language() -> None:
    # The Norwegian "i" is "in"; "min" is an English minute and a Norwegian "my".
    assert not story.customer_voice(_email("Sov godt i natt"), "", "nb")
    assert story.customer_voice(_email("Jeg trodde jeg bare var trøtt"), "", "nb")
    assert not story.customer_voice(_email("Ready in 5 min"), "", "en")
    assert story.customer_voice(_email("Klar på 5 min, min favoritt"), "", "nb")
