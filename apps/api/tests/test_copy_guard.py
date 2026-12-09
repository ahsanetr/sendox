"""Nothing unfinished reaches a draft: no gaps, no bare tokens, no notes to self."""

from __future__ import annotations

from typing import Any

import pytest

from sendox_api.design.spec import EmailSpec
from sendox_api.services import copy_guard, copywriter, designer


@pytest.mark.parametrize(
    "text",
    [
        "Salget er i gang. [RABATT]",
        "Save <discount> this week.",
        "Up to XX% off everything.",
        "Ends on ___ at midnight.",
        "Lorem ipsum dolor sit amet.",
        "TODO: add the terms.",
        "Insert the offer here.",
        "Vilkår for salget fylles inn av butikken.",
        "Hi {first_nam}, welcome.",
        "Hi {nickname|friend}, welcome.",
    ],
)
def test_a_gap_is_recognised_in_every_spelling(text: str) -> None:
    assert copy_guard.problems(text)


@pytest.mark.parametrize(
    "text",
    [
        "Hi {first_name|there}, the colours are here.",
        "Sizes S to XXL, in 12 colours.",
        "Unsubscribe: {unsubscribe_url}",
        "30% off until Sunday — code JUL.",
        "Our to-do list for autumn: sleep more.",
        "Todo el mundo duerme mejor.",
    ],
)
def test_finished_copy_is_left_alone(text: str) -> None:
    assert copy_guard.problems(text) == []
    assert copy_guard.clean(text) == (text, [])


def test_a_known_token_with_no_fallback_is_given_one() -> None:
    assert copy_guard.clean("Hi {first_name}, welcome.") == ("Hi {first_name|there}, welcome.", [])


def test_the_sentence_with_the_gap_goes_and_the_rest_stays() -> None:
    cleaned, found = copy_guard.clean("The sale is on. Save [RABATT] until [DATO]. See the range.")
    assert cleaned == "The sale is on. See the range."
    assert found == ["[RABATT]", "[DATO]"]
    assert copy_guard.clean("[RABATT]")[0] == ""


def test_a_draft_is_finished_before_it_is_stored() -> None:
    parsed: dict[str, Any] = {
        "subject_variants": ["The sale is on", "Save [RABATT] today"],
        "preheader": "Hi {first_name}. TODO write this.",
        "body": {"hook": "They are here.", "value": "Up to XX% off. The range is wider."},
        "cta": {"label": "Shop now"},
    }
    removed = copywriter._finished(parsed)

    assert parsed["subject_variants"] == ["The sale is on"]
    assert parsed["preheader"] == "Hi {first_name|there}."
    assert parsed["body"]["value"] == "The range is wider."
    assert removed and copy_guard.problems_within(parsed) == []


def test_a_draft_with_nothing_but_gaps_for_subjects_is_not_stored() -> None:
    with pytest.raises(copy_guard.UnfinishedCopy):
        copywriter._finished({"subject_variants": ["[SUBJECT]"], "preheader": "", "body": {}})


def test_a_designed_email_is_finished_in_place_and_its_addresses_are_untouched() -> None:
    spec = EmailSpec.model_validate(
        {
            "title": "The sale",
            "sections": [
                {"block": "offer_recap", "eyebrow": "[RABATT]", "detail": "On now. Ends [DATO]."},
                {
                    "block": "closing_cta",
                    "heading": "See the range",
                    "button": {"label": "Shop", "url": "{view_in_browser_url}"},
                },
                {"block": "fine_print", "text": "[Vilkår for salget fylles inn av Louvera]"},
            ],
        }
    )
    notes = designer._finish(spec)

    recap, cta, fine = spec.sections
    assert recap.eyebrow == "" and recap.detail == "On now."  # type: ignore[union-attr]
    assert cta.button.url == "{view_in_browser_url}"  # type: ignore[union-attr]
    assert fine.text == ""  # type: ignore[union-attr]
    assert notes and "unfinished" in notes[0]


def test_the_last_check_refuses_what_got_past() -> None:
    with pytest.raises(copy_guard.UnfinishedCopy, match=r"\[RABATT\]"):
        copy_guard.insist({"sections": [{"block": "x", "eyebrow": "[RABATT]"}]}, "the email")
    copy_guard.insist({"sections": [{"block": "x", "url": "{anything}"}]}, "the email")
