"""The composer: designing an email rather than choosing one.

Everything here is the deterministic half — selection, the anti-copy check,
and turning a plan plus copy into a spec. The model calls are exercised by
`scripts`-style runs against a real workspace, because what they produce is a
judgement and a test that asserts a judgement is a test that fails whenever
the model gets better.
"""

from __future__ import annotations

import pytest

from sendox_api.design import composer
from sendox_api.design import plan as plan_module
from sendox_api.design.inspiration import Candidate, jaccard, select, tokenise
from sendox_api.design.kit import BrandKit
from sendox_api.design.plan import DesignPlan, TooClose
from sendox_api.design.references import REFERENCES
from sendox_api.design.spec import BY_BLOCK
from sendox_api.models import BrandAsset


def candidate(slug: str, text: str) -> Candidate:
    return Candidate(
        slug=slug, name=slug, description=text, kind="reference", tokens=tokenise(text)
    )


# --------------------------------------------------------------- selection


def test_the_moodboard_is_not_six_versions_of_one_idea() -> None:
    """The failure this exists to prevent.

    A sale brief is closest to every sale entry, so a plain top-six hands the
    model six discount grids and the only thing it can design from that is a
    seventh discount grid.
    """
    pool = [
        candidate("grid-a", "discount sale percent off products grid price"),
        candidate("grid-b", "discount sale percent off products grid price"),
        candidate("grid-c", "discount sale percent off products grid price"),
        candidate("letter", "a written note from the founder, no products, personal story"),
        candidate("lookbook", "full bleed photography lifestyle texture no price"),
    ]
    picked = [c.slug for c in select(pool, "sale discount percent off", k=3)]

    assert picked[0].startswith("grid")
    assert any(slug in ("letter", "lookbook") for slug in picked), picked


def test_the_most_relevant_entry_is_always_first() -> None:
    """Diversity re-ranks what follows; it does not overrule the best match."""
    pool = [
        candidate("exact", "early access password vip subscribers"),
        candidate("other", "recipe ingredients kitchen"),
    ]
    assert select(pool, "early access password vip")[0].slug == "exact"


def test_an_empty_library_selects_nothing_rather_than_raising() -> None:
    assert select([], "anything") == []


def test_relevance_ignores_words_every_entry_shares() -> None:
    """`email`, `brand` and `customer` are in everything and separate nothing."""
    assert "email" not in tokenise("a marketing email for the brand")
    assert "marketing" in tokenise("a marketing email for the brand")


def test_two_entries_with_nothing_in_common_score_zero() -> None:
    assert jaccard(tokenise("sale discount"), tokenise("recipe kitchen")) == 0.0


# --------------------------------------------------------------- anti-copy


def plan_of(*blocks: str) -> DesignPlan:
    """A plan drawing on two references, so only the rule under test fires.

    `check` enforces two things — similarity, and the floor of two
    references — and a fixture that trips the second tells you nothing
    about the first.
    """
    sources = ["ref-one", "ref-two"]
    return DesignPlan(
        idea="a plan",
        sections=[  # type: ignore[arg-type]
            {
                "block": block,
                "purpose": "because",
                "borrowed_from": {"reference": sources[index % len(sources)]},
            }
            for index, block in enumerate(blocks)
        ],
    )


def test_a_plan_that_reproduces_a_reference_is_refused() -> None:
    """The whole point of the library is ideas, not skeletons."""
    farsdag = REFERENCES["louvera-farsdag"]
    copied = plan_of(*[section.block for section in farsdag.sections])

    with pytest.raises(TooClose) as caught:
        plan_module.check(copied, REFERENCES)

    assert caught.value.slug == "louvera-farsdag"
    assert caught.value.score == 1.0
    # The message has to be actionable. "Rejected" on its own gets the same
    # design back on the next attempt.
    assert "recombine" in str(caught.value).lower()


def test_a_plan_that_merely_shares_some_blocks_is_allowed() -> None:
    """Every email has a logo and a footer. Sharing furniture is not copying."""
    mixed = plan_of(
        "logo_header",
        "letter_text",
        "numbered_steps",
        "code_box",
        "lifestyle_image",
        "fine_print",
        "footer",
    )
    plan_module.check(mixed, REFERENCES)


def test_similarity_is_measured_on_order_not_only_membership() -> None:
    """Two emails with the same blocks in a different order are different
    emails — the reader experiences a sequence, not a set."""
    forward = ["hero_overlay", "letter_text", "product_grid_2", "footer"]
    backward = ["footer", "product_grid_2", "letter_text", "hero_overlay"]
    assert plan_module.similarity(forward, forward) == 1.0
    assert plan_module.similarity(forward, backward) < 0.6


