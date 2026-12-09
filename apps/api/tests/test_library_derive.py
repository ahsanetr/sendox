"""The tag vocabulary and the flags, which are the parts with no model in them.

The derivation itself is a model call and is exercised end to end against a
real batch. What can be pinned here is everything around it: that a correct
answer in different words is kept, that a wrong one is dropped rather than
stored, and that each flag fires on the thing it names.
"""

from __future__ import annotations

import pytest

from sendox_api.design.spec import EmailSpec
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


# --------------------------------- the shapes a model gets slightly wrong


def test_a_section_nested_under_props_is_lifted() -> None:
    """The importer asked for a flat `EmailSpec` while showing the design
    plan's vocabulary, so twenty-three of twenty-eight files came back with
    every field one level too deep."""
    lifted = derive.flatten_sections(
        {"sections": [{"block": "hero_overlay", "props": {"headline": "H", "image_url": ""}}]}
    )

    assert lifted["sections"][0] == {"block": "hero_overlay", "headline": "H", "image_url": ""}


def test_a_button_given_as_a_string_becomes_a_button() -> None:
    """`"SHOP NOW"` has one obvious reading, and rejecting the whole email
    over it costs another vision call."""
    fixed = derive.coerce_sections(
        {"sections": [{"block": "closing_cta", "heading": "Last chance", "button": "Buy"}]}
    )

    assert fixed["sections"][0]["button"] == {"label": "Buy", "url": ""}


def test_a_literal_outside_its_list_falls_back_to_the_default() -> None:
    """`align: "center"` where only top and bottom exist: the field is
    optional, so the default beats discarding the description."""
    fixed = derive.coerce_sections(
        {
            "sections": [
                {"block": "hero_overlay", "image_url": "", "headline": "H", "align": "center"}
            ]
        }
    )

    assert "align" not in fixed["sections"][0]
    assert EmailSpec.model_validate({"title": "t", "sections": fixed["sections"]})


def test_a_string_where_a_boolean_belongs_is_read_as_one() -> None:
    fixed = derive.coerce_sections(
        {"sections": [{"block": "closing_cta", "heading": "H", "pill": "true"}]}
    )

    assert fixed["sections"][0]["pill"] is True


def test_a_block_that_does_not_exist_is_dropped_not_kept() -> None:
    """Keeping it only fails the whole spec later."""
    fixed = derive.coerce_sections(
        {"sections": [{"block": "logo_header"}, {"block": "carousel", "slides": 3}]}
    )

    assert [section["block"] for section in fixed["sections"]] == ["logo_header"]


def test_a_field_the_block_does_not_have_is_dropped() -> None:
    fixed = derive.coerce_sections(
        {"sections": [{"block": "logo_header", "headline": "not a field here"}]}
    )

    assert fixed["sections"][0] == {"block": "logo_header"}


def test_the_vocabulary_states_the_shape_of_every_field() -> None:
    """Field names alone produced `button: "SHOP NOW"` and `pill: "true"`."""
    described = derive.blocks_for_import()

    assert "{label: text, url: text}" in described
    assert 'one of "top" | "bottom"' in described
    assert "true or false" in described
    # And it still says what a section is, which is the thing that was wrong.
    assert "no `props`" in described


def test_a_height_that_is_a_word_is_dropped_for_the_default() -> None:
    """`height: "medium"` is a real intention `mj-hero` cannot express, and
    MJML refuses the whole document over it — three valid specs came back
    `does_not_render` for this one attribute."""
    fixed = derive.coerce_sections(
        {
            "sections": [
                {
                    "block": "hero_overlay",
                    "image_url": "/x.png",
                    "headline": "H",
                    "height": "medium",
                }
            ]
        }
    )

    assert "height" not in fixed["sections"][0]
    assert EmailSpec.model_validate({"title": "t", "sections": fixed["sections"]})


def test_a_real_css_length_is_kept() -> None:
    fixed = derive.coerce_sections(
        {
            "sections": [
                {"block": "hero_overlay", "image_url": "/x.png", "headline": "H", "height": "420px"}
            ]
        }
    )

    assert fixed["sections"][0]["height"] == "420px"


def test_the_vocabulary_warns_against_a_word_where_a_length_belongs() -> None:
    assert '"420px"' in derive.blocks_for_import()


def test_a_render_failure_says_what_the_compiler_refused() -> None:
    """ "Did not compile" on its own sends a reviewer looking at a spec that is
    almost entirely fine."""
    found = derive.flags(
        derived=derive.Derived(spec=spec_with("logo_header", "letter_text"), why_it_works="p"),
        rendered_html="",
        render_errors=["ValidationError: Line 54 (mj-hero) — Attribute height has invalid value"],
        missing_images=0,
        picture_only=False,
        existing_shapes={},
        brand_counts={},
        industry_counts={},
    )

    assert found[0]["code"] == "does_not_render"
    assert "mj-hero" in found[0]["detail"]


def test_a_nested_list_past_its_ceiling_is_trimmed_not_refused() -> None:
    """The repairs were written for a section's own keys, and the full batch
    found the gap one level down: two Bosant emails came back with seven and
    eight products inside a `grouped_product_grid` group, where four are
    allowed, and the whole spec was refused over it."""
    fixed = derive.coerce_sections(
        {
            "sections": [
                {
                    "block": "grouped_product_grid",
                    "groups": [
                        {
                            "heading": "Bambus",
                            "products": [{"product_id": f"p{index}"} for index in range(8)],
                        }
                    ],
                }
            ]
        }
    )

    assert len(fixed["sections"][0]["groups"][0]["products"]) == 4
    assert EmailSpec.model_validate({"title": "t", "sections": fixed["sections"]})


def test_a_long_string_inside_a_nested_object_is_trimmed() -> None:
    """Bioniq's `products[0].meta` ran to 140 characters against a limit of
    120 — the truncation already existed, and only looked at the top level."""
    fixed = derive.coerce_sections(
        {
            "sections": [
                {
                    "block": "product_card_stack",
                    "products": [{"product_id": "coq10", "meta": "CoQ10 " + "x" * 200}],
                }
            ]
        }
    )

    assert len(fixed["sections"][0]["products"][0]["meta"]) == 120
    assert EmailSpec.model_validate({"title": "t", "sections": fixed["sections"]})
