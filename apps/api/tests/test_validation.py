"""The approval layer: what gets blocked, what gets flagged, what gets through.

The phase's exit criterion is "a deliberately hallucinated claim gets blocked",
and `test_a_deliberately_hallucinated_claim_is_blocked` is literally that: an
email with an invented discount, an invented deadline and a price that is not
in the catalogue, run through the whole thing, asserted to be unapprovable.

Everything here is pure. The claim verifier takes claims and evidence, the spam
check takes a string, the voice check is skipped rather than mocked — a test
that mocks an embedding model is testing the mock. What matters is the
judgement each check makes given what it found, and that is all in Python.

The other half of the suite is the false positives, and they are the half that
decides whether anybody keeps the feature. A checker that blocks a correct
email is worse than no checker, because the merchant turns it off and sends the
wrong one by hand.
"""

from __future__ import annotations

from typing import Any

import pytest

from sendox_api.models import Message, MessageChannel, MessageStatus, Verdict
from sendox_api.services import (
    claim_check,
    figure_guard,
    locale,
    spam_check,
    validation,
    voice_check,
)
from sendox_api.services.claim_check import Claim, Evidence
from sendox_api.services.findings import (
    Finding,
    Severity,
    blocked,
    sorted_findings,
    to_confirm,
)
from sendox_api.services.voice_check import VoiceScore


def evidence(
    *,
    prices: set[str] | None = None,
    titles: set[str] | None = None,
    pages: dict[str, str] | None = None,
) -> Evidence:
    built = Evidence(
        prices=prices if prices is not None else {"420.00", "140.00", "28.00"},
        product_titles=titles if titles is not None else {"Ridgeline Parka", "Boundary Fleece"},
    )
    built.add("the Ridgeline Parka product record", "Ridgeline Parka")
    built.add(
        "the Ridgeline Parka product record",
        "A three-layer shell with a 20,000mm hydrostatic head.",
    )
    for name, text in (pages or {}).items():
        built.add(f"your page “{name}”", text)
    return built


def claims_of(text: str) -> list[Claim]:
    return claim_check.claims_by_shape(text)


def message(**overrides: Any) -> Message:
    base: dict[str, Any] = {
        "channel": MessageChannel.EMAIL,
        "status": MessageStatus.DRAFT,
        "goal": "The first cold snap",
        "subject_variants": ["The first cold snap is here"],
        "preheader": "Layers for bad weather",
        "body": {
            "hook": "Morning {first_name|there}.",
            "value": "We make shells for British hill weather.",
            "proof": "The Ridgeline Parka has a 20,000mm hydrostatic head.",
            "close": "Have a look.",
        },
        "cta": {"label": "See the shells", "url": None},
        "tokens_used": ["first_name"],
        "sources": [],
        "notes": "",
        "warnings": [],
    }
    return Message(**(base | overrides))


# ------------------------------------------------------- claims found by shape


def test_a_percentage_discount_is_found_without_a_model() -> None:
    """The regex layer is not the fallback. It catches the category of claim
    that costs real money, and it cannot be unavailable."""
    claims = claim_check.claims_by_shape("Take 20% off everything this weekend.")

    # Two claims, and both are real: a discount nothing here can back up, and
    # "everything", which is a claim about the whole catalogue.
    assert [claim.kind for claim in claims] == ["discount", "scope"]
    assert claims[0].text == "20% off"


def test_an_amount_off_is_read_as_a_discount_not_as_a_price() -> None:
    """`£10 off` is money-shaped, and the discount reading is the dangerous one."""
    claims = claim_check.claims_by_shape("£10 off your first order.")

    assert [claim.kind for claim in claims] == ["discount"]


def test_a_plain_price_is_read_as_a_price() -> None:
    claims = claim_check.claims_by_shape("The Ridgeline Parka is £420.")

    assert [(claim.kind, claim.text) for claim in claims] == [("price", "£420")]


def test_a_deadline_is_found() -> None:
    claims = claim_check.claims_by_shape("Ends Sunday — last chance.")
    kinds = {claim.kind for claim in claims}

    assert kinds == {"deadline"}


def test_a_stock_count_is_found() -> None:
    claims = claim_check.claims_by_shape("Only 3 left in the Boundary Fleece.")

    assert [claim.kind for claim in claims] == ["stock"]


def test_free_shipping_is_a_claim_because_it_is_a_promise() -> None:
    claims = claim_check.claims_by_shape("Free delivery on everything.")

    assert [claim.kind for claim in claims] == ["shipping"]


def test_money_in_a_threshold_is_not_read_as_a_product_price() -> None:
    """Found by the first run against a seeded store: "free delivery over 50
    GBP" was blocked as a price not in the catalogue, which is true and
    irrelevant — nobody claimed 50 GBP was the price of anything."""
    claims = claim_check.claims_by_shape("Free delivery over 50 GBP in the UK.")

    assert [claim.kind for claim in claims] == ["shipping"]


def test_money_with_no_threshold_in_front_of_it_is_still_a_price() -> None:
    assert [claim.kind for claim in claims_of("It is 50 GBP.")] == ["price"]


def test_a_negated_clause_does_not_poison_the_positive_one_beside_it() -> None:
    """One sentence can carry a positive claim and a negative one. Treating it
    as a single negated unit means the positive half supports nothing."""
    sourced = evidence(
        pages={
            "About": (
                "We print the hydrostatic head of every shell we make, because "
                "most brands will not publish it."
            )
        }
    )

    assert sourced.supports("We print the hydrostatic head of every shell we make") is not None


