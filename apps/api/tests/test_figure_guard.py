"""No source means no number: the writers are held to the checker's evidence."""

from __future__ import annotations

from typing import Any

from sendox_api.design import composer
from sendox_api.services import claim_check, copywriter, figure_guard, locale


def a_guard(brief: str = "An email about the new colours") -> figure_guard.Guard:
    """A guard over a shop with one product at 420 and one reduction of 30 %."""
    guard = figure_guard.Guard.__new__(figure_guard.Guard)
    guard.evidence = claim_check.Evidence(prices={"420.00"})
    guard.evidence.markdown_percents.add(30)
    guard.evidence.add(claim_check.BRIEF, brief)
    guard.patterns = claim_check.patterns_for(None)
    guard.stated = figure_guard.stated_percents(brief)
    return guard


def test_the_rule_names_the_reductions_the_catalogue_shows() -> None:
    rule = a_guard().rule()
    assert "No source means no number" in rule
    assert "30%" in rule and "up to 30%" in rule


def test_a_figure_with_a_source_is_left_and_one_without_is_named() -> None:
    guard = a_guard()
    assert guard.unsourced("The parka is £420 and 30% off this week.") == []
    found = " | ".join(guard.unsourced("Everything is 50% off. Only 3 left in stock."))
    assert "50% off" in found and "3 left" in found
    # The merchant's own figure is theirs to state.
    assert a_guard("Run a sale: 50% off everything").unsourced("Everything is 50% off.") == []


def test_cleaning_takes_the_sentence_and_never_leaves_nothing() -> None:
    guard = a_guard()
    cleaned, found = guard.clean("New colours are here. Everything is 50% off until Sunday.")
    assert cleaned == "New colours are here." and "50% off" in found
    # A headline that is only the invented figure is kept; the checker asks.
    assert guard.clean("50% off everything") == ("50% off everything", [])


def test_a_draft_loses_its_invented_figures_before_it_is_stored() -> None:
    parsed: dict[str, Any] = {
        "subject_variants": ["New colours are here", "50% off everything today"],
        "preheader": "Only 3 left in stock. See the range.",
        "body": {"hook": "They are here.", "value": "Take 50% off. The range is wider than ever."},
    }
    removed = copywriter._without_unsourced_figures(parsed, a_guard())

    assert parsed["subject_variants"] == ["New colours are here"]
    assert parsed["preheader"] == "See the range."
    assert parsed["body"]["value"] == "The range is wider than ever."
    assert any("50% off" in quote for quote in removed)
    assert any("3 left" in quote for quote in removed)


def test_design_copy_is_scrubbed_slot_by_slot() -> None:
    filled: dict[str, str | list[str]] = {
        "s1.headline": "The autumn colours",
        "s1.body": "Two new shades. Save 40% this weekend only.",
        "s2.steps": ["Pick a colour", "Get 40% off at checkout. Then relax."],
    }
    guard = a_guard()
    assert composer._unsourced_in(filled, guard)
    cleaned, removed = composer._scrubbed(filled, guard)

    assert cleaned["s1.headline"] == "The autumn colours"
    assert cleaned["s1.body"] == "Two new shades."
    assert cleaned["s2.steps"] == ["Pick a colour", "Then relax."]
    assert removed and not composer._unsourced_in(cleaned, guard)


def test_a_gap_left_for_somebody_to_fill_never_ships() -> None:
    """Told not to invent, a model writes "[RABATT]" instead. Three were built."""
    guard = a_guard()
    assert guard.unsourced("Salget er i gang. [Rabatt og sluttdato settes inn her]") == [
        "[Rabatt og sluttdato settes inn her]"
    ]
    assert guard.clean("Salget er i gang. [Rabatt og sluttdato settes inn her]")[0] == (
        "Salget er i gang."
    )
    assert guard.clean("[RABATT]")[0] == ""
    # A personalisation token is not a placeholder.
    assert guard.unsourced("Hi {first_name|there}, the colours are here.") == []


# ------------------------------------------- the merchant's offer is the offer

WEEKEND = "30% off all putetrekk this weekend"


def a_shop_with_deeper_markdowns(brief: str = WEEKEND) -> figure_guard.Guard:
    """The studio case: the merchant says 30%, the catalogue happens to show 64%."""
    guard = a_guard(brief)
    guard.evidence.markdown_percents.update({45, 64})
    # A Norwegian shop, as the one in the studio was: "64% av" is a discount
    # only to patterns that know "av".
    guard.patterns = claim_check.patterns_for(locale.Locale(language="nb", currency="NOK"))
    return guard


def test_a_stated_offer_replaces_the_catalogues_reductions_in_the_rule() -> None:
    rule = a_shop_with_deeper_markdowns().rule()

    assert "30%" in rule and "source of truth" in rule
    # Not offered as an alternative: this line is what produced "opptil 64%".
    assert "64%" not in rule and "the most that can be said" not in rule


def test_another_percentage_is_not_the_merchants_sale_even_if_the_catalogue_shows_it() -> None:
    guard = a_shop_with_deeper_markdowns()

    assert guard.unsourced("Putetrekk: 30% off this weekend.") == []
    assert guard.unsourced("Up to 64% off putetrekk.") != []
    # With no stated offer, the catalogue's own markdown is a fair thing to say.
    assert a_shop_with_deeper_markdowns("An email about putetrekk").unsourced("64% off") == []


def test_subject_preheader_and_copy_all_carry_the_merchants_figure() -> None:
    parsed: dict[str, Any] = {
        "subject_variants": ["Opptil 64% av putetrekk", "Helgens putetrekk: opptil 64% av"],
        "preheader": "Up to 64% off, this weekend only.",
        "body": {"hook": "Putetrekk i helgen.", "value": "Spar 30% på alle putetrekk."},
        "cta": "Se putetrekk",
    }

    copywriter._without_unsourced_figures(parsed, a_shop_with_deeper_markdowns())

    assert parsed["subject_variants"] == ["30% av putetrekk", "Helgens putetrekk: 30% av"]
    assert parsed["preheader"] == "30% off, this weekend only."
    assert parsed["body"]["value"] == "Spar 30% på alle putetrekk."
    everything = " ".join(
        [*parsed["subject_variants"], parsed["preheader"], *parsed["body"].values()]
    )
    assert "64" not in everything and "pptil" not in everything.lower()


def test_design_copy_is_put_back_to_the_merchants_figure_too() -> None:
    filled: dict[str, str | list[str]] = {
        "s0.heading": "Up to 64% off putetrekk",
        "s1.items": ["64% off", "Free returns"],
    }

    mended = figure_guard.restate_within(filled, a_shop_with_deeper_markdowns())

    assert mended == {"s0.heading": "30% off putetrekk", "s1.items": ["30% off", "Free returns"]}


def test_two_stated_offers_are_not_guessed_between() -> None:
    guard = a_shop_with_deeper_markdowns("20% off sheets and 30% off putetrekk")

    assert guard.restate("Up to 64% off") == "Up to 64% off"
    assert guard.unsourced("Up to 64% off") != []
