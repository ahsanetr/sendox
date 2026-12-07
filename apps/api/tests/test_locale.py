"""Reading what language a brand writes in and what currency it sells in.

Nothing knew either, and two components were quietly English because of it:
the claim checker matched only `£$€`/GBP/USD/EUR, so a Norwegian shop's
"499 kr" was not a money claim at all, and the product scorer stripped English
function words only.

These test the reading rather than the plumbing. The signals are ordered by
how much they deserve to be trusted, and most of the value is in that order
being right — a theme's `<html lang>` is often stale where Shopify's own
global is not, so a test that only checked "finds a language" would pass with
the precedence inverted.

Nothing here is brand-specific. The fixtures are shaped like real storefront
markup, not copied from one shop.
"""

from __future__ import annotations

import dataclasses

import pytest

from sendox_api.services import locale


def page(*, shopify: str = "", lang: str = "", json_ld: str = "", meta: str = "") -> str:
    """A home page with only the signals a test cares about."""
    return f"""<!doctype html>
<html{f' lang="{lang}"' if lang else ""}>
<head>{meta}{json_ld}</head>
<body><script>{shopify}</script><h1>A shop</h1></body></html>"""


# ------------------------------------------------------------- the signals


def test_shopifys_own_globals_win() -> None:
    """The platform's answer, not an inference."""
    html = page(
        shopify='var Shopify = {}; Shopify.locale = "nb"; '
        'Shopify.currency = {"active":"NOK","rate":"1.0"};',
        lang="en",  # a theme built in English, serving a Norwegian store
    )
    found = locale.detect(html)

    assert found.language == "nb"
    assert found.currency == "NOK"
    assert found.sources["language"] == locale.PLATFORM
    assert found.sources["currency"] == locale.PLATFORM


def test_the_document_is_used_when_the_platform_is_silent() -> None:
    found = locale.detect(page(lang="nb-NO"))

    assert found.language == "nb-NO"
    assert found.sources["language"] == locale.DOCUMENT


def test_json_ld_gives_the_currency() -> None:
    html = page(
        json_ld='<script type="application/ld+json">'
        '{"@type":"Product","offers":{"@type":"Offer","priceCurrency":"SEK","price":"299"}}'
        "</script>"
    )
    found = locale.detect(html)

    assert found.currency == "SEK"
    assert found.sources["currency"] == locale.STRUCTURED


def test_a_nested_json_ld_graph_is_searched() -> None:
    """Shops publish the offer several levels down inside an @graph."""
    html = page(
        json_ld='<script type="application/ld+json">'
        '{"@graph":[{"@type":"WebSite"},{"@type":"Product","offers":[{"priceCurrency":"DKK"}]}]}'
        "</script>"
    )
    assert locale.detect(html).currency == "DKK"


def test_malformed_json_ld_is_skipped_not_fatal() -> None:
    """Somebody else's markup is allowed to be broken."""
    html = page(
        json_ld='<script type="application/ld+json">{not json at all</script>',
        lang="de",
    )
    found = locale.detect(html)

    assert found.currency is None
    assert found.language == "de"


def test_the_catalogue_settles_the_currency_when_the_markup_does_not() -> None:
    """The one signal that comes from the shop's commerce, not its markup."""
    found = locale.detect(page(lang="nb"), catalogue_currencies=["NOK", "NOK", "NOK"])

    assert found.currency == "NOK"
    assert found.sources["currency"] == locale.CATALOGUE


def test_the_catalogue_does_not_override_the_platform() -> None:
    """A shop that prices some rows in another currency must not flip it."""
    html = page(shopify='Shopify.currency = {"active":"GBP"};')
    found = locale.detect(html, catalogue_currencies=["USD", "USD", "USD"])

    assert found.currency == "GBP"
    assert found.sources["currency"] == locale.PLATFORM
    # The weaker signal is still recorded, so a human can see the disagreement.
    assert found.sources.get("currency_also") == locale.CATALOGUE


def test_the_most_common_catalogue_currency_wins() -> None:
    found = locale.detect("", catalogue_currencies=["EUR", "NOK", "NOK", "NOK", "EUR"])
    assert found.currency == "NOK"