def test_a_negation_written_with_an_apostrophe_still_counts() -> None:
    """`normalise` strips the apostrophe, so a list that only knows "won't"
    never matches anything a person actually wrote."""
    sourced = evidence(pages={"About": "We do not run sales."})

    assert sourced.supports("We don't run sales") is not None
    assert sourced.supports("We run sales regularly") is None


def test_a_specification_has_no_shape_so_the_regex_layer_leaves_it() -> None:
    """Which is exactly why the model layer exists, and why its absence is a
    blocker rather than a shrug."""
    assert claim_check.claims_by_shape("A 20,000mm hydrostatic head.") == []


# ------------------------------------------- claims in the brand's own language


def nb_shapes() -> claim_check.Patterns:
    return claim_check.patterns_for(locale.Locale(language="nb", currency="NOK"))


def test_a_price_in_kroner_is_a_price() -> None:
    """The failure this fixes. The money pattern was `£$€` and GBP/USD/EUR, so
    for a Norwegian shop the one check that exists to be right about money saw
    no money at all and let every price through unverified."""
    claims = claim_check.claims_by_shape("Laken i bomull, 499 kr", patterns=nb_shapes())

    assert [(c.kind, c.text) for c in claims] == [("price", "499 kr")]


def test_an_abbreviated_krone_is_still_money() -> None:
    """Norwegian writes it "kr." as often as "kr", and the abbreviation is
    indistinguishable from a sentence ending — so both are read as money,
    because a price read as prose is a price nothing checks."""
    claims = claim_check.claims_by_shape("Prisen er 1 299 kr.", patterns=nb_shapes())

    assert [c.kind for c in claims] == ["price"]
    assert "1 299" in claims[0].text


def test_a_discount_in_norwegian_is_a_discount() -> None:
    claims = claim_check.claims_by_shape("40 % rabatt på alt denne helgen.", patterns=nb_shapes())

    # "rabatt på alt" is a discount *and* a claim that it covers everything.
    assert [c.kind for c in claims] == ["discount", "scope"]
    assert "rabatt" in claims[0].text


def test_a_discount_written_the_other_way_round_is_the_same_claim() -> None:
    """Norwegian puts the verb first: "Spar 40 %" is "40% off"."""
    claims = claim_check.claims_by_shape("Spar 40 % i dag.", patterns=nb_shapes())

    assert "discount" in {c.kind for c in claims}


def test_an_amount_off_in_kroner_is_a_discount_not_a_price() -> None:
    claims = claim_check.claims_by_shape("Spar 200 kr på sengetøy.", patterns=nb_shapes())

    assert [c.kind for c in claims] == ["discount"]


def test_free_shipping_in_norwegian_is_a_claim() -> None:
    for text in ("Gratis frakt på alle ordre.", "Fri levering over 999 kr."):
        kinds = {c.kind for c in claim_check.claims_by_shape(text, patterns=nb_shapes())}
        assert "shipping" in kinds, text


def test_a_norwegian_deadline_and_stock_count_are_found() -> None:
    shapes = nb_shapes()

    assert "deadline" in {
        c.kind for c in claim_check.claims_by_shape("Tilbudet gjelder til fredag.", patterns=shapes)
    }
    assert "deadline" in {
        c.kind for c in claim_check.claims_by_shape("Siste sjanse.", patterns=shapes)
    }
    assert "stock" in {
        c.kind for c in claim_check.claims_by_shape("Bare 3 igjen på lager.", patterns=shapes)
    }
    assert "stock" in {c.kind for c in claim_check.claims_by_shape("Utsolgt.", patterns=shapes)}


def test_norwegian_prose_with_no_claim_in_it_is_left_alone() -> None:
    """The pattern has to be a claim detector, not a Norwegian detector."""
    assert (
        claim_check.claims_by_shape(
            "Vi lager mykt sengetøy i bomull, vevd i Portugal.", patterns=nb_shapes()
        )
        == []
    )


def test_a_brands_own_currency_does_not_read_another_ones_prices() -> None:
    """A British shop writing "499 kr" has quoted somebody else's money, and
    reading it as this brand's price would check it against the wrong
    catalogue."""
    pounds = claim_check.patterns_for(locale.Locale(language="en", currency="GBP"))

    assert claim_check.claims_by_shape("That would be 499 kr abroad.", patterns=pounds) == []
    assert claim_check.claims_by_shape("The parka is £420.", patterns=pounds)


def test_an_unknown_locale_reads_every_currency_and_every_language() -> None:
    """Before a crawl there is no locale, and a claim missed then is a claim
    sent. The default over-matches on purpose."""
    for text in ("499 kr", "40 % rabatt", "£49.99", "gratis frakt", "20% off", "utsolgt"):
        assert claim_check.claims_by_shape(text) != [], text


def test_the_module_constants_are_the_unknown_locale_patterns() -> None:
    """They are what this module has always exposed, and every English claim
    they used to match still matches."""
    assert claim_check.MONEY.pattern == claim_check.patterns_for(None).money.pattern
    for text in ("£420", "20% off", "only 3 left", "ends Sunday", "free delivery"):
        assert claim_check.claims_by_shape(text) != [], text


# -------------------------------------------------------------- the verdicts


def test_a_discount_nobody_stated_is_put_to_the_merchant_not_blocked() -> None:
    findings = claim_check.verify([Claim("20% off", "discount")], evidence())

    assert findings[0].severity is Severity.CONFIRM
    assert findings[0].kind == "discount"
    assert findings[0].summary.startswith("Please confirm")


def test_the_merchants_figure_wins_even_in_another_language() -> None:
    """A brief that says "40% off" backs "40 % rabatt": the figure is theirs."""
    said = evidence()
    said.add(claim_check.BRIEF, "Black Week: 40% off everything, ends Sunday")

    assert claim_check.verify([Claim("40 % rabatt", "discount")], said) == []
    assert claim_check.verify([Claim("ends Sunday", "deadline")], said) == []
    # And a figure they did not state is still not theirs.
    assert claim_check.verify([Claim("50% off", "discount")], said)[0].severity is Severity.CONFIRM


