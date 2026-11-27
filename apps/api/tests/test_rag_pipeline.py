"""The RAG pipeline: what is retrieved, what is cut, what is written down.

None of these call Claude. What matters here is not whether the model is any
good — it is whether we refuse bad context, whether the budget cuts the right
thing, and whether a generation that fails still leaves a record. Those are the
parts that make a wrong email explicable, and they are all testable without a
network.
"""

from __future__ import annotations

from typing import Any

import pytest

from sendox_api.clients.chroma import Match
from sendox_api.services import personalisation, prompt_assembly, prompts, retrieval
from sendox_api.services.copywriter import Brief, check, parse_response, retrieval_query
from sendox_api.services.prompt_assembly import ContextTooLarge
from sendox_api.services.prompts import MissingSlots


def match(chunk_id: str, text: str, similarity: float, **metadata: Any) -> Match:
    """A Match with a chosen similarity. `similarity` is 1 - distance/2."""
    return Match(
        id=chunk_id,
        text=text,
        metadata=metadata,
        distance=(1.0 - similarity) * 2.0,
    )


# ----------------------------------------------------------- template library


def test_a_template_declares_the_slots_it_needs() -> None:
    template = prompts.get("email.copy")

    assert {"brand_context", "retrieved_context", "brief", "schema"} <= template.slots


def test_rendering_without_a_slot_raises_rather_than_sending_a_literal_brace() -> None:
    """A prompt containing the text `{brand_context}` is one the model will try
    to interpret. Better to fail here than to find it in the log afterwards."""
    with pytest.raises(MissingSlots, match="brand_context"):
        prompts.get("email.copy").render(
            retrieved_context="",
            product_context="",
            audience_context="",
            brief="",
            tokens="",
            schema="",
        )


def test_personalisation_tokens_survive_rendering() -> None:
    """Template slots and personalisation tokens share a brace syntax. The
    first is substituted here; the second has to reach the model intact."""
    system, _ = prompts.get("email.copy").render(
        brand_context="x",
        retrieved_context="x",
        product_context="x",
        audience_context="x",
        brief="x",
        tokens="x",
        schema="x",
    )

    assert "{first_name|there}" in system


# ----------------------------------------------------------------- retrieval


def test_chunks_below_the_similarity_floor_are_dropped() -> None:
    """Chroma returns n_results however bad they are. Feeding those to an agent
    is how the returns policy ends up cited as evidence of brand voice."""
    result = retrieval.select(
        [
            match("a", "we make warm jackets", 0.70, url="/about"),
            match("b", "returns within 30 days", 0.10, url="/returns"),
        ],
        threshold=0.32,
    )

    assert [chunk.id for chunk in result.chunks] == ["a"]
    assert result.below_threshold == 1


def test_one_page_cannot_crowd_out_the_knowledge_base() -> None:
    """Chunking splits a long About page into many chunks about one thing."""
    result = retrieval.select(
        [
            match("a1", "about us, part one", 0.9, url="/about"),
            match("a2", "about us, part two", 0.8, url="/about"),
            match("a3", "about us, part three", 0.7, url="/about"),
            match("p1", "a product", 0.6, url="/products/jacket"),
        ],
        threshold=0.3,
        max_per_source=2,
    )

    assert [chunk.id for chunk in result.chunks] == ["a1", "a2", "p1"]
    assert result.duplicate_sources == 1


def test_retrieving_nothing_says_which_kind_of_nothing() -> None:
    """ "Nothing indexed" and "nothing relevant" need different fixes, so the
    prompt block has to tell the model — and the reader — which happened."""
    empty_kb = retrieval.RetrievalResult(query="q", knowledge_base_empty=True)
    nothing_close = retrieval.select([match("a", "unrelated", 0.05)], threshold=0.32, query="q")

    assert "nothing has been indexed" in retrieval.as_prompt_block(empty_kb)
    assert "close enough" in retrieval.as_prompt_block(nothing_close)


def test_retrieved_chunks_carry_their_source_into_the_prompt() -> None:
    """The model is asked to cite sources, so the sources have to be in front
    of it, and a reader of the log has to be able to check a claim."""
    result = retrieval.select([match("a", "we were founded in 2011", 0.8, url="/about")])

    block = retrieval.as_prompt_block(result)

    assert "/about" in block
    assert "we were founded in 2011" in block


# ------------------------------------------------------------- token budget


def _result_with(count: int, size: int) -> retrieval.RetrievalResult:
    return retrieval.select(
        [match(f"c{i}", "x" * size, 0.9 - i * 0.01, url=f"/p{i}") for i in range(count)],
        max_per_source=1,
    )


def test_assembly_trims_the_lowest_ranked_chunk_first() -> None:
    """FR23.19. When something has to go it is the worst context, not the
    brand's rules and not the brief."""
    assembled = prompt_assembly.assemble(
        prompts.get("email.copy"),
        brand_context="the brand",
        retrieved=_result_with(count=6, size=4_000),
        brief="write something",
        schema="{}",
        budget=3_000,
    )

    assert assembled.was_trimmed
    assert assembled.estimated_tokens <= 3_000
    # Everything kept outranks everything dropped.
    kept = [chunk.similarity for chunk in assembled.chunks_used]
    dropped = [chunk.similarity for chunk in assembled.chunks_trimmed]
    assert not kept or not dropped or min(kept) >= max(dropped)


