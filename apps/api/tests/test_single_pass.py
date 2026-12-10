"""One creative pass: the story is planned, kept, and checked on the email."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any, ClassVar

import pytest

from sendox_api.config import Settings
from sendox_api.design import composer, reference_kits, story
from sendox_api.design.plan import DesignPlan
from sendox_api.design.spec import EmailSpec
from sendox_api.services import figure_guard, generation, prompts

KIT = reference_kits.LOUVERA


def _plan(close_headline: str, *, recap: bool = False) -> dict[str, Any]:
    sections: list[dict[str, Any]] = [
        {"block": "logo_header", "job": "frame", "purpose": "who"},
        {
            "block": "hero_text",
            "job": "hook",
            "purpose": "the offer",
            "borrowed_from": {"reference": "louvera-black-month", "element": "type on colour"},
            "copy": {"headline": "30 % på alle putetrekk", "body": "Bare denne helgen."},
        },
    ]
    if recap:
        sections.append(
            {
                "block": "offer_recap",
                "job": "offer",
                "purpose": "say it again",
                "copy": {"eyebrow": "30 % på alle putetrekk", "detail": "Hele helgen"},
            }
        )
    sections += [
        {
            "block": "feature_tiles",
            "job": "proof",
            "purpose": "why bamboo",
            "borrowed_from": {"reference": "louvera-farsdag", "element": "three facts in a row"},
            "copy": {"titles": ["Pustende", "Silkemyk"], "details": ["Hele natten", "Mot huden"]},
        },
        {
            "block": "closing_cta",
            "job": "close",
            "purpose": "the last ask",
            "copy": {"heading": close_headline, "button": "Se putetrekkene"},
        },
        {"block": "footer", "job": "frame", "purpose": "sign off"},
    ]
    return {
        "story": [
            {"job": "hook", "says": "thirty percent off pillowcases this weekend"},
            {"job": "proof", "says": "bamboo breathes"},
            {"job": "close", "says": "certified, delivered free"},
        ],
        "idea": "type-led weekend offer",
        "look": {"density": "compact", "type_scale": "enormous", "tile_ratio": "portrait"},
        "sections": sections,
    }


# ------------------------------------------------------------------ plan


def test_the_plan_carries_the_words_it_wrote() -> None:
    plan = DesignPlan.model_validate(_plan("Sertifisert etter OEKO-TEX"))
    assert plan.written["s2.headline"] == "30 % på alle putetrekk"
    assert plan.written["s3.titles"] == ["Pustende", "Silkemyk"]
    assert [beat.job for beat in plan.story] == ["hook", "proof", "close"]
    assert [section.job for section in plan.sections][:2] == ["frame", "hook"]


def test_a_plan_from_before_the_single_pass_still_reads() -> None:
    plan = DesignPlan.model_validate(
        {
            "idea": "old",
            "sections": [
                {
                    "block": "hero_text",
                    "purpose": "open",
                    "copy": [{"name": "headline", "intent": "say the offer", "words": 6}],
                },
                {"block": "footer", "purpose": "legal"},
                {"block": "logo_header", "purpose": "mark"},
            ],
        }
    )
    assert plan.sections[0].copy_slots[0].intent == "say the offer"
    assert plan.written == {}


def test_a_look_keeps_the_steps_that_exist_and_defaults_the_rest() -> None:
    look = composer.look_of(DesignPlan.model_validate(_plan("x y z")))
    assert (look.density, look.type_scale, look.tile_ratio) == ("compact", "regular", "portrait")


def test_the_single_pass_prompt_states_the_story_rules_and_hides_system_fields() -> None:
    template = prompts.get("email.create")
    for phrase in ("The hook is said once", "The offer is a headline once", "reason to buy"):
        assert phrase in template.system
    listed = composer.blocks_block()
    assert "`art`" not in listed
    assert "`composition`" in listed and "`badge`" in listed


# ----------------------------------------------------------------- story


def _spec(close_headline: str, *, recap: bool = False) -> EmailSpec:
    plan = DesignPlan.model_validate(_plan(close_headline, recap=recap))
    return composer.to_spec(plan, plan.written, KIT, product_ids={})


def test_a_close_that_gives_a_new_reason_is_not_a_repeat() -> None:
    assert story.repeats(_spec("Sertifisert etter OEKO-TEX Standard 100")) == []


def test_the_offer_as_a_second_headline_is_a_repeat() -> None:
    found = story.repeats(_spec("30 % rabatt, bare i helgen"))
    assert [repeat.block for repeat in found] == ["closing_cta"]
    assert "second time" in found[0].why


def test_a_reworded_hero_headline_is_a_repeat() -> None:
    found = story.repeats(_spec("Alle putetrekk nå på tilbud"))
    assert [repeat.block for repeat in found] == []  # different words, no figure: allowed
    found = story.repeats(_spec("På alle putetrekk: 30 %"))
    assert [repeat.block for repeat in found] == ["closing_cta"]


def test_a_recap_of_the_hero_is_found() -> None:
    found = story.repeats(_spec("Fri frakt over 499 kr", recap=True))
    assert [repeat.block for repeat in found] == ["offer_recap"]


# --------------------------------------------------------------- compose


class _Guard:
    stated: ClassVar[list[str]] = ["30"]

    def __init__(self, *_: Any) -> None:
        pass

    def rule(self) -> str:
        return "Figures: only the merchant's 30%."

    def unsourced(self, text: str) -> list[str]:
        return ["64%"] if "64" in text else []

    def restate(self, text: str) -> str:
        return text

    def clean(self, text: str) -> tuple[str, list[str]]:
        return ("", ["64%"]) if "64" in text else (text, [])


def _compose(
    monkeypatch: pytest.MonkeyPatch,
    replies: list[dict[str, Any]],
    request: str = "30% off all putetrekk this weekend",
) -> Any:
    asked: list[str] = []

    async def fake_run(*_: Any, agent: str, assembled: Any, **__: Any) -> tuple[Any, str]:
        import json

        asked.append(agent)
        if agent == composer.BRIEF_AGENT:
            return None, json.dumps({"goal": "sell pillowcases", "offer": "30% off"})
        return object(), json.dumps(replies[min(asked.count(composer.AGENT), len(replies)) - 1])

    monkeypatch.setattr(generation, "run", fake_run)
    monkeypatch.setattr(figure_guard, "Guard", _Guard)
    monkeypatch.setattr(composer, "gather", lambda *_, **__: [])
    monkeypatch.setattr(composer.plan_module, "check", lambda *_: None)
    result = asyncio.run(
        composer.compose(
            Settings(env="test", log_level="WARNING"),
            None,  # type: ignore[arg-type]
            uuid.uuid4(),
            request,
            KIT,
            library_rows=[],
            product_ids={},
        )
    )
    return result, asked


def test_one_creative_call_makes_the_email_and_the_brief_is_read_by_the_checker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result, asked = _compose(monkeypatch, [_plan("Sertifisert etter OEKO-TEX Standard 100")])
    assert asked == [composer.BRIEF_AGENT, composer.AGENT]
    assert generation.model_for(Settings(env="test"), composer.BRIEF_AGENT) == (
        Settings(env="test").anthropic_check_model
    )
    assert result.spec.look.density == "compact"
    assert [s.block for s in result.spec.sections] == [s.block for s in result.plan.sections]


def test_a_recap_is_removed_without_asking_again(monkeypatch: pytest.MonkeyPatch) -> None:
    result, asked = _compose(monkeypatch, [_plan("Fri frakt over 499 kr", recap=True)])
    assert asked.count(composer.AGENT) == 1
    assert "offer_recap" not in [s.block for s in result.spec.sections]
    assert "offer_recap" not in [s.block for s in result.plan.sections]


def test_a_repeated_close_is_written_again_once(monkeypatch: pytest.MonkeyPatch) -> None:
    result, asked = _compose(
        monkeypatch,
        [_plan("30 % rabatt, bare i helgen"), _plan("Sertifisert etter OEKO-TEX Standard 100")],
    )
    assert asked.count(composer.AGENT) == 2
    assert result.spec.sections[-2].heading.startswith("Sertifisert")  # type: ignore[union-attr]
    assert any("repeats itself" in reason for reason in result.rejected)


def test_a_repeat_that_survives_the_second_go_still_ships_an_email(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result, asked = _compose(monkeypatch, [_plan("30 % rabatt, bare i helgen")])
    assert asked.count(composer.AGENT) == 2
    assert result.spec is not None


def test_an_unsourced_figure_is_asked_about_once_then_removed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bad = _plan("Sertifisert etter OEKO-TEX Standard 100")
    bad["sections"][1]["copy"]["body"] = "Opptil 64 % av."
    result, asked = _compose(monkeypatch, [bad])
    assert asked.count(composer.AGENT) == 2
    hero = result.spec.sections[1]
    assert hero.body == ""  # type: ignore[union-attr]
    assert "64" not in str(result.plan.written)


def test_the_single_pass_fits_a_brand_with_a_long_context() -> None:
    """Three of four evaluation emails were refused for being a thousand
    tokens over a budget sized for half this prompt."""
    from sendox_api.services import prompt_assembly, retrieval

    assembled = prompt_assembly.assemble(
        prompts.get("email.create"),
        brand_context="A brand fact. " * 1200,
        retrieved=retrieval.RetrievalResult(query=""),
        brief="30% off",
        product_context="A product line.\n" * 600,
        blocks=composer.blocks_block(),
        library="A reference.\n" * 300,
        retry="",
        schema=prompts.EMAIL_CREATE_SCHEMA,
        budget=composer.CREATE_TOKEN_BUDGET,
    )
    assert assembled.estimated_tokens > prompt_assembly.DEFAULT_TOKEN_BUDGET


# ------------------------------------------------- the envelope, in one pass


def test_the_same_pass_writes_the_subject_lines_and_the_preheader(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plan = _plan("Sertifisert etter OEKO-TEX Standard 100")
    plan["subject_lines"] = [
        "30 % på alle putetrekk i helgen",
        "Spar 64 % nå",  # a figure nobody stated
        "Helgen starter mykt",
    ]
    plan["preheader"] = "Seks rolige farger i bambus."
    result, asked = _compose(monkeypatch, [plan])
    assert asked.count(composer.AGENT) == 1
    assert result.subjects == ["30 % på alle putetrekk i helgen", "Helgen starter mykt"]
    assert result.preheader == "Seks rolige farger i bambus."
    assert result.spec.title == "30 % på alle putetrekk i helgen"
    assert result.spec.preview == "Seks rolige farger i bambus."


def test_a_subject_line_that_already_exists_is_delivered_on_not_replaced() -> None:
    guard = _Guard()
    told = composer.brief_block(
        composer.Brief(goal="sell"), "30% off", guard, title="Helgens tilbud", preview="Kun nå"
    )
    assert "already" in told and "Helgens tilbud" in told
    fresh = composer.brief_block(composer.Brief(goal="sell"), "30% off", guard)
    assert "subject lines and the preheader are yours" in fresh


def test_a_draft_is_opened_without_asking_a_model(monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    from sendox_api.services import copywriter

    added: list[Any] = []
    session = SimpleNamespace(add=added.append, flush=lambda: None)

    async def looked_up(*_: Any, **__: Any) -> list[str]:
        return ["Putetrekk i bambus"]

    async def never(*_: Any, **__: Any) -> Any:
        raise AssertionError("no model is asked to open a draft")

    monkeypatch.setattr(
        copywriter.brand_resolver,
        "resolve",
        lambda *_, **__: SimpleNamespace(language="nb", where=SimpleNamespace(currency="NOK")),
    )
    monkeypatch.setattr(copywriter.product_lookup, "ensure_for_brief", looked_up)
    monkeypatch.setattr(generation, "run", never)
    message = asyncio.run(
        copywriter.open_draft(
            Settings(env="test"),
            session,  # type: ignore[arg-type]
            uuid.uuid4(),
            copywriter.Brief(goal="30% off all putetrekk this weekend"),
        )
    )
    assert added == [message]
    assert message.subject_variants == [] and message.body == {}
    assert message.sources == ["Putetrekk i bambus"]


# ---------------------------------------- what a production build got wrong


def test_the_recap_under_a_hero_that_states_the_offer_is_dropped() -> None:
    """The studio build of 9 December, as it was stored."""
    built = EmailSpec.model_validate(
        {
            "title": "t",
            "sections": [
                {"block": "logo_header"},
                {
                    "block": "hero_text",
                    "eyebrow": "Kun denne helgen",
                    "headline": "30 % avslag på putetrekk",
                    "body": "Denne helgen får du 30 % avslag på alle putetrekk.",
                },
                {
                    "block": "offer_recap",
                    "eyebrow": "Putetrekk",
                    "detail": "30 % avslag på putetrekk, kun denne helgen.",
                },
                {"block": "section_intro", "heading": "Finn fargen som fullender soverommet"},
                {
                    "block": "grouped_product_grid",
                    "groups": [
                        {
                            "heading": "Hele putetrekk-sortimentet",
                            "products": [{"product_id": str(n)} for n in range(4)],
                        }
                    ],
                },
                {"block": "footer"},
            ],
        }
    )
    again, removed = story.without_restatements(built, story.repeats(built))
    assert removed == ["offer_recap"] and again == []
    # And one heading over the grid, not two back to back.
    assert story.one_heading(built) == ["Hele putetrekk-sortimentet"]
    grid = next(s for s in built.sections if s.block == "grouped_product_grid")
    assert grid.groups[0].heading == ""  # type: ignore[union-attr]
    assert story.one_heading(built) == []


def test_an_email_that_opens_without_a_hook_is_asked_for_one_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    headless = _plan("Sertifisert etter OEKO-TEX Standard 100")
    headless["sections"] = [s for s in headless["sections"] if s["block"] != "hero_text"]
    headless["sections"].insert(
        1,
        {
            "block": "section_intro",
            "job": "reason",
            "purpose": "why",
            "copy": {"heading": "Derfor bambus"},
        },
    )
    whole = _plan("Sertifisert etter OEKO-TEX Standard 100")
    result, asked = _compose(monkeypatch, [headless, whole])
    assert asked.count(composer.AGENT) == 2
    assert story.opens_with_a_hook(result.spec)
    # One that still has none ships as it is rather than not at all.
    result, asked = _compose(monkeypatch, [headless, headless])
    assert asked.count(composer.AGENT) == 2
    assert not story.opens_with_a_hook(result.spec)


# --------------------------------------------- calm emails, and real voices


def test_an_email_that_is_not_about_an_offer_carries_no_badge(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert composer.about_an_offer("30% off all putetrekk this weekend")
    assert composer.about_an_offer("an email for the sale on duvet covers")
    assert not composer.about_an_offer("Newsletter: help readers pick the right colour")
    assert not composer.about_an_offer("a newsletter about bedding, with no offer and no discount")

    plan = _plan("Sertifisert etter OEKO-TEX Standard 100")
    plan["sections"][1]["props"] = {"badge": "Nedsatt"}
    told: list[str] = []
    real = composer.create

    async def spy(*args: Any, **kwargs: Any) -> Any:
        told.append(args[3])
        return await real(*args, **kwargs)

    monkeypatch.setattr(composer, "create", spy)
    asked_for = "Newsletter: help readers pick the right colour"
    result, _ = _compose(monkeypatch, [plan], request=asked_for)
    assert "not about an offer" in told[0]
    assert all(not getattr(section, "badge", "") for section in result.spec.sections)


def test_a_quotation_nobody_said_is_asked_about_then_stops_being_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    quoting = _plan("Sertifisert etter OEKO-TEX Standard 100")
    quoting["sections"][1]["copy"]["body"] = "\u201cJeg visste ikke hvor mykt det kunne bli\u201d"
    honest = _plan("Sertifisert etter OEKO-TEX Standard 100")
    result, asked = _compose(monkeypatch, [quoting, honest])
    assert asked.count(composer.AGENT) == 2
    assert story.invented_quotes(result.spec, "") == []
    # Still quoting on the second go: the marks come off and the line stays.
    result, asked = _compose(monkeypatch, [quoting, quoting])
    hero = result.spec.sections[1]
    assert hero.body == "Jeg visste ikke hvor mykt det kunne bli"  # type: ignore[union-attr]
    # Words the brand's own material contains are a quotation it may use.
    spec = _spec("Sertifisert")
    spec.sections[1].body = "\u201cThe best sleep I have had\u201d, Kari"  # type: ignore[union-attr]
    assert story.invented_quotes(spec, "Reviews: The best sleep I have had. Kari, Oslo") == []
    assert story.invented_quotes(spec, "nothing of the kind") == ["The best sleep I have had"]