def test_a_price_the_merchant_stated_passes_though_the_catalogue_lacks_it() -> None:
    """The sale may start later; the catalogue does not show it yet."""
    said = evidence()
    said.add(claim_check.BRIEF, "Parka down to £299 from Friday")

    assert claim_check.verify([Claim("£299", "price")], said) == []


def test_a_real_markdown_in_the_catalogue_backs_a_discount() -> None:
    marked = evidence()
    marked.markdown_percents |= {30, 67}
    marked.markdown_amounts.add("360.00")

    assert claim_check.verify([Claim("30% off", "discount")], marked) == []
    assert claim_check.verify([Claim("up to 60% off", "discount")], marked) == []
    assert claim_check.verify([Claim("opptil 67 % rabatt", "discount")], marked) == []
    # No product is reduced by 45 %, and "up to 80 %" overstates the largest.
    assert claim_check.verify([Claim("45% off", "discount")], marked)
    assert claim_check.verify([Claim("up to 80% off", "discount")], marked)


def test_a_confirmed_claim_is_the_merchants_statement_from_then_on() -> None:
    confirmed = evidence()
    confirmed.add(claim_check.CONFIRMED, "20% off")
    confirmed.confirmed.add(claim_check.normalise("20% off"))

    assert claim_check.verify([Claim("20% off", "discount")], confirmed) == []


def test_a_price_in_the_catalogue_passes_silently() -> None:
    """Silence is the right output for "this is true". A list where most
    entries are confirmations is a list nobody scans."""
    assert claim_check.verify([Claim("£420", "price")], evidence()) == []


def test_a_price_not_in_the_catalogue_is_blocked_and_says_what_is() -> None:
    findings = claim_check.verify([Claim("£399", "price")], evidence())

    assert findings[0].severity is Severity.BLOCKER
    assert "420.00" in findings[0].detail


def test_a_price_written_with_a_separator_matches_one_written_without() -> None:
    """Otherwise every price over a thousand looks invented."""
    rich = evidence(prices={"1200.00"})

    assert claim_check.verify([Claim("£1,200", "price")], rich) == []


def test_a_specification_the_product_record_states_passes() -> None:
    assert claim_check.verify([Claim("20,000mm hydrostatic head", "spec")], evidence()) == []


def test_a_specification_nothing_states_is_blocked() -> None:
    findings = claim_check.verify([Claim("40,000mm hydrostatic head", "spec")], evidence())

    assert len(findings) == 1
    assert findings[0].quote == "40,000mm hydrostatic head"


def test_a_product_that_is_not_in_the_catalogue_is_put_to_the_merchant() -> None:
    findings = claim_check.verify(
        [Claim("the Summit Parka is back", "product", subject="Summit Parka")], evidence()
    )

    assert findings[0].severity is Severity.CONFIRM
    assert findings[0].quote == "Summit Parka"


def test_a_product_that_does_exist_passes() -> None:
    assert (
        claim_check.verify(
            [Claim("the Ridgeline Parka is back", "product", subject="Ridgeline Parka")],
            evidence(),
        )
        == []
    )


def test_a_pricing_statement_with_no_figure_is_a_warning_not_a_blocker() -> None:
    """Found on a live run, where it blocked an email whose only sin was a turn
    of phrase. A blocker is for a checkable fact that failed the check; "what
    you see is what it costs" promises nothing specific and checking it
    against the price list reports that a price nobody quoted is not in it."""
    findings = claim_check.verify([Claim("so what you see is what it costs", "price")], evidence())

    assert findings[0].severity is Severity.WARNING
    assert "not a price in your catalogue" not in findings[0].summary


def test_a_pricing_statement_the_brand_makes_passes() -> None:
    sourced = evidence(
        pages={"About": "We print the price on everything, so what you see is what it costs."}
    )

    assert claim_check.verify([Claim("what you see is what it costs", "price")], sourced) == []


def test_a_price_with_a_figure_is_still_checked_against_the_catalogue() -> None:
    findings = claim_check.verify([Claim("£399", "price")], evidence())

    assert findings[0].severity is Severity.BLOCKER


def test_a_brand_statement_nothing_backs_is_a_warning_not_a_blocker() -> None:
    """It may well be true. It is simply not something we can confirm, and no
    customer is harmed by a person being asked to look."""
    findings = claim_check.verify([Claim("We are family run", "brand")], evidence())

    assert findings[0].severity is Severity.WARNING


def test_a_brand_statement_the_about_page_makes_passes() -> None:
    sourced = evidence(pages={"About": "Northpeak has been family run since 1998."})

    assert claim_check.verify([Claim("family run", "brand")], sourced) == []


def test_free_shipping_nobody_promised_is_put_to_the_merchant() -> None:
    """A promise to a customer is the merchant's to make, not the agent's."""
    findings = claim_check.verify([Claim("Free delivery", "shipping")], evidence())

    assert findings[0].severity is Severity.CONFIRM


def test_free_shipping_passes_when_a_page_promises_it() -> None:
    sourced = evidence(pages={"Delivery": "Free delivery on orders over £50."})

    assert claim_check.verify([Claim("Free delivery", "shipping")], sourced) == []


def test_a_paraphrase_of_the_brands_own_sentence_is_supported() -> None:
    """Exact string containment was the first version, and it flagged every
    true sentence in a well-written email: a brand restating its About page
    paraphrases it, so demanding the string back means only copy-paste passes."""
    sourced = evidence(
        pages={"About": "Northpeak Outdoor makes technical outdoor clothing for hill weather."}
    )

    assert sourced.supports("We make technical outdoor clothing for hill weather") is not None