def test_the_references_a_plan_drew_on_exclude_its_own_inventions() -> None:
    design = DesignPlan(
        idea="a plan",
        sections=[  # type: ignore[arg-type]
            {"block": "logo_header", "purpose": "p", "borrowed_from": {"reference": "a"}},
            {"block": "hero_overlay", "purpose": "p", "borrowed_from": {"reference": "original"}},
            {"block": "footer", "purpose": "p", "borrowed_from": {"reference": "a"}},
            {"block": "letter_text", "purpose": "p", "borrowed_from": {"reference": "b"}},
        ],
    )
    assert design.references == ["a", "b"]


# ----------------------------------------------------- plan plus copy to spec


def kit() -> BrandKit:
    return BrandKit(name="Test", site_url="https://shop.test")


def kit_with_reassurances() -> BrandKit:
    from sendox_api.design.kit import Usp

    return kit().model_copy(update={"usps": [Usp(lead="Norsk lager"), Usp(lead="Åpent kjøp")]})


def test_a_written_button_label_becomes_a_button() -> None:
    """The writer returns words; a Button needs words and a destination.

    Every email with a call to action failed validation on this before the
    label was coerced — a string where the block wanted a model.
    """
    design = DesignPlan(
        idea="idea",
        sections=[  # type: ignore[arg-type]
            {
                "block": "closing_cta",
                "purpose": "close",
                "copy": [{"name": "heading", "intent": "x"}, {"name": "button", "intent": "y"}],
            },
            {"block": "footer", "purpose": "legal"},
            {"block": "logo_header", "purpose": "mark"},
        ],
    )
    spec = composer.to_spec(
        design,
        {"s1.heading": "Shop the sale", "s1.button": "Shop now"},
        kit(),
        product_ids={},
    )
    section = spec.sections[0]
    assert section.button is not None  # type: ignore[union-attr]
    assert section.button.label == "Shop now"  # type: ignore[union-attr]
    assert section.button.url == "https://shop.test"  # type: ignore[union-attr]


def test_a_list_field_is_written_by_the_copywriter() -> None:
    """`numbered_steps.steps` are words, so telling the designer to put them
    in `props` does not work — it hands them to the writer, correctly."""
    design = DesignPlan(
        idea="idea",
        sections=[  # type: ignore[arg-type]
            {
                "block": "numbered_steps",
                "purpose": "explain",
                "copy": [{"name": "steps", "intent": "three steps"}],
            },
            {"block": "footer", "purpose": "legal"},
            {"block": "logo_header", "purpose": "mark"},
        ],
    )
    spec = composer.to_spec(
        design,
        {"s1.steps": ["Choose two", "Mix colours", "Save at checkout"]},
        kit(),
        product_ids={},
    )
    assert spec.sections[0].steps == [  # type: ignore[union-attr]
        "Choose two",
        "Mix colours",
        "Save at checkout",
    ]


def test_a_list_field_written_as_one_string_is_split() -> None:
    design = DesignPlan(
        idea="idea",
        sections=[  # type: ignore[arg-type]
            {
                "block": "numbered_steps",
                "purpose": "explain",
                "copy": [{"name": "steps", "intent": "three steps"}],
            },
            {"block": "footer", "purpose": "legal"},
            {"block": "logo_header", "purpose": "mark"},
        ],
    )
    spec = composer.to_spec(
        design, {"s1.steps": "Choose two\nMix colours\nSave at checkout"}, kit(), product_ids={}
    )
    assert len(spec.sections[0].steps) == 3  # type: ignore[union-attr]


def test_more_products_than_a_block_holds_become_a_grid_not_a_rejection() -> None:
    """A design naming three products for a two-up grid has made a judgement
    about which matter, in order. Keeping the first two keeps that
    judgement; failing the email throws it away over an off-by-one. (Four or
    more become a grid: see `test_design_look`.)"""
    design = DesignPlan(
        idea="idea",
        sections=[  # type: ignore[arg-type]
            {
                "block": "product_grid_2",
                "purpose": "show",
                "products": ["One", "Two", "Three"],
            },
            {"block": "footer", "purpose": "legal"},
            {"block": "logo_header", "purpose": "mark"},
        ],
    )
    spec = composer.to_spec(
        design,
        {},
        kit(),
        product_ids={"One": "1", "Two": "2", "Three": "3", "Four": "4"},
    )
    # Three is a grid of two and one, on a phone and at full width alike,
    # so nothing is trimmed: all three are shown.
    grid = spec.sections[0]
    assert grid.block == "grouped_product_grid"
    assert [ref.product_id for group in grid.groups for ref in group.products] == ["1", "2", "3"]  # type: ignore[union-attr]


