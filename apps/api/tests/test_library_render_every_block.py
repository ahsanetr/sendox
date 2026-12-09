"""Every block, filled the way a model fills it, compiled by the real MJML.

Three rounds of the import batch were lost to one bug wearing three faces: a
field whose Python type is `str` and whose real domain is narrower. First the
nesting, then `button` as a string and `align: "center"`, then `height:
"medium"` — and each round cost a vision call per file to discover the next
one.

This closes the class instead of the instance. It builds a spec containing
**every block in the vocabulary**, fills each field with the kind of value a
model actually produces when it is guessing, runs the repair, and compiles the
result through the real MJML service under the same strict validation
production uses. A block that cannot survive a plausible near-miss fails here,
once, instead of in somebody's import queue a week later.

If MJML is not running the test skips rather than failing: it is checking our
specs against a compiler, and no compiler means no answer either way.
"""

from __future__ import annotations

import typing
from typing import Any

import httpx
import pytest
from pydantic import BaseModel

from sendox_api.config import Settings
from sendox_api.design import renderer as block_renderer
from sendox_api.design import spec as spec_module
from sendox_api.design.spec import EmailSpec
from sendox_api.services import library_derive as derive


def _mjml_up(settings: Settings) -> bool:
    try:
        return httpx.get(f"{settings.mjml_url}/health", timeout=2).status_code == 200
    except httpx.HTTPError:
        return False


def near_miss(named: str, annotation: Any) -> Any:
    """What a model writes when it is describing an email it can see.

    Not random rubbish — the specific wrong answers observed in production:
    a button as its own label, a Literal outside its list, a boolean as a
    word, a length as a size word, a colour by name, and an image described
    rather than linked.
    """
    origin = typing.get_origin(annotation)
    args = typing.get_args(annotation)

    if origin is typing.Literal:
        return "center"  # plausible, and in almost no block's list
    if origin in (list, set, tuple):
        inner = args[0] if args else str
        if isinstance(inner, type) and issubclass(inner, BaseModel):
            return [example_of(inner), example_of(inner)]
        return ["one", "two"]
    real = [arg for arg in args if arg is not type(None)]
    if real and isinstance(real[0], type) and issubclass(real[0], BaseModel):
        # A button given as the words printed on it.
        return "SHOP NOW"
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return example_of(annotation)
    if annotation is bool:
        return "true"
    if annotation in (int, float):
        return "3"
    domain = derive.DOMAINS.get(named)
    if domain == "length":
        return "medium"
    if domain == "colour":
        return "dark navy"
    if domain == "url":
        return "the hero photograph"
    return "Some words a brand would write"


def example_of(model: type[BaseModel]) -> dict[str, Any]:
    """A nested object with its required fields filled."""
    out: dict[str, Any] = {}
    for named, info in model.model_fields.items():
        if info.is_required():
            out[named] = "x" if info.annotation is str else near_miss(named, info.annotation)
    # A product reference carries the visible name the importer is told to put
    # there, so a stand-in can be built from it.
    if "product_id" in out:
        out["product_id"] = "relaxed-fit-zip-hoodie"
        out["meta"] = "Relaxed Fit Zip Hoodie"
    if "heading" in out:
        out["heading"] = "A group"
    return out


def a_section(block: str, model: type[BaseModel]) -> dict[str, Any]:
    section: dict[str, Any] = {"block": block}
    for named, info in model.model_fields.items():
        if named == "block":
            continue
        section[named] = near_miss(named, info.annotation)
    return section


@pytest.mark.parametrize("block", sorted(spec_module.BY_BLOCK))
def test_every_block_survives_a_model_style_near_miss(block: str) -> None:
    """One block at a time, so a failure names the block."""
    settings = Settings(env="test", log_level="WARNING")
    if not _mjml_up(settings):
        pytest.skip("MJML is not running, so there is nothing to compile against")

    import asyncio

    section = a_section(block, spec_module.BY_BLOCK[block])
    mended = derive.coerce_sections({"title": "A subject", "sections": [section]})

    spec = EmailSpec.model_validate(mended)
    built = asyncio.run(
        block_renderer.render(
            settings,
            spec,
            derive.neutral_kit(),
            _stand_ins(spec),
        )
    )

    assert built.html, f"{block} did not compile: {'; '.join(built.errors or [])}"