def test_the_numbers_in_a_claim_must_match_exactly() -> None:
    """The gate that does the work. "20,000mm" and "2,000mm" share every word,
    and treating them as the same claim is the mistake this module exists to
    prevent."""
    assert evidence().supports("20,000mm hydrostatic head") is not None
    assert evidence().supports("2,000mm hydrostatic head") is None


def test_a_claim_that_inverts_the_brands_own_sentence_is_not_supported() -> None:
    """ "We run sales" and "We do not run sales" share every content word."""
    sourced = evidence(pages={"About": "We do not run sales."})

    assert sourced.supports("We run sales") is None
    assert sourced.supports("We do not run sales") is not None


def test_sharing_a_topic_is_not_the_same_as_supporting_a_claim() -> None:
    """Matching per sentence rather than per page. A whole page's vocabulary
    loosely supports almost anything about the business, which is how a check
    like this quietly becomes a rubber stamp."""
    sourced = evidence(
        pages={"About": "We work with two mills. Our fleece is recycled grid fabric."}
    )

    assert sourced.supports("Our fleece is recycled grid fabric") is not None
    assert sourced.supports("Our fleece is woven by three mills in Portugal") is None


# ------------------------------------------------------------ claim parsing


def test_a_claim_list_wrapped_in_fences_is_accepted() -> None:
    claims = claim_check.parse_claims(
        '```json\n{"claims": [{"text": "£420", "kind": "price", "subject": "Parka"}]}\n```'
    )

    assert claims[0].kind == "price"
    assert claims[0].subject == "Parka"


def test_a_claim_with_no_text_is_dropped_rather_than_stored_empty() -> None:
    claims = claim_check.parse_claims('{"claims": [{"text": "", "kind": "price"}]}')

    assert claims == []


def test_a_reply_with_no_json_is_an_error_the_caller_turns_into_a_blocker() -> None:
    with pytest.raises(ValueError, match="no JSON object"):
        claim_check.parse_claims("It makes three claims.")


# -------------------------------------------------------------- spam and law


def test_profanity_is_a_blocker_regardless_of_everything_else() -> None:
    findings = spam_check.check("This shit is good.")

    assert blocked(findings)


def test_a_health_claim_is_blocked() -> None:
    findings = spam_check.check("Our tea cures anxiety.")

    assert blocked(findings)
    assert findings[0].summary.startswith("The copy makes a medical claim")


def test_a_clinical_endorsement_is_blocked() -> None:
    assert blocked(spam_check.check("Dermatologist approved."))


def test_cures_in_an_ordinary_sentence_is_not_a_health_claim() -> None:
    """ "cures leather" is a tannery, not a medical claim. A compliance check
    that fires on ordinary English is a compliance check nobody keeps."""
    assert not blocked(spam_check.check("The wax cures leather over time."))


def test_a_spam_phrase_the_brand_itself_uses_is_downgraded_and_says_so() -> None:
    """The part every naive implementation gets wrong. A list that flags "free
    shipping" is useless to a store that offers free shipping."""
    findings = spam_check.check(
        "Free trial on any shell.", brand_copy="We offer a free trial on every shell we make."
    )

    assert [finding.severity for finding in findings] == [Severity.NOTE]
    assert "it is yours" in findings[0].summary


def test_the_same_phrase_is_a_finding_when_the_brand_never_says_it() -> None:
    findings = spam_check.check("Free trial on any shell.", brand_copy="We make shells.")

    assert findings[0].severity is Severity.NOTE
    assert "costs nothing in voice" in findings[0].detail


def test_an_exempted_phrase_costs_nothing_in_the_score() -> None:
    brand = "We say act now about everything, risk-free."
    exempted = spam_check.check("Act now — risk-free.", brand_copy=brand)

    assert spam_check.score(exempted) == 1.0


def test_shouting_is_flagged_above_any_single_word() -> None:
    findings = spam_check.check("Our SHELLS are here.")

    assert any("capitals" in finding.summary for finding in findings)


def test_an_acronym_is_not_shouting() -> None:
    assert spam_check.check("Rated IPX7 for water.") == []


def test_one_exclamation_mark_is_allowed_and_three_are_not() -> None:
    assert spam_check.check("Welcome!") == []
    assert spam_check.check("Welcome! Really! Now!") != []


def test_the_spam_score_bottoms_out_rather_than_going_negative() -> None:
    findings = spam_check.check(
        "Act now! Free money! Make money fast cash no credit check risk-free!!!"
    )

    assert spam_check.score(findings) == 0.0


def test_clean_copy_scores_one() -> None:
    assert spam_check.score(spam_check.check("We make shells for bad weather.")) == 1.0


# ------------------------------------------------------------------- voice


def test_an_unscoreable_voice_does_not_penalise_the_email() -> None:
    """The email is not worse for the knowledge base being empty. Penalising it
    would make confidence a measure of how much crawling the merchant has done."""
    empty = VoiceScore(None, None, None, [], "nothing has been indexed yet")

    assert voice_check.score_of(empty) == 1.0
    assert voice_check.findings_for(empty)[0].severity is Severity.NOTE


def test_an_email_close_to_the_brands_own_baseline_is_not_flagged() -> None:
    close = VoiceScore(0.52, 0.55, 0.52 / 0.55, [("about", 0.52)])

    assert voice_check.findings_for(close) == []