def test_a_block_taking_a_single_product_is_given_one_not_a_list() -> None:
    design = DesignPlan(
        idea="idea",
        sections=[  # type: ignore[arg-type]
            {"block": "product_feature", "purpose": "show", "products": ["One", "Two"]},
            {"block": "footer", "purpose": "legal"},
            {"block": "logo_header", "purpose": "mark"},
        ],
    )
    spec = composer.to_spec(design, {}, kit(), product_ids={"One": "1", "Two": "2"})
    assert spec.sections[0].product.product_id == "1"  # type: ignore[union-attr]


def test_a_product_the_catalogue_does_not_have_is_dropped() -> None:
    """The design may only name what the sync knows about. A hallucinated
    product must not reach a render as an empty card."""
    design = DesignPlan(
        idea="idea",
        sections=[  # type: ignore[arg-type]
            {"block": "product_grid_2", "purpose": "show", "products": ["Real", "Invented"]},
            {"block": "footer", "purpose": "legal"},
            {"block": "logo_header", "purpose": "mark"},
        ],
    )
    spec = composer.to_spec(design, {}, kit(), product_ids={"Real": "1"})
    assert [ref.product_id for ref in spec.sections[0].products] == ["1"]  # type: ignore[union-attr]


def test_structural_props_reach_the_block() -> None:
    design = DesignPlan(
        idea="idea",
        sections=[  # type: ignore[arg-type]
            {
                "block": "numbered_steps",
                "purpose": "explain",
                "props": {"steps": ["a", "b"], "style": "band"},
            },
            {"block": "footer", "purpose": "legal"},
            {"block": "logo_header", "purpose": "mark"},
        ],
    )
    spec = composer.to_spec(design, {}, kit(), product_ids={})
    assert spec.sections[0].style == "band"  # type: ignore[union-attr]


def test_an_invented_block_is_refused_by_name() -> None:
    """The error is fed straight back to the model, so it has to say what is
    wrong rather than only that something is."""
    design = DesignPlan(
        idea="idea",
        sections=[  # type: ignore[arg-type]
            {"block": "parallax_carousel", "purpose": "wow"},
            {"block": "footer", "purpose": "legal"},
            {"block": "logo_header", "purpose": "mark"},
        ],
    )
    with pytest.raises(ValueError, match="parallax_carousel"):
        composer.to_spec(design, {}, kit(), product_ids={})


def test_a_design_with_too_little_left_to_build_still_fails_loudly() -> None:
    """Better a rejected plan the model can correct than a sent email that is
    a logo and a footer."""
    design = DesignPlan(
        idea="idea",
        sections=[  # type: ignore[arg-type]
            {"block": "numbered_steps", "purpose": "explain"},
            {"block": "footer", "purpose": "legal"},
            {"block": "logo_header", "purpose": "mark"},
        ],
    )
    with pytest.raises(ValueError, match="too little of the design could be built"):
        composer.to_spec(design, {}, kit(), product_ids={})


def _a_real_design(*extra: dict[str, object]) -> DesignPlan:
    return DesignPlan(
        idea="idea",
        sections=[  # type: ignore[arg-type]
            {"block": "logo_header", "purpose": "mark"},
            {
                "block": "section_intro",
                "purpose": "open",
                "copy": [{"name": "heading", "intent": "x"}],
            },
            {
                "block": "closing_cta",
                "purpose": "ask",
                "copy": [{"name": "heading", "intent": "x"}],
            },
            *extra,
            {"block": "footer", "purpose": "legal"},
        ],
    )


WORDS = {"s2.heading": "The autumn colours", "s3.heading": "See the range"}


def test_one_band_that_cannot_be_built_is_left_out_not_redesigned() -> None:
    """It used to cost a whole second design — in half of all emails."""
    design = _a_real_design({"block": "grouped_product_grid", "purpose": "the range"})
    spec = composer.to_spec(design, WORDS, kit(), product_ids={})

    assert [s.block for s in spec.sections] == [
        "logo_header",
        "section_intro",
        "closing_cta",
        "footer",
    ]


def test_a_near_miss_is_mended_rather_than_left_out() -> None:
    """A choice outside its list is the importer's commonest repair, and this one's."""
    design = _a_real_design(
        {
            "block": "numbered_steps",
            "purpose": "how",
            "props": {"style": "centered", "steps": ["Pick", "Pay", "Sleep"]},
        }
    )
    spec = composer.to_spec(design, WORDS, kit(), product_ids={})
    steps = next(s for s in spec.sections if s.block == "numbered_steps")
    assert steps.steps == ["Pick", "Pay", "Sleep"]  # type: ignore[union-attr]