def test_an_untrimmable_prompt_is_an_error_not_a_truncation() -> None:
    """A silently truncated instruction produces output that looks fine and is
    answering a different question."""
    with pytest.raises(ContextTooLarge):
        prompt_assembly.assemble(
            prompts.get("email.copy"),
            brand_context="x" * 100_000,
            retrieved=retrieval.RetrievalResult(query="q"),
            brief="write something",
            schema="{}",
            budget=1_000,
        )


def test_a_prompt_that_fits_is_left_alone() -> None:
    assembled = prompt_assembly.assemble(
        prompts.get("email.copy"),
        brand_context="the brand",
        retrieved=_result_with(count=2, size=200),
        brief="write something",
        schema="{}",
    )

    assert not assembled.was_trimmed
    assert len(assembled.chunks_used) == 2


def test_the_assembly_log_records_what_was_dropped() -> None:
    """ "Why did it not mention the guarantee?" is usually answered here."""
    assembled = prompt_assembly.assemble(
        prompts.get("email.copy"),
        brand_context="the brand",
        retrieved=_result_with(count=6, size=4_000),
        brief="write something",
        schema="{}",
        budget=3_000,
    )

    logged = assembled.as_log()

    assert logged["trimmed"]
    assert logged["retrieval"]["kept"] == 6  # what retrieval returned...
    assert len(logged["trimmed"]) + len(assembled.chunks_used) == 6  # ...and where it went


# -------------------------------------------------------- personalisation


def test_a_token_falls_back_when_the_fact_is_missing() -> None:
    assert personalisation.render("Hi {first_name|there},", {}) == "Hi there,"


def test_a_token_uses_the_value_when_we_have_it() -> None:
    values = personalisation.values_for({"first_name": "Ayesha"})

    assert personalisation.render("Hi {first_name|there},", values) == "Hi Ayesha,"


def test_an_empty_name_is_treated_as_missing_not_as_a_name() -> None:
    """The failure this whole design exists to prevent: "Hi ,"."""
    values = personalisation.values_for({"first_name": "   "})

    assert personalisation.render("Hi {first_name|there},", values) == "Hi there,"


def test_a_bare_token_is_reported_as_a_problem() -> None:
    problems = personalisation.problems_in("Hi {first_name},")

    assert problems and "no fallback" in problems[0]


def test_a_token_we_cannot_fill_is_reported() -> None:
    """FR9.4 names {last_product_viewed}; browse events are M4, which is R2.
    Offering it anyway would produce generic email that looks personalised."""
    problems = personalisation.problems_in("You liked {last_product_viewed|our range}")

    assert problems and "not a token this system can fill" in problems[0]


# -------------------------------------------------- the copywriter's own checks


def test_the_retrieval_query_is_the_subject_not_the_instruction() -> None:
    """Searching the knowledge base for "write a campaign" retrieves whatever
    page happens to use those words."""
    context = {
        "fields": {
            "what_you_sell": {"value": "hard-wearing outdoor clothing", "source": "merchant"},
            "vocabulary": {"value": ["weatherproof", "taped seams"], "source": "analysis"},
        }
    }

    query = retrieval_query(Brief(goal="winter sale"), context)

    assert "hard-wearing outdoor clothing" in query
    assert "taped seams" in query


def test_a_reply_wrapped_in_fences_is_accepted() -> None:
    reply = '```json\n{"subject_variants": ["One", "Two", "Three"]}\n```'

    assert parse_response(reply)["subject_variants"] == ["One", "Two", "Three"]


def test_a_missing_body_part_becomes_empty_not_a_crash() -> None:
    parsed = parse_response('{"subject_variants": ["A"], "body": {"hook": "Hi"}}')

    assert parsed["body"] == {"hook": "Hi", "value": "", "proof": "", "close": ""}


def test_too_few_subjects_is_a_warning_not_a_silent_pass() -> None:
    parsed = parse_response('{"subject_variants": ["Only one"], "cta": {"label": "Shop"}}')

    warnings = check(parsed, known=set())

    assert any("subject line" in w for w in warnings)


def test_citing_a_product_that_does_not_exist_is_flagged() -> None:
    """The exact failure mode M12 exists to block. Flagged now, blocked in 1.9."""
    parsed = parse_response(
        '{"subject_variants": ["A", "B", "C"], "cta": {"label": "Shop"},'
        ' "body": {"hook": "Hi"}, "sources": ["Imaginary Jacket"]}'
    )

    warnings = check(parsed, known={"Real Jacket"})

    assert any("not found in the catalogue" in w for w in warnings)


def test_citing_a_crawled_page_is_not_a_warning() -> None:
    """Brand voice comes from the About page, so citing it is the agent doing
    its job. The first version only knew about product titles and flagged it."""
    parsed = parse_response(
        '{"subject_variants": ["A", "B", "C"], "cta": {"label": "Shop"},'
        ' "body": {"hook": "Hi"}, "sources": ["About Northpeak",'
        ' "https://shop.example/about"]}'
    )

    known = {"About Northpeak", "https://shop.example/about"}

    assert not [w for w in check(parsed, known=known) if "not found" in w]