def test_an_email_well_below_the_baseline_is_a_warning_with_the_numbers() -> None:
    adrift = VoiceScore(0.30, 0.55, 0.30 / 0.55, [("https://x.test/about", 0.30)])
    findings = voice_check.findings_for(adrift)

    assert findings[0].severity is Severity.WARNING
    assert "0.30" in findings[0].detail
    assert "0.55" in findings[0].detail


def test_voice_is_never_a_blocker() -> None:
    """A cosine distance does not get to decide what a brand may say."""
    adrift = VoiceScore(0.05, 0.60, 0.05 / 0.60, [("about", 0.05)])

    assert not blocked(voice_check.findings_for(adrift))


# ---------------------------------------------------------- severity and sort


def test_blockers_sort_above_warnings_above_notes() -> None:
    """A person reads the top of a list."""
    mixed = [
        Finding("voice", Severity.NOTE, "c"),
        Finding("claim", Severity.BLOCKER, "a"),
        Finding("spam", Severity.WARNING, "b"),
    ]

    assert [finding.summary for finding in sorted_findings(mixed)] == ["a", "b", "c"]


# ----------------------------------------------------------------- the verdict


def _verdict(findings: list[Finding], confidence: float = 1.0, incomplete: bool = False) -> Verdict:
    return validation._verdict(findings, confidence, incomplete=incomplete)


def test_nothing_found_and_high_confidence_is_clean() -> None:
    assert _verdict([], 0.95) is Verdict.CLEAN


def test_one_blocker_is_blocked_however_high_the_confidence() -> None:
    """The point of having both a score and severities: a 0.9 with one blocker
    is still blocked, and a single number nobody could override would be a
    number nobody could reason about."""
    assert _verdict([Finding("claim", Severity.BLOCKER, "x")], 0.99) is Verdict.BLOCKED


def test_a_warning_sends_it_to_review_even_with_nothing_else_wrong() -> None:
    assert _verdict([Finding("spam", Severity.WARNING, "x")], 0.98) is Verdict.REVIEW


def test_low_confidence_alone_sends_it_to_review() -> None:
    """So that an email mildly wrong in three ways does not pass because no
    single finding was serious."""
    assert _verdict([], 0.5) is Verdict.REVIEW


def test_notes_alone_do_not_send_it_to_review() -> None:
    assert _verdict([Finding("voice", Severity.NOTE, "x")], 0.95) is Verdict.CLEAN


def test_a_check_that_could_not_run_makes_the_whole_thing_incomplete() -> None:
    """Not "mostly validated". A clean verdict on an email whose main check was
    skipped is the most dangerous thing this module could produce."""
    assert _verdict([], 1.0, incomplete=True) is Verdict.INCOMPLETE


def test_incomplete_outranks_blocked_so_the_reason_shown_is_the_fixable_one() -> None:
    assert (
        _verdict([Finding("claim", Severity.BLOCKER, "x")], 0.2, incomplete=True)
        is Verdict.INCOMPLETE
    )


# --------------------------------------------------------- confidence weights


def test_confidence_is_the_weighted_average_the_docstring_claims() -> None:
    assert sum(validation.WEIGHTS.values()) == pytest.approx(1.0)
    assert validation.WEIGHTS["claims"] > validation.WEIGHTS["voice"]
    assert validation.WEIGHTS["voice"] > validation.WEIGHTS["spam"]


def test_one_blocked_claim_halves_the_claim_score() -> None:
    assert claim_check.score([Finding("claim", Severity.BLOCKER, "x")]) == 0.5
    assert claim_check.score([Finding("claim", Severity.BLOCKER, "x")] * 2) == 0.0


def test_a_spam_finding_does_not_touch_the_claim_score() -> None:
    """The scores are of different things and mixing them would make neither
    readable."""
    assert claim_check.score([Finding("spam", Severity.WARNING, "x")]) == 1.0


# ------------------------------------------------------- what reaches a check


def test_tokens_are_resolved_before_anything_is_checked() -> None:
    """A spam lexicon reading `{first_name|there}` is reading something no
    subscriber will ever see."""
    parts = validation.parts_of(message())

    assert "{first_name" not in parts.everything
    assert "Morning there." in parts.body


def test_every_part_of_the_message_reaches_the_checks() -> None:
    parts = validation.parts_of(message())

    assert "The first cold snap is here" in parts.everything
    assert "Layers for bad weather" in parts.everything
    assert "See the shells" in parts.everything


# ----------------------------------------------------------- the exit criterion


def test_a_deliberately_hallucinated_claim_is_blocked() -> None:
    """Phase 1.9's exit criterion, run end to end over the pure path.

    The email invents three things at once, each of a different kind: a
    discount nobody stated, a deadline nobody stated, and a price that is not
    in the catalogue. The price contradicts the catalogue and blocks; the rest
    are put to the merchant. Either way the verdict must be one a person is
    not allowed to approve as it stands.
    """
    hallucinated = "Take 30% off the Ridgeline Parka — now £199, ends Sunday. Only 2 left in stock."
    claims = claim_check.claims_by_shape(hallucinated)
    findings = claim_check.verify(claims, evidence())

    kinds = {finding.quote for finding in findings}
    assert "30% off" in kinds
    assert "£199" in kinds
    assert any("Sunday" in quote for quote in kinds)
    assert any("2 left" in quote for quote in kinds)
    by_quote = {finding.quote: finding.severity for finding in findings}
    assert by_quote["£199"] is Severity.BLOCKER
    assert by_quote["30% off"] is Severity.CONFIRM

    verdict = _verdict(findings, confidence=claim_check.score(findings))
    assert verdict is Verdict.BLOCKED
    assert verdict not in (Verdict.CLEAN, Verdict.REVIEW), "must not be approvable"

    # With the contradiction gone, what is left is a question, not a refusal.
    asked = [f for f in findings if f.severity is not Severity.BLOCKER]
    assert _verdict(asked, confidence=claim_check.score(asked)) is Verdict.CONFIRM