def test_a_hero_whose_photograph_the_brand_does_not_have_keeps_its_words() -> None:
    design = _a_real_design(
        {
            "block": "hero_overlay",
            "purpose": "announce",
            "image": {"source": "a photograph nobody has"},
            "props": {"align": "bottom"},
            "copy": [{"name": "headline", "intent": "x"}, {"name": "button", "intent": "y"}],
        }
    )
    spec = composer.to_spec(
        design,
        {**WORDS, "s4.headline": "Two colours", "s4.button": "Find yours"},
        kit(),
        product_ids={},
        images={"A real one": "https://cdn.test/a.jpg"},
    )
    hero = next(s for s in spec.sections if s.block == "hero_text")
    assert hero.headline == "Two colours"  # type: ignore[union-attr]
    assert hero.button.label == "Find yours"  # type: ignore[union-attr]


# ------------------------------------------------- what the model is shown


def test_the_block_list_states_every_field_and_its_limits() -> None:
    """The first three design attempts failed on exactly what a hand-written
    list would have left out: that a two-up grid holds two products, that
    `product_feature` takes one rather than a list, and that `numbered_steps`
    is meaningless without its steps."""
    text = composer.blocks_block()
    assert "`steps` (required)" in text
    assert "1 to 2 products" in text
    assert "exactly one product" in text
    assert "'left' | 'right'" in text


def test_every_block_in_the_union_is_offered_to_the_designer() -> None:
    """A block the designer is never shown is a block that may as well not
    exist; one it is shown but cannot use fails validation after the call."""
    text = composer.blocks_block()
    for name in BY_BLOCK:
        assert f"`{name}`" in text, name


def test_prose_cannot_be_written_into_a_structural_field() -> None:
    """A copy slot named after a boolean is a reasonable mistake for a model
    to make — `on_dark` reads like something to describe — and it cost a whole
    email, because "Norsk merkevare med lager i Norge" is not a boolean."""
    design = DesignPlan(
        idea="idea",
        sections=[  # type: ignore[arg-type]
            {
                "block": "icon_usp_row",
                "purpose": "reassure",
                "copy": [{"name": "on_dark", "intent": "describe the band"}],
            },
            {"block": "footer", "purpose": "legal"},
            {"block": "logo_header", "purpose": "mark"},
        ],
    )
    spec = composer.to_spec(
        design,
        {"s1.on_dark": "Norsk merkevare med lager i Norge"},
        kit_with_reassurances(),
        product_ids={},
    )
    assert spec.sections[0].on_dark is False  # type: ignore[union-attr]


def test_a_structural_choice_still_arrives_through_props() -> None:
    design = DesignPlan(
        idea="idea",
        sections=[  # type: ignore[arg-type]
            {"block": "icon_usp_row", "purpose": "reassure", "props": {"on_dark": True}},
            {"block": "footer", "purpose": "legal"},
            {"block": "logo_header", "purpose": "mark"},
        ],
    )
    spec = composer.to_spec(design, {}, kit_with_reassurances(), product_ids={})
    assert spec.sections[0].on_dark is True  # type: ignore[union-attr]


def test_the_block_list_does_not_describe_a_boolean_as_text() -> None:
    """It did, which is how the model came to write a sentence into one."""
    text = composer.blocks_block()
    assert "`on_dark`: true or false" in text
    assert "goes in `props`" in text


def test_an_invented_image_url_never_reaches_the_email() -> None:
    """A model asked for a picture will happily invent a plausible URL for
    one, and a broken image icon where the hero should be is worse than no
    hero at all."""
    design = DesignPlan(
        idea="idea",
        sections=[  # type: ignore[arg-type]
            {
                "block": "lifestyle_image",
                "purpose": "set the scene",
                "image": {"source": "https://cdn.invented/lifestyle.jpg", "reason": "mood"},
            },
            {"block": "footer", "purpose": "legal"},
            {"block": "logo_header", "purpose": "mark"},
        ],
    )
    with pytest.raises(ValueError, match="does not have"):
        composer.to_spec(
            design,
            {},
            kit(),
            product_ids={},
            images={"Ultramykt håndkle": "https://cdn.test/t.jpg"},
        )


def test_a_picture_named_loosely_still_resolves() -> None:
    """The plan says "the folded towels" where the catalogue says
    "Ultramykt håndkle"; an exact-match lookup would reject almost
    everything a design legitimately asks for."""
    design = DesignPlan(
        idea="idea",
        sections=[  # type: ignore[arg-type]
            {
                "block": "lifestyle_image",
                "purpose": "set the scene",
                "image": {"source": "Ultramykt håndkle, folded", "reason": "mood"},
            },
            {"block": "footer", "purpose": "legal"},
            {"block": "logo_header", "purpose": "mark"},
        ],
    )
    spec = composer.to_spec(
        design, {}, kit(), product_ids={}, images={"Ultramykt håndkle": "https://cdn.test/t.jpg"}
    )
    assert spec.sections[0].image_url == "https://cdn.test/t.jpg"  # type: ignore[union-attr]