@pytest.mark.parametrize("half", [0, 1])
def test_the_whole_vocabulary_compiles_as_real_emails(half: int) -> None:
    """And together, because a document is more than its sections.

    In two halves: there are twenty-one blocks and an `EmailSpec` allows
    twenty sections, so "every block in one email" is a thing the schema
    forbids rather than a thing worth asserting.
    """
    settings = Settings(env="test", log_level="WARNING")
    if not _mjml_up(settings):
        pytest.skip("MJML is not running, so there is nothing to compile against")

    import asyncio

    blocks = sorted(spec_module.BY_BLOCK.items())
    chosen = blocks[half::2]
    sections = [a_section(block, model) for block, model in chosen]
    mended = derive.coerce_sections({"title": "Everything at once", "sections": sections})
    spec = EmailSpec.model_validate(mended)

    built = asyncio.run(
        block_renderer.render(settings, spec, derive.neutral_kit(), _stand_ins(spec))
    )

    assert built.html, f"the vocabulary did not compile: {'; '.join(built.errors or [])}"


def test_a_spec_with_too_many_sections_is_trimmed_not_refused() -> None:
    """A long sale email runs past twenty bands. Twenty of them describe the
    design well enough to borrow from; nothing of it describes it at all."""
    sections = [{"block": "logo_header"} for _ in range(26)]

    mended = derive.coerce_sections({"title": "A very long email", "sections": sections})

    assert len(mended["sections"]) == 20
    assert EmailSpec.model_validate(mended)


def _stand_ins(spec: EmailSpec) -> dict[str, Any]:
    from sendox_api.services.library_import import stand_ins

    return stand_ins(spec)


# ------------------------------------------------- nothing silently vanishes


def test_a_block_that_names_one_product_is_drawn() -> None:
    """`product_feature` and `swatch_strip` hold `product`, not `products`.

    The renderer collected only the plural, handed both an empty list, and
    both returned nothing: a split photo-and-words panel was in the spec and
    absent from every email, with no error anywhere.
    """
    from sendox_api.services import library_import

    spec = EmailSpec.model_validate(
        {
            "title": "t",
            "sections": [
                {
                    "block": "product_feature",
                    "product": {"product_id": "grey", "meta": "Deep grey"},
                    "heading": "Some are deep grey.",
                },
                {
                    "block": "swatch_strip",
                    "product": {"product_id": "grey"},
                    "heading": "Every colour it comes in",
                },
            ],
        }
    )
    mjml = block_renderer.to_mjml(spec, derive.neutral_kit(), library_import.stand_ins(spec))
    assert "Some are deep grey." in mjml
    assert "Every colour it comes in" in mjml


def test_a_picture_import_draws_its_image_slots_as_labelled_placeholders() -> None:
    """A reviewer cannot judge a structure whose bands are blank space."""
    from sendox_api.services import library_import

    spec = EmailSpec.model_validate(
        {
            "title": "t",
            "sections": [
                {"block": "hero_overlay", "image_url": "", "headline": "Two colours."},
                {"block": "lifestyle_image", "image_url": ""},
                {
                    "block": "product_grid_2",
                    "products": [{"product_id": "a"}, {"product_id": "b"}],
                },
            ],
        }
    )
    kit = derive.neutral_kit()
    bare = block_renderer.to_mjml(spec, kit, {})
    drawn = block_renderer.to_mjml(
        library_import.with_placeholders(spec), kit, library_import.stand_ins(spec)
    )

    assert "mj-hero" not in bare and "mj-hero" in drawn
    for label in ("hero%20image", "lifestyle%20image", "product%20image"):
        assert label in drawn
    # The stored spec is what reaches the library; a placeholder must not.
    assert all(not getattr(s, "image_url", "") for s in spec.sections)


def test_an_imported_row_of_pictures_is_drawn_as_placeholders_and_a_full_footer_shows() -> None:
    from sendox_api.services import library_import

    spec = EmailSpec.model_validate(
        {
            "title": "t",
            "sections": [
                {"block": "hero_text", "headline": "Meet the pouches", "surface": "accent"},
                {"block": "image_row", "images": [{"image_url": ""}, {"image_url": ""}]},
                {"block": "footer", "style": "full"},
            ],
        }
    )
    drawn = block_renderer.to_mjml(
        library_import.with_placeholders(spec), derive.neutral_kit(), library_import.stand_ins(spec)
    )
    assert drawn.count("data:image/svg+xml") == 2
    assert "Meet the pouches" in drawn
    assert "Instagram" in drawn and "Category one" in drawn
    # And the importer is told how to describe both.
    told = derive.blocks_for_import()
    assert "`surface`" in told and "`image_row`" in told and "`hero_text`" in told


def test_an_imported_photo_panel_is_drawn_with_a_placeholder() -> None:
    from sendox_api.services import library_import

    spec = EmailSpec.model_validate(
        {
            "title": "t",
            "sections": [{"block": "photo_panel", "image_url": "", "heading": "Deep grey"}],
        }
    )
    drawn = block_renderer.to_mjml(
        library_import.with_placeholders(spec), derive.neutral_kit(), library_import.stand_ins(spec)
    )
    assert "data:image/svg+xml" in drawn and "Deep grey" in drawn
    told = derive.blocks_for_import()
    assert "`feature_tiles`" in told and "style: cards" in told