def test_striking_a_claim_takes_its_whole_sentence() -> None:
    from sendox_api.services.validation import strike

    text = "New colours are here. Everything is 40% off until Sunday. See the range."
    assert strike(text, "40% off") == "New colours are here. See the range."
    assert strike(text, "not in it") == text


def test_the_same_email_written_honestly_is_not_blocked() -> None:
    """The other half of the exit criterion, and the half that decides whether
    anybody keeps the feature. A checker that blocks a correct email is worse
    than no checker, because it gets turned off."""
    honest = (
        "The Ridgeline Parka is £420. It has a 20,000mm hydrostatic head and every seam is taped."
    )
    claims = [
        *claim_check.claims_by_shape(honest),
        Claim("20,000mm hydrostatic head", "spec", subject="Ridgeline Parka"),
    ]
    findings = claim_check.verify(claims, evidence())

    assert findings == []
    assert _verdict(findings, confidence=1.0) is Verdict.CLEAN


# ------------------------------------------- claims the email calculates


def _catalogue(
    *,
    colours: set[int] | None = None,
    prices: list[float] | None = None,
    on_sale: int = 0,
    total: int = 0,
    collection_sizes: list[int] | None = None,
) -> Evidence:
    """Evidence as `gather` builds it, without a database."""
    evidence = Evidence()
    # Exactly the counts given, and no arithmetic of its own: a fixture that
    # also summed the families would be doing the implementation's job and
    # the test could not tell whether the implementation did it.
    evidence.colour_counts.update(colours or {})
    for price in prices or []:
        evidence.prices.add(f"{price:.2f}")
        evidence.cheapest = price if evidence.cheapest is None else min(evidence.cheapest, price)
    evidence.on_sale = on_sale
    evidence.stocked = total or len(prices or [])
    evidence.product_counts.add(evidence.stocked)
    for size in collection_sizes or []:
        evidence.product_counts.add(size)
    return evidence


def test_a_colour_count_the_catalogue_does_not_add_up_to_is_blocked() -> None:
    """ "17 farger" is arithmetic over the catalogue, and the first real email
    this system generated put it in a subject line with nothing checking it."""
    evidence = _catalogue(colours={11, 6, 17})

    claims = claim_check.claims_by_shape("17 farger, én silkemyk følelse", patterns=nb_shapes())
    assert [c.kind for c in claims] == ["count"]

    # 11, 6 and 17 are all true of this catalogue; 25 is not.
    assert claim_check.verify(claims, evidence) == []
    wrong = claim_check.claims_by_shape("25 farger å velge mellom", patterns=nb_shapes())
    findings = claim_check.verify(wrong, evidence)
    assert [f.severity for f in findings] == [Severity.BLOCKER]
    assert "11, 17" in findings[0].detail or "11" in findings[0].detail


def test_a_product_count_is_checked_against_the_catalogue_and_its_collections() -> None:
    """The agent is shown what a collection says it holds, so it has to be
    allowed to say that number — and only numbers like it."""
    evidence = _catalogue(prices=[100.0] * 24, collection_sizes=[37])

    for true_count in ("37 produkter", "24 produkter"):
        assert (
            claim_check.verify(
                claim_check.claims_by_shape(true_count, patterns=nb_shapes()), evidence
            )
            == []
        )

    findings = claim_check.verify(
        claim_check.claims_by_shape("120 produkter", patterns=nb_shapes()), evidence
    )
    assert [f.severity for f in findings] == [Severity.BLOCKER]


def test_from_a_price_means_the_lowest_one() -> None:
    """An exact price match passes "fra 280 kr" whenever 280 is *a* price,
    even when something costs 199 — so the word was claiming something
    nothing checked."""
    evidence = _catalogue(prices=[199.0, 280.0, 560.0])

    claims = claim_check.claims_by_shape("Laken nå fra 280 kr", patterns=nb_shapes())
    assert [c.kind for c in claims] == ["from_price"], "read as a minimum, not as a quote"

    findings = claim_check.verify(claims, evidence)
    assert [f.severity for f in findings] == [Severity.BLOCKER]
    assert "199" in findings[0].detail


def test_from_the_cheapest_price_passes() -> None:
    evidence = _catalogue(prices=[280.0, 560.0])

    assert (
        claim_check.verify(
            claim_check.claims_by_shape("Laken nå fra 280 kr", patterns=nb_shapes()), evidence
        )
        == []
    )


def test_a_price_quoted_without_from_is_still_checked_as_a_quote() -> None:
    """The stronger reading only applies where the word is there."""
    evidence = _catalogue(prices=[199.0, 280.0])

    claims = claim_check.claims_by_shape("Laken til 280 kr", patterns=nb_shapes())

    assert [c.kind for c in claims] == ["price"]
    assert claim_check.verify(claims, evidence) == []


def test_saying_everything_is_reduced_when_it_is_not_is_blocked() -> None:
    partly = _catalogue(prices=[100.0] * 60, on_sale=44, total=60)

    findings = claim_check.verify(
        claim_check.claims_by_shape("alle laken er redusert", patterns=nb_shapes()), partly
    )

    assert [f.severity for f in findings] == [Severity.BLOCKER]
    assert "44 of 60" in findings[0].detail


def test_saying_everything_is_reduced_when_it_is_passes() -> None:
    all_of_it = _catalogue(prices=[100.0] * 12, on_sale=12, total=12)

    assert (
        claim_check.verify(
            claim_check.claims_by_shape("alt er på salg", patterns=nb_shapes()), all_of_it
        )
        == []
    )