def test_the_designer_is_told_which_pictures_exist() -> None:
    text = composer.images_block({"Ultramykt håndkle": "https://cdn.test/t.jpg"})
    assert "Ultramykt håndkle" in text
    assert "https://cdn.test/t.jpg" not in text, "names, not URLs — the plan names things"


def test_a_brand_with_no_photography_is_told_so() -> None:
    assert "Design without photography" in composer.images_block({})


def test_the_pictures_are_offered_in_the_order_the_pool_ranked_them() -> None:
    """The pool is ranked for this email — pictures of what the copy is about
    first. Re-sorting it here by width put the brand's widest photograph in
    front whatever it was of, which is the ranking the pool exists to fix.

    The two pictures below are identical to every rule in `_worth_showing`,
    so only the order they arrive in can separate them.
    """
    ranked = [
        BrandAsset(
            url="https://cdn.test/linen.jpg",
            name="Bed linen",
            sha256="a",
            subject="white bed linen",
            width=1200,
            height=800,
            orientation="landscape",
            meta={"shot": "scene"},
        ),
        BrandAsset(
            url="https://cdn.test/towels.jpg",
            name="Towels",
            sha256="b",
            subject="folded towels",
            width=2400,
            height=1600,
            orientation="landscape",
            meta={"shot": "scene"},
        ),
    ]
    images = {row.name: row.url for row in ranked}

    text = composer.images_block(images, ranked)

    assert text.index("Bed linen") < text.index("Towels")
    # And the other way round, so it is the pool's order and not the names.
    flipped = composer.images_block(images, list(reversed(ranked)))
    assert flipped.index("Towels") < flipped.index("Bed linen")


def test_a_list_of_objects_has_its_object_described() -> None:
    """`groups` described as "list of 1 to 6" tells nobody how to build one,
    so the model omitted the field entirely and the block failed."""
    text = composer.blocks_block()
    assert "each with: heading, products" in text


def test_nested_groups_supplied_as_props_assemble() -> None:
    design = DesignPlan(
        idea="idea",
        sections=[  # type: ignore[arg-type]
            {
                "block": "grouped_product_grid",
                "purpose": "sort a clearance into decisions",
                "props": {
                    "groups": [
                        {"heading": "Black", "products": [{"product_id": "1"}]},
                        {"heading": "Red", "products": [{"product_id": "2"}]},
                    ]
                },
            },
            {"block": "footer", "purpose": "legal"},
            {"block": "logo_header", "purpose": "mark"},
        ],
    )
    spec = composer.to_spec(design, {}, kit(), product_ids={})
    assert [group.heading for group in spec.sections[0].groups] == ["Black", "Red"]  # type: ignore[union-attr]


# ------------------------------------------- the two-reference floor


def test_a_plan_leaning_on_one_reference_is_refused() -> None:
    """The floor is two, because borrowing from one is copying it with extra
    steps. The rule lived only in the prompt while `MIN_REFERENCES` sat
    unread, so a plan could fall below it silently."""
    design = DesignPlan(
        idea="idea",
        sections=[  # type: ignore[arg-type]
            {"block": "logo_header", "purpose": "p", "borrowed_from": {"reference": "only-one"}},
            {"block": "hero_overlay", "purpose": "p", "borrowed_from": {"reference": "only-one"}},
            {"block": "footer", "purpose": "p"},
        ],
    )
    with pytest.raises(plan_module.TooFewReferences) as caught:
        plan_module.check(design, REFERENCES)
    assert "only-one" in str(caught.value)
    # Actionable, like the similarity rejection: say what to do next.
    assert "at least one more" in str(caught.value)


def test_one_reference_is_allowed_when_the_plan_argues_for_it() -> None:
    """Not absolute. A design may stay with one source if it says why."""
    design = DesignPlan(
        idea="idea",
        single_reference_reason="This is a password email and only one reference has a code box.",
        sections=[  # type: ignore[arg-type]
            {"block": "logo_header", "purpose": "p", "borrowed_from": {"reference": "only-one"}},
            {"block": "code_box", "purpose": "p", "borrowed_from": {"reference": "only-one"}},
            {"block": "footer", "purpose": "p"},
        ],
    )
    plan_module.check(design, REFERENCES)


def test_a_wholly_original_plan_is_not_refused_for_citing_nobody() -> None:
    """A plan that attributes nothing has not broken the borrowing rule —
    it has designed something, which is the point."""
    design = DesignPlan(
        idea="idea",
        single_reference_reason="Nothing in the library fits a plain service notice.",
        sections=[  # type: ignore[arg-type]
            {"block": "logo_header", "purpose": "p"},
            {"block": "letter_text", "purpose": "p"},
            {"block": "footer", "purpose": "p"},
        ],
    )
    plan_module.check(design, REFERENCES)