def test_nothing_found_means_empty_not_a_guess() -> None:
    """A wrong locale becoming a brand's identity is worse than an empty field.

    Specifically: a guessed currency would make the claim checker confidently
    wrong about money, which is the one thing it exists to be right about.
    """
    found = locale.detect(page())

    assert found.language is None
    assert found.currency is None
    assert found.money is None


# --------------------------------------------------------------- the model


def test_language_tag_drops_the_region() -> None:
    assert locale.Locale(language="nb-NO").language_tag == "nb"
    assert locale.Locale(language="EN-gb").language_tag == "en"
    assert locale.Locale().language_tag is None


def test_the_currency_table_describes_how_money_is_written() -> None:
    """A property of the currency, not of any shop: `kr` is how Norwegians
    write NOK whoever is selling."""
    money = locale.Locale(currency="NOK").money
    assert money is not None
    assert "kr" in money.symbols
    assert "kroner" in money.words

    # The Nordic currencies share a symbol, which is exactly why the code has
    # to be read rather than inferred from the symbol.
    for code in ("NOK", "SEK", "DKK"):
        assert "kr" in locale.CURRENCIES[code].symbols


def test_zero_decimal_currencies_are_recorded_as_such() -> None:
    assert locale.CURRENCIES["JPY"].decimals == 0
    assert locale.CURRENCIES["NOK"].decimals == 2


def test_an_unknown_currency_is_kept_rather_than_dropped() -> None:
    """The merchant may confirm it, and an unknown code beats a wrong one."""
    found = locale.detect(page(shopify='Shopify.currency = {"active":"ZWL"};'))

    assert found.currency == "ZWL"
    assert found.money is None


# ----------------------------------------------------------- merchant wins


def test_what_the_merchant_states_beats_what_was_read() -> None:
    observed = locale.detect(page(shopify='Shopify.locale = "en"; '))
    stated = locale.Locale(language="nb", currency="NOK", display_name="A Brand")

    merged = locale.merge(observed, stated)

    assert merged.language == "nb"
    assert merged.currency == "NOK"
    assert merged.display_name == "A Brand"
    assert merged.sources["language"] == locale.MERCHANT


def test_a_merchant_setting_one_field_does_not_clear_the_others() -> None:
    """The wizard saves a field at a time, so a partial answer is normal."""
    observed = locale.detect(
        page(shopify='Shopify.locale = "nb"; Shopify.currency = {"active":"NOK"};')
    )
    merged = locale.merge(observed, locale.Locale(sender_name="Bosant Support"))

    assert merged.sender_name == "Bosant Support"
    assert merged.language == "nb", "the read language was lost"
    assert merged.currency == "NOK", "the read currency was lost"


def test_merging_does_not_mutate_what_was_read() -> None:
    observed = locale.detect(page(lang="nb"))
    locale.merge(observed, locale.Locale(language="sv"))
    assert observed.language == "nb"


def test_every_known_symbol_is_available_for_a_brand_with_no_locale() -> None:
    """The claim checker still has to work before a locale is known."""
    assert "kr" in locale.ALL_SYMBOLS
    assert "£" in locale.ALL_SYMBOLS
    assert "NOK" in locale.ALL_CODES
    # Longest first, so `US$` is matched before `$`.
    assert locale.ALL_SYMBOLS[0] == max(locale.ALL_SYMBOLS, key=len)


@pytest.mark.parametrize("code", ["NOK", "SEK", "DKK", "EUR", "GBP", "USD"])
def test_the_markets_we_have_brands_in_are_covered(code: str) -> None:
    assert code in locale.CURRENCIES
    assert locale.CURRENCIES[code].symbols


# ------------------------------------------------- the words a claim is made of


def test_a_nordic_brand_has_its_own_claim_vocabulary() -> None:
    """The reason this table exists: "rabatt" is a discount word, "off" is not
    one in Norwegian, and a checker that only knows English sees neither."""
    nb = locale.vocabulary_for("nb")

    assert "rabatt" in nb.discount
    assert "gratis" in nb.free
    assert "frakt" in nb.shipping
    assert "off" not in nb.discount