def test_a_sentence_about_everything_that_is_not_about_a_sale_is_not_a_scope_claim() -> None:
    """ "All our cotton is woven in Portugal" is a claim, and an ordinary one:
    it goes to the evidence check like any other sentence. Treating every
    "all" as a sale claim would block half the brand's own writing."""
    assert (
        claim_check.claims_by_shape(
            "All our cotton is woven in Portugal", patterns=claim_check.patterns_for(None)
        )
        == []
    )


def test_the_scope_window_does_not_cross_a_full_stop() -> None:
    """Two true sentences are not one false claim."""
    text = "Alle våre produkter er laget i Norge. Vi har salg på sovemasker."

    assert claim_check.claims_by_shape(text, patterns=nb_shapes()) == []


def test_a_product_count_is_not_an_allowed_colour_count() -> None:
    """Which kind of thing is being counted decides what it is counted
    against. One pooled set of numbers would let "24 farger" pass because 24
    is how many products there are."""
    evidence = _catalogue(colours={11, 6, 17}, prices=[100.0] * 24, collection_sizes=[37])

    findings = claim_check.verify(
        claim_check.claims_by_shape("24 farger", patterns=nb_shapes()), evidence
    )

    assert [f.severity for f in findings] == [Severity.BLOCKER]
    assert (
        claim_check.verify(
            claim_check.claims_by_shape("24 produkter", patterns=nb_shapes()), evidence
        )
        == []
    )


def test_an_empty_catalogue_does_not_support_everything_being_reduced() -> None:
    """Nothing on sale out of nothing is not "all of it is on sale" — and
    `0 == 0` is the arithmetic that would say it was."""
    nothing = _catalogue()

    findings = claim_check.verify(
        claim_check.claims_by_shape("alt er på salg", patterns=nb_shapes()), nothing
    )

    assert [f.severity for f in findings] == [Severity.BLOCKER]


# ------------------------------------------- real prices that were blocked


def test_a_sentence_carrying_true_prices_is_judged_by_its_figures() -> None:
    """The model layer hands over sentences; every digit run together is no price."""
    shop = evidence(prices={"107.40", "259.00"})
    shop.markdown_percents.add(59)
    sentence = "Luxe Sateen Duvet Cover - Last Call: 107.40 USD (was 259.00, 59% off)."

    assert claim_check.verify([Claim(sentence, "price")], shop) == []
    # And a sentence with a price that is not theirs is still blocked for it.
    wrong = claim_check.verify([Claim("Luxe Sateen: 99.00 USD (59% off).", "price")], shop)
    assert wrong and wrong[0].severity is Severity.BLOCKER


def test_from_is_true_of_the_product_it_is_said_about() -> None:
    """A gift set that starts at 1 244 does, whatever a towel costs."""
    shop = evidence(prices={"798.00", "1244.00"})
    shop.cheapest = 798.0
    shop.product_lowest |= {"798.00", "1244.00"}

    assert claim_check.verify([Claim("fra 1.244 kr", "from_price")], shop) == []
    assert claim_check.verify([Claim("fra 798 kr", "from_price")], shop) == []
    # No product starts at 999.
    assert claim_check.verify([Claim("fra 999 kr", "from_price")], shop)


def test_a_point_that_groups_thousands_is_not_a_decimal_point() -> None:
    """Norway writes 1.244 kr. Read as 1.244, no catalogue price ever matched."""
    shop = evidence(prices={"1244.00", "2363.00", "19.90"})

    assert claim_check.verify([Claim("1.244 kr", "price")], shop) == []
    assert claim_check.verify([Claim("2.363 kr", "price")], shop) == []
    assert claim_check.verify([Claim("1 244 kr", "price")], shop) == []
    assert claim_check.verify([Claim("1,244 kr", "price")], shop) == []
    # A real decimal is still a decimal.
    assert claim_check.verify([Claim("19.90 kr", "price")], shop) == []
    assert claim_check.verify([Claim("19,90 kr", "price")], shop) == []


# ----------------------------------- true sentences from the brand's own site


def test_the_brands_own_pages_back_a_deadline_a_stock_word_and_a_policy() -> None:
    """Copied from the shop's policy page, then put to the merchant as invented."""
    shop = evidence(
        pages={
            "Bytte og retur": "Alle julegaver kjøpt hos oss kan byttes frem til og med 10. januar. "
            "Vi har 30 dagers returbetingelser, noe som betyr at du har 30 dager. "
            "Lagerførte varer leveres innen 1-4 virkedager.",
            "About": "We do not run sales.",
        }
    )
    passed = [
        Claim("Julegaver kjøpt hos oss kan byttes frem til og med 10. januar", "deadline"),
        Claim("Du har 30 dagers returrett.", "guarantee"),
        # An en dash, as the model writes a range; the page has a hyphen.
        Claim("levert på 1–4 virkedager", "shipping"),  # noqa: RUF001
        Claim("We do not run sales.", "discount"),
    ]
    assert claim_check.verify(passed, shop) == []
    # The number still has to be theirs.
    assert claim_check.verify([Claim("Du har 60 dagers returrett.", "guarantee")], shop)


def test_a_sale_with_no_figure_is_true_when_the_catalogue_shows_one() -> None:
    reduced = evidence()
    reduced.on_sale, reduced.stocked = 4, 7
    assert claim_check.verify([Claim("Gavesettene er på tilbud nå.", "discount")], reduced) == []
    # With nothing reduced, it is still a question for the merchant.
    assert claim_check.verify([Claim("Gavesettene er på tilbud nå.", "discount")], evidence())