# -------------------------------------- what a reference actually shows


def test_a_reference_shows_its_structure_not_its_words() -> None:
    """The spec was loaded and then thrown away — the model only ever saw a
    list of block names. How a reference *used* a block is the reusable
    part; its copy belongs to the other brand and must not be."""
    sketch = composer._spec_sketch(REFERENCES["louvera-farsdag"])

    assert '"block": "hero_overlay"' in sketch
    assert '"align": "bottom"' in sketch, "how the block was configured"
    assert '"writes"' in sketch, "which slots it filled"
    # None of Louvera's actual copy.
    assert "Farsdag" not in sketch
    assert "bademat" not in sketch.lower()


def test_the_moodboard_text_carries_the_sketch() -> None:
    from sendox_api.design.inspiration import Inspiration

    text = composer.library_block(
        [
            Inspiration(
                slug="louvera-farsdag",
                name="Father's Day",
                description="A gift email.",
                spec=REFERENCES["louvera-farsdag"],
            )
        ]
    )
    assert "Picture 1" in text
    assert '"block": "hero_overlay"' in text


def test_a_block_field_written_beside_block_is_not_dropped() -> None:
    """The loop that could not converge.

    A model writing a section puts a block's own field beside `block` and
    `purpose`, not inside `props`. Pydantic's default ignored it, so
    `grouped_product_grid.groups` was produced, silently discarded, and
    reported back as "field required" — and the next attempt wrote it in
    exactly the same place.
    """
    design = DesignPlan(
        idea="idea",
        sections=[  # type: ignore[arg-type]
            {
                "block": "grouped_product_grid",
                "purpose": "sort a clearance into decisions",
                "borrowed_from": {"reference": "a"},
                "groups": [
                    {"heading": "Pyjamas", "products": ["One"]},
                    {"heading": "Sheets", "products": ["Two"]},
                ],
            },
            {"block": "footer", "purpose": "legal", "borrowed_from": {"reference": "b"}},
            {"block": "logo_header", "purpose": "mark"},
        ],
    )
    spec = composer.to_spec(design, {}, kit(), product_ids={"One": "1", "Two": "2"})
    groups = spec.sections[0].groups  # type: ignore[union-attr]
    assert [g.heading for g in groups] == ["Pyjamas", "Sheets"]


def test_products_named_by_title_inside_a_group_are_resolved() -> None:
    """The model names a product the same way everywhere — by its catalogue
    title. Inside a group that arrived as a string where a reference
    belongs, which read as the model getting the schema wrong when it was
    being consistent."""
    design = DesignPlan(
        idea="idea",
        sections=[  # type: ignore[arg-type]
            {
                "block": "grouped_product_grid",
                "purpose": "sort",
                "props": {"groups": [{"heading": "Black", "products": ["One", "Nope"]}]},
            },
            {"block": "footer", "purpose": "legal"},
            {"block": "logo_header", "purpose": "mark"},
        ],
    )
    spec = composer.to_spec(design, {}, kit(), product_ids={"One": "1"})
    refs = spec.sections[0].groups[0].products  # type: ignore[union-attr]
    assert [r.product_id for r in refs] == ["1"], "and the invented one is dropped"


def _button_field() -> object:
    """The `button` field of a block that takes one, as the spec declares it."""
    from sendox_api.design.spec import HeroOverlay

    return HeroOverlay.model_fields["button"]


def test_a_named_destination_is_resolved_rather_than_written() -> None:
    """The first real run of a collection brief put "see all our sheets" on a
    button pointing at the shop's front door. The collection's address was in
    the context and the plan asked for it in words, and the renderer had
    nowhere to read it from — so naming a destination now works the way
    naming a product does.
    """
    kit = BrandKit(name="A Brand", site_url="https://shop.example")
    where = {"collection": "https://shop.example/collections/laken", "home": kit.site_url}

    named = composer._coerce(_button_field(), "Se alle laken", {"url": "collection"}, kit, where)

    assert named == {
        "label": "Se alle laken",
        "url": "https://shop.example/collections/laken",
    }


def test_a_resolved_product_url_still_passes_through() -> None:
    kit = BrandKit(name="A Brand", site_url="https://shop.example")
    where = {"collection": "https://shop.example/collections/laken"}
    direct = {"url": "https://shop.example/products/laken-isbla"}

    assert composer._coerce(_button_field(), "Kjøp", direct, kit, where)["url"] == direct["url"]


def test_a_destination_nobody_named_prefers_the_collection_over_the_front_door() -> None:
    """An email about a collection whose button says nothing should still go
    to the collection: the front door is where a reader has to start again."""
    kit = BrandKit(name="A Brand", site_url="https://shop.example")
    where = {"collection": "https://shop.example/collections/laken"}

    assert (
        composer._coerce(_button_field(), "Se mer", None, kit, where)["url"]
        == "https://shop.example/collections/laken"
    )


