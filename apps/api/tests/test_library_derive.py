"""The tag vocabulary and the flags, which are the parts with no model in them.

The derivation itself is a model call and is exercised end to end against a
real batch. What can be pinned here is everything around it: that a correct
answer in different words is kept, that a wrong one is dropped rather than
stored, and that each flag fires on the thing it names.
"""

from __future__ import annotations

import pytest

from sendox_api.services import library_derive as derive
from sendox_api.services import library_tags as tags


@pytest.mark.parametrize(
    ("said", "meant"),
    [
        ("sale", "sale"),
        ("Sale", "sale"),
        ("promotion", "sale"),
        ("clearance", "sale"),
        ("New Arrival", "launch"),
        ("product_launch", "launch"),
        ("restock", "back-in-stock"),
        ("abandoned cart", "cart-abandonment"),
        ("gift", "gift-occasion"),
        ("VIP", "early-access"),
    ],
)
def test_an_email_type_in_other_words_is_still_understood(said: str, meant: str) -> None:
    assert tags.nearest(said, tags.EMAIL_TYPES) == meant


@pytest.mark.parametrize(
    ("said", "meant"),
    [
        ("beauty", "beauty"),
        ("cosmetics", "beauty"),
        ("skincare", "beauty"),
        ("bedding", "home-textiles"),
        ("linens", "home-textiles"),
        ("candles", "home-fragrance"),
        ("fashion", "apparel"),
        ("sportswear", "activewear"),
        ("vitamins", "supplements"),
    ],
)
def test_an_industry_in_other_words_is_still_understood(said: str, meant: str) -> None:
    assert tags.nearest(said, tags.INDUSTRIES) == meant


def test_a_tag_that_means_nothing_to_us_is_dropped_rather_than_guessed() -> None:
    """Empty shows up in review as something to set. A plausible wrong value
    is one nobody looks at twice."""
    assert tags.nearest("vibes", tags.EMAIL_TYPES) == ""
    assert tags.nearest("", tags.INDUSTRIES) == ""


def test_the_vocabulary_is_in_the_prompt_the_model_is_given() -> None:
    """If a value is added to the list and not to the description, the model
    can never choose it."""
    described = tags.describe()

    for value in tags.EMAIL_TYPES + tags.INDUSTRIES + tags.LAYOUT_PATTERNS:
        assert value in described, value


def spec_with(*blocks: str) -> dict[str, object]:
    sections: list[dict[str, object]] = []
    for block in blocks:
        # Required fields per block, read off the models: `hero_overlay` needs
        # an image and a headline, `closing_cta` needs a heading. A helper that
        # omits them builds an invalid spec, and then every flag assertion is
        # really asserting `no_spec`.
        if block == "lifestyle_image":
            sections.append({"block": block, "image_url": "/x.png"})
        elif block == "hero_overlay":
            sections.append({"block": block, "image_url": "/h.png", "headline": "A headline"})
        elif block == "closing_cta":
            sections.append({"block": block, "heading": "One last thing"})
        elif block == "letter_text":
            sections.append({"block": block, "body": "some words"})
        elif block == "section_intro":
            sections.append({"block": block, "heading": "A heading"})
        else:
            sections.append({"block": block})
    return {"title": "A subject", "preview": "", "sections": sections}


def test_an_email_that_is_one_big_picture_is_flagged() -> None:
    """Worth keeping, and worth knowing about: there is almost nothing in it
    for the agent to learn."""
    found = derive.flags(
        derived=derive.Derived(spec=spec_with("logo_header", "lifestyle_image"), why_it_works="p"),
        rendered_html="<html></html>",
        missing_images=0,
        picture_only=False,
        existing_shapes={},
        brand_counts={},
        industry_counts={},
    )

    assert [item["code"] for item in found] == ["one_big_image"]


def test_an_email_with_words_in_it_is_not_flagged_as_a_picture() -> None:
    found = derive.flags(
        derived=derive.Derived(
            spec=spec_with("logo_header", "lifestyle_image", "letter_text", "closing_cta"),
            why_it_works="p",
        ),
        rendered_html="<html></html>",
        missing_images=0,
        picture_only=False,
        existing_shapes={},
        brand_counts={},
        industry_counts={},
    )

    assert found == []


def test_a_spec_that_is_not_a_spec_is_flagged_and_nothing_else_is_judged() -> None:
    found = derive.flags(
        derived=derive.Derived(spec={"nonsense": True}, why_it_works="p"),
        rendered_html="",
        missing_images=0,
        picture_only=False,
        existing_shapes={"louvera-farsdag": ["logo_header"]},
        brand_counts={},
        industry_counts={},
    )

    codes = [item["code"] for item in found]
    assert codes == ["no_spec"]


def test_the_same_shape_as_something_in_the_library_is_a_duplicate() -> None:
    shape = ["logo_header", "hero_overlay", "letter_text", "closing_cta", "footer"]
    found = derive.flags(
        derived=derive.Derived(spec=spec_with(*shape), why_it_works="p"),
        rendered_html="<html></html>",
        missing_images=0,
        picture_only=False,
        existing_shapes={"louvera-farsdag": shape},
        brand_counts={},
        industry_counts={},
    )

    assert [item["code"] for item in found] == ["duplicate"]
    assert "louvera-farsdag" in found[0]["detail"]


def test_a_brand_the_library_is_already_full_of_is_flagged() -> None:
    found = derive.flags(
        derived=derive.Derived(
            spec=spec_with("logo_header", "letter_text", "footer"),
            why_it_works="p",
            source_brand="Bosant",
            industry="home-textiles",
        ),
        rendered_html="<html></html>",
        missing_images=0,
        picture_only=False,
        existing_shapes={},
        brand_counts={"Bosant": 7},
        industry_counts={"home-textiles": 13},
    )

    codes = [item["code"] for item in found]
    assert "brand_over_represented" in codes
    assert "industry_over_represented" in codes


def test_a_missing_image_is_a_flag_and_not_a_failure() -> None:
    found = derive.flags(
        derived=derive.Derived(
            spec=spec_with("logo_header", "letter_text", "footer"), why_it_works="p"
        ),
        rendered_html="<html></html>",
        missing_images=3,
        picture_only=True,
        existing_shapes={},
        brand_counts={},
        industry_counts={},
    )

    codes = [item["code"] for item in found]
    assert codes == ["image_missing", "picture_only"]
    assert "3 image" in found[0]["detail"]


def test_a_reference_with_no_principle_is_flagged() -> None:
    """`why_it_works` is the field the whole taste argument rests on."""
    found = derive.flags(
        derived=derive.Derived(spec=spec_with("logo_header", "letter_text", "footer")),
        rendered_html="<html></html>",
        missing_images=0,
        picture_only=False,
        existing_shapes={},
        brand_counts={},
        industry_counts={},
    )

    assert [item["code"] for item in found] == ["no_principle"]


def test_the_stand_in_kit_belongs_to_nobody() -> None:
    """Rendering the derived spec in the source brand's colours would be a
    better-looking comparison and a worse test."""
    assert derive.neutral_kit().name == "Reference"