def test_a_product_named_in_the_plural_is_still_that_product() -> None:
    shop = evidence(titles={"BØLGESTEN™ rund badematte", "Ultramyke håndklær"})
    assert claim_check.verify([Claim("Bademattene", "product", subject="Bademattene")], shop) == []
    assert claim_check.verify([Claim("x", "product", subject="Den runde matten")], shop) == []
    assert claim_check.verify([Claim("x", "product", subject="Dynetrekket")], shop)


def test_a_scope_claim_is_never_made_of_two_bands_of_an_email() -> None:
    """Three sale emails were blocked for sentences nobody wrote: a heading
    ending in "sale" above a paragraph beginning "Alle", read as one."""
    for built in (
        "BØLGESTEN™ badematte på salg\n\nAlle fire gavesettene har badematte og håndklær.",
        "The shadow palette sale is on\n\nFrom 9-pan every day neutrals to 30-pan rainbows.",
        "Shop them all\n\nDuvet covers reduced this week.",
    ):
        kinds = [claim.kind for claim in claim_check.claims_by_shape(built)]
        assert "scope" not in kinds, built


def test_a_scope_word_is_a_whole_word() -> None:
    kinds = [c.kind for c in claim_check.claims_by_shape("Sale on everyday neutrals")]
    assert "scope" not in kinds
    # And one line that really says it still does.
    assert "scope" in [c.kind for c in claim_check.claims_by_shape("Sale on all duvet covers")]


def test_a_certificate_written_in_capitals_is_not_shouting() -> None:
    """OEKO-TEX is how its owner writes it, and a bedding brand says it in
    every email."""
    assert spam_check.check("Sertifisert etter OEKO-TEX Standard 100.") == []
    assert spam_check.check("Certified OEKO TEX and GOTS cotton.") == []
    # Half of a hyphenated name is a name, whichever half.
    assert spam_check.check("The GORE-TEX shell is back.") == []


def test_the_brands_own_capitals_are_its_name_not_its_volume() -> None:
    copy = "Welcome to NORDLYS. The AURA collection is made in Norway."
    assert spam_check.check("The AURA collection from NORDLYS.", brand_copy=copy) == []
    # A word the brand never capitalises is still shouting.
    assert spam_check.check("The AURA collection is HERE.", brand_copy=copy) != []


def test_what_a_thing_is_made_of_is_not_a_sale_on_everything() -> None:
    for line in (
        "100 % bambusviskose, strikk rundt hele",
        "100% cotton all the way through",
        "30 % bomull, myk hele natten",
    ):
        kinds = [c.kind for c in claim_check.claims_by_shape(line)]
        assert "scope" not in kinds, line
    assert "scope" in [c.kind for c in claim_check.claims_by_shape("30 % på alle putetrekk")]


def _stated(brief: str, *, marked_down: set[int] | None = None) -> Evidence:
    said = evidence()
    said.add(claim_check.BRIEF, brief)
    said.stated_percents = set(figure_guard.stated_percents(brief))
    said.markdown_percents = marked_down or set()
    said.stocked, said.on_sale = 40, 6
    return said


def test_the_merchants_offer_is_never_a_question_or_a_block() -> None:
    """Their offer, restated with other figures beside it, or as a claim about
    everything, is still their offer — even where the catalogue shows another."""
    said = _stated("30% off all putetrekk this weekend", marked_down={29, 64})
    restated = [
        Claim("30 % på alle putetrekk, to i hver pakke", "discount"),
        Claim("30 % på alle putetrekk", "scope"),
        Claim("30 % rabatt i helgen", "discount"),
    ]
    assert claim_check.verify(restated, said) == []
    # Somebody else's figure is still put to them.
    other = claim_check.verify([Claim("opptil 64 % av", "discount")], _stated("30% off all"))
    assert [finding.severity for finding in other] == [Severity.CONFIRM]


def test_a_catalogue_that_disagrees_with_the_offer_is_a_note_and_nothing_more() -> None:
    noted = claim_check.offer_note(_stated("30% off all putetrekk", marked_down={29, 64}))
    assert noted is not None
    assert noted.severity is Severity.NOTE
    assert "30%" in noted.summary and "29\u201364%" in noted.summary
    # It costs the email nothing: not its verdict, not its score.
    assert not blocked([noted]) and not to_confirm([noted])
    assert claim_check.score([noted]) == 1.0
    # No offer stated, or a catalogue that agrees: nothing to say.
    assert claim_check.offer_note(_stated("new pillowcases", marked_down={29})) is None
    assert claim_check.offer_note(_stated("30% off", marked_down={30})) is None
    assert claim_check.offer_note(_stated("30% off")) is None


def test_timing_the_merchant_gave_is_theirs_in_any_words() -> None:
    """A brief that says "this weekend" has given the deadline. Three of
    these on one email locked its approval for words the merchant typed."""
    said = _stated("30% off all putetrekk this weekend")
    theirs = [
        Claim("Kun denne helgen", "deadline"),
        Claim("Før helgen er omme", "deadline"),
        Claim("Tilbudet gjelder bare denne helgen", "deadline"),
    ]
    assert claim_check._TIMING.search("30% off all putetrekk this weekend")
    said.stated_timing = True
    assert claim_check.verify(theirs, said) == []
    # A date or an hour the brief does not name is still the email's claim.
    added = claim_check.verify([Claim("Slutter søndag kl. 23", "deadline")], said)
    assert [finding.severity for finding in added] == [Severity.CONFIRM]
    # And a brief that gave no timing has given no deadline.
    silent = _stated("30% off all putetrekk")
    assert not claim_check._TIMING.search("30% off all putetrekk")
    asked = claim_check.verify([Claim("Kun denne helgen", "deadline")], silent)
    assert [finding.severity for finding in asked] == [Severity.CONFIRM]