def test_with_no_collection_the_brands_site_is_the_destination() -> None:
    kit = BrandKit(name="A Brand", site_url="https://shop.example")

    assert composer._coerce(_button_field(), "Se mer", None, kit, {})["url"] == kit.site_url


def test_an_invented_destination_name_does_not_become_a_broken_link() -> None:
    """A model asked for a URL invents a plausible one. Anything that is not
    a name and not an address falls back rather than rendering."""
    kit = BrandKit(name="A Brand", site_url="https://shop.example")
    where = {"collection": "https://shop.example/collections/laken"}

    made_up = composer._coerce(_button_field(), "Se mer", {"url": "sale-page"}, kit, where)

    assert made_up["url"] == "https://shop.example/collections/laken"


def test_the_home_page_is_a_destination_a_plan_can_name() -> None:
    """Not every call to action belongs on the collection: a brand-story email
    ends at the front door. Naming `home` has to reach the home page even
    when there is a collection, which is the only case that tells the lookup
    apart from the fallback.
    """
    kit = BrandKit(name="A Brand", site_url="https://shop.example")
    where = {"collection": "https://shop.example/collections/laken", "home": kit.site_url}

    chosen = composer._coerce(_button_field(), "Om oss", {"url": "home"}, kit, where)

    assert chosen["url"] == "https://shop.example"


# ------------------------------------------------------- batch-one blocks


def _plan_with(section: dict[str, object]) -> DesignPlan:
    return DesignPlan(
        idea="idea",
        sections=[  # type: ignore[arg-type]
            section,
            {"block": "footer", "purpose": "legal"},
            {"block": "logo_header", "purpose": "mark"},
        ],
    )


def test_pictures_in_a_row_are_named_and_resolved_like_any_other() -> None:
    """A model asked for a picture invents a plausible URL; a name cannot be invented."""
    pool = {
        "Grey bedding close-up": "https://cdn.test/grey.jpg",
        "Green bedding": "https://cdn.test/green.jpg",
    }
    design = _plan_with(
        {
            "block": "image_row",
            "purpose": "two moods",
            "props": {
                "surface": "soft",
                "images": [
                    {"image_url": "grey bedding close-up"},
                    {"image_url": "Green bedding", "alt": "Green"},
                    {"image_url": "a picture nobody has"},
                ],
            },
        }
    )
    spec = composer.to_spec(design, {}, BrandKit(name="T"), product_ids={}, images=pool)

    row = spec.sections[0]
    assert [one.image_url for one in row.images] == list(pool.values())  # type: ignore[union-attr]
    assert row.surface == "soft"  # type: ignore[union-attr]


def test_a_row_of_pictures_the_brand_does_not_have_is_said_plainly() -> None:
    design = _plan_with(
        {
            "block": "image_row",
            "purpose": "collage",
            "props": {"images": [{"image_url": "invented one"}, {"image_url": "invented two"}]},
        }
    )
    with pytest.raises(ValueError, match="at least two pictures"):
        composer.to_spec(design, {}, BrandKit(name="T"), product_ids={}, images={})


def test_a_text_hero_takes_its_words_from_the_writer_and_its_surface_from_the_design() -> None:
    design = _plan_with(
        {
            "block": "hero_text",
            "purpose": "announce",
            "props": {"surface": "accent"},
            "copy": [{"name": "headline", "intent": "x"}, {"name": "button", "intent": "y"}],
        }
    )
    spec = composer.to_spec(
        design,
        {"s1.headline": "Meet the pouches", "s1.button": "Shop now"},
        BrandKit(name="T", site_url="https://shop.test"),
        product_ids={},
    )
    hero = spec.sections[0]
    assert hero.headline == "Meet the pouches"  # type: ignore[union-attr]
    assert hero.surface == "accent"  # type: ignore[union-attr]
    assert hero.button.url == "https://shop.test"  # type: ignore[union-attr]


def test_the_designer_is_told_what_a_surface_is() -> None:
    told = composer.blocks_block()
    assert "`hero_text`" in told and "`image_row`" in told
    assert "`surface` is what a section sits on" in told