def test_the_region_is_dropped_when_looking_up_a_vocabulary() -> None:
    assert locale.vocabulary_for("nb-NO") is locale.vocabulary_for("nb")
    assert locale.vocabulary_for("NB") is locale.vocabulary_for("nb")


def test_norwegian_is_served_under_several_tags() -> None:
    """A shop may state `no`, `nb` or `nn`; they are one vocabulary."""
    assert locale.vocabulary_for("no") is locale.vocabulary_for("nb")
    assert locale.vocabulary_for("nn") is locale.vocabulary_for("nb")


def test_an_unknown_language_falls_back_to_english_not_to_nothing() -> None:
    assert locale.vocabulary_for("de") is locale.VOCABULARY["en"]
    assert locale.vocabulary_for(None) is locale.VOCABULARY["en"]


def test_not_knowing_the_language_matches_more_rather_than_less() -> None:
    """Missing a claim is the dangerous failure, so the union is the fallback.

    An unchecked discount reaches a customer; an over-matched one costs a
    sentence of review.
    """
    every = locale.every_vocabulary()

    for tag in ("en", "nb", "sv", "da"):
        one = locale.VOCABULARY[tag]
        for field in (
            "discount",
            "stock_counted",
            "stock_state",
            "deadline_lead",
            "deadline_point",
            "deadline_phrase",
            "duration",
            "remaining",
            "free",
            "shipping",
            "sale",
        ):
            missing = set(getattr(one, field)) - set(getattr(every, field))
            assert not missing, f"{tag}.{field} lost {missing}"
        assert one.stopwords <= every.stopwords


def test_the_union_covers_every_field_including_ones_added_later() -> None:
    """Built by walking the fields, so a new field cannot leave a hole that
    only shows up as a missed claim."""
    every = locale.every_vocabulary()
    for spec in dataclasses.fields(locale.Vocabulary):
        assert getattr(every, spec.name), f"{spec.name} is empty in the union"


def test_the_longest_phrase_is_offered_first() -> None:
    """`in stock` has to be matched before `stock`, so order is not cosmetic."""
    every = locale.every_vocabulary()
    lengths = [len(word) for word in every.stock_state]
    assert lengths == sorted(lengths, reverse=True)


def test_a_stock_word_needing_a_count_is_kept_apart_from_one_that_does_not() -> None:
    """A word like `left` is a stock claim beside a number and a direction
    without one, while `sold out` is a claim by itself. One bag of words could
    not say that."""
    en = locale.vocabulary_for("en")

    assert "left" in en.stock_counted
    assert "left" not in en.stock_state
    assert "sold out" in en.stock_state


def test_brief_noise_is_language_specific() -> None:
    """A Norwegian brief's function words are Norwegian ones. Without them
    every product scored the same and the one word that named the product —
    "laken" — counted no more than "lag"."""
    nb = locale.vocabulary_for("nb")

    assert {"lag", "en", "på", "for"} <= nb.stopwords
    assert "laken" not in nb.stopwords


# ------------------------------------------------- writing a price their way


def test_a_price_is_written_the_way_the_market_writes_it() -> None:
    """ "280.00 NOK" beside copy that says "280 kr" reads as a foreign shop,
    and the design critic said so three rounds running."""
    assert locale.money(280.0, "NOK") == "280\u00a0kr"
    assert locale.money(1299.5, "NOK") == "1\u00a0299,50\u00a0kr"
    assert locale.money(49.99, "GBP") == "£49.99"
    assert locale.money(50.0, "GBP") == "£50.00", "a British shop keeps its pence"
    assert locale.money(1000.0, "JPY") == "¥1,000", "a currency with no minor unit"


def test_an_unknown_currency_is_written_honestly_rather_than_guessed() -> None:
    """A symbol invented for a currency is worse than an ugly price."""
    assert locale.money(12.5, "ZWL") == "12.50 ZWL"
    assert locale.money(12.5, None) == "12.50"


def test_where_the_symbol_goes_is_a_property_of_the_currency() -> None:
    assert locale.CURRENCIES["NOK"].symbol_first is False
    assert locale.CURRENCIES["GBP"].symbol_first is True
    assert locale.CURRENCIES["NOK"].drop_whole_decimals is True
    assert locale.CURRENCIES["GBP"].drop_whole_decimals is False