def test_tiles_and_step_names_are_written_by_the_writer_one_line_each() -> None:
    design = _plan_with(
        {
            "block": "feature_tiles",
            "purpose": "what you get",
            "props": {"mark": "star", "layout": "grid"},
            "copy": [{"name": "titles", "intent": "x"}, {"name": "details", "intent": "y"}],
        }
    )
    spec = composer.to_spec(
        design,
        {"s1.titles": ["Save more", "Skip any time"], "s1.details": "On every order\nNo fees"},
        BrandKit(name="T"),
        product_ids={},
    )
    tiles = spec.sections[0]
    assert tiles.titles == ["Save more", "Skip any time"]  # type: ignore[union-attr]
    assert tiles.details == ["On every order", "No fees"]  # type: ignore[union-attr]
    assert tiles.mark == "star" and tiles.layout == "grid"  # type: ignore[union-attr]

    told = composer.blocks_block()
    assert "`feature_tiles`" in told and "`photo_panel`" in told and "'cards'" in told


def test_one_object_followed_by_a_stray_line_is_still_read() -> None:
    """ "Extra data: line 26 column 2" failed a whole email for one brace."""
    assert composer.only_json('{"goal": "sell"}\n}') == {"goal": "sell"}
    assert composer.only_json('{"goal": "sell"}\n{"note": "second"}') == {"goal": "sell"}


# ------------------------------------------ every designed section is in the email

PILLOWCASES = [
    "Putetrekk beige",
    "Putetrekk hvit",
    "Putetrekk skogsgrønn",
    "Putetrekk dyp grå",
    "Putetrekk grå",
    "Putetrekk myk rosa",
]


def _the_studio_design() -> DesignPlan:
    """The design from the studio test, as the model wrote it: a grid naming
    six products beside the section rather than in groups, and a reassurance
    row for a brand whose kit may have nothing to put in it."""
    return DesignPlan(
        idea="A weekend sale on pillowcases",
        sections=[  # type: ignore[arg-type]
            {"block": "logo_header", "purpose": "mark"},
            {
                "block": "hero_text",
                "purpose": "the offer",
                "copy": [{"name": "headline", "intent": "the offer"}],
            },
            {
                "block": "grouped_product_grid",
                "purpose": "the six colours",
                "products": PILLOWCASES,
                "copy": [
                    {"name": "heading", "intent": "choose a colour"},
                    {"name": "button_label", "intent": "see it"},
                ],
            },
            {"block": "icon_usp_row", "purpose": "reassure before the close"},
            {"block": "footer", "purpose": "legal"},
        ],
    )


def planned(design: DesignPlan) -> list[str]:
    return [section.block for section in design.sections]


def _filled() -> dict[str, str | list[str]]:
    return {
        "s2.headline": "30% av alle putetrekk",
        "s3.heading": "Velg din farge",
        "s3.button_label": "Se putetrekket",
    }


def _products() -> dict[str, object]:
    from sendox_api.design.renderer import Product

    return {
        str(n): Product(
            title=title,
            url=f"https://shop.test/products/{n}",
            image_url=f"https://cdn.test/{n}.jpg",
            price="199 kr",
        )
        for n, title in enumerate(PILLOWCASES)
    }


def test_a_grid_designed_as_a_list_of_products_is_built_with_all_of_them() -> None:
    ids = {title: str(n) for n, title in enumerate(PILLOWCASES)}

    spec = composer.to_spec(
        _the_studio_design(), _filled(), kit_with_reassurances(), product_ids=ids
    )

    grid = next(s for s in spec.sections if s.block == "grouped_product_grid")
    shown = [ref.product_id for group in grid.groups for ref in group.products]  # type: ignore[union-attr]
    assert shown == ["0", "1", "2", "3", "4", "5"]
    assert grid.groups[0].heading == "Velg din farge"  # type: ignore[union-attr]
    assert grid.button_label == "Se putetrekket"  # type: ignore[union-attr]


def test_every_designed_section_is_in_the_rendered_email() -> None:
    """The plan a merchant is shown and the email beside it are the same
    email: nothing listed that is not there."""
    from sendox_api.design import renderer

    ids = {title: str(n) for n, title in enumerate(PILLOWCASES)}
    for brand in (kit_with_reassurances(), kit()):
        design, built = _the_studio_design(), []
        spec = composer.to_spec(design, _filled(), brand, product_ids=ids, built=built)
        design.sections = [design.sections[i] for i in built]

        # Same sections, same order, in the plan and in the spec…
        assert planned(design) == [section.block for section in spec.sections]
        # …and every one of them draws something.
        assert renderer.silent(spec, brand, _products()) == []  # type: ignore[arg-type]
        mjml = renderer.to_mjml(spec, brand, _products())  # type: ignore[arg-type]
        # Each one is there, by the part of its name the others do not share:
        # under a heading, six cards do not each say "Putetrekk".
        for title in PILLOWCASES:
            assert f'alt="{title.removeprefix("Putetrekk ").capitalize()}"' in mjml

    # The brand with nothing to reassure with has no reassurance row, in
    # either place, rather than a row listed and missing.
    assert "icon_usp_row" not in planned(design)
    assert len(planned(design)) == 4
