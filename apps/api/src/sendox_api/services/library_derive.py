"""Turning a photograph of somebody's email into a reference we can borrow from.

Two model calls and a render between them:

1. **Derive** — Opus 5.5 is shown the email and writes an `EmailSpec` in our
   own block vocabulary, plus the tags and a `why_it_works` written as a
   principle rather than a recipe.
2. **Render** — that spec goes through the real renderer with a neutral brand
   kit. This is the step that makes the library honest: a reference whose spec
   does not compile is a reference the composer can be shown and can never
   borrow from, and it would sit in moodboards spending the model's attention
   for nothing.
3. **Compare** — the original and our render, side by side, asked only whether
   the description kept the structure. Not a quality judgement: the render has
   a stand-in kit and, for a screenshot-only import, no photographs at all.

The flags at the end are reasons for a person to look harder, never reasons to
refuse. An email that is one big picture is still worth keeping and is worth
knowing about, because there is almost nothing in it for the agent to learn.

Both calls are written to `library_import_logs` — prompt, system, reply, model
and tokens, per import — so a bad derivation can be read rather than guessed
at from its result. Not `prompt_logs`: that is tenant-scoped, and an operator
importing a reference acts for no workspace.
"""

from __future__ import annotations

import json
import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

import structlog
from sqlalchemy.orm import Session

from sendox_api.clients import claude
from sendox_api.config import Settings
from sendox_api.design import composer
from sendox_api.design import plan as plan_rules
from sendox_api.design.kit import BrandKit
from sendox_api.design.spec import EmailSpec
from sendox_api.models import LibraryImportLog
from sendox_api.services import library_tags, prompt_assembly, prompts, retrieval

log = structlog.get_logger(__name__)

# How many references one brand or one industry may hold before a new one is
# worth a second look. Bosant has seven and Louvera six of the first fourteen,
# which is the imbalance this exists to stop repeating.
PER_BRAND = 4
PER_INDUSTRY = 10

# A derived spec this close to one already in the library is probably the same
# email arriving twice.
SAME_SHAPE = 0.9

# Blocks that carry words. An email made only of pictures has nothing in it
# about hierarchy, rhythm or emphasis for anyone to borrow.
TEXT_BLOCKS = (
    "letter_text",
    "section_intro",
    "closing_cta",
    "dark_banner_cta",
    "offer_recap",
    "numbered_steps",
    "code_box",
    "fine_print",
    "announcement_bar",
)


@dataclass
class Derived:
    spec: dict[str, Any] = field(default_factory=dict)
    structure: list[str] = field(default_factory=list)
    email_type: str = ""
    industry: str = ""
    layout_pattern: str = ""
    why_it_works: str = ""
    source_brand: str = ""
    tag_note: str = ""
    # Only for a picture import: where the email is inside the screenshot, as
    # fractions, so the mail client's own furniture can be trimmed off. Asked
    # for in the same call because the model is already looking at the image
    # and a second call per file is thirty-three calls per batch.
    crop: dict[str, float] | None = None
    # Whether any personal address is visible anywhere in the upload. A flag
    # rather than a refusal: the crop usually removes it, and a person should
    # be told to check rather than have the file silently discarded.
    address_visible: bool = False

    def as_email_spec(self) -> EmailSpec | None:
        """The spec if it is one, or None. A reference needs a valid one."""
        try:
            return EmailSpec.model_validate(self.spec)
        except Exception:  # noqa: BLE001 — pydantic raises its own hierarchy
            return None


def _json_object(text: str) -> dict[str, Any]:
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if not match:
        raise ValueError("the reply was not JSON")
    parsed = json.loads(match.group(0))
    if not isinstance(parsed, dict):
        raise ValueError("the reply was not an object")
    return parsed


def neutral_kit() -> BrandKit:
    """A brand kit belonging to nobody.

    The derived spec is rendered to prove it compiles and to be compared with
    the original. Rendering it in the *source* brand's colours would be a
    better-looking comparison and a worse test: it would hide a spec that
    depends on a palette we do not have.
    """
    return BrandKit(name="Reference")


async def _ask(
    settings: Settings,
    session: Session,
    import_id: uuid.UUID,
    *,
    stage: str,
    system: str,
    prompt: str,
    images: list[claude.Image],
) -> str:
    """One call, logged either way.

    A row is written when the call fails as well as when it succeeds: "the
    model was never asked" and "the model answered nonsense" are different
    problems and look identical if only successes are kept.
    """
    model = settings.anthropic_model
    row = LibraryImportLog(
        import_id=import_id, stage=stage, model=model, system=system, prompt=prompt
    )
    session.add(row)
    started = time.perf_counter()
    try:
        completion = await claude.complete(
            settings, prompt=prompt, system=system, images=images, model=model
        )
    except Exception as exc:
        row.error = f"{type(exc).__name__}: {exc}"[:4000]
        row.latency_ms = int((time.perf_counter() - started) * 1000)
        session.flush()
        raise

    row.response = completion.text
    row.input_tokens = completion.input_tokens
    row.output_tokens = completion.output_tokens
    row.latency_ms = int((time.perf_counter() - started) * 1000)
    session.flush()
    log.info(
        "library_derive.asked",
        stage=stage,
        input_tokens=completion.input_tokens,
        output_tokens=completion.output_tokens,
        latency_ms=row.latency_ms,
    )
    return completion.text


def _unreadable(session: Session, import_id: uuid.UUID, stage: str, why: str) -> None:
    """Mark the most recent log row for this stage as unreadable."""
    row = (
        session.query(LibraryImportLog)
        .filter(LibraryImportLog.import_id == import_id, LibraryImportLog.stage == stage)
        .order_by(LibraryImportLog.created_at.desc())
        .first()
    )
    if row is not None:
        row.error = f"the reply could not be read: {why}"[:4000]
        session.flush()


async def derive(
    settings: Settings,
    session: Session,
    import_id: uuid.UUID,
    *,
    shot: bytes,
    image_urls: tuple[str, ...] = (),
    note: str = "",
    picture_only: bool = False,
) -> Derived:
    """One model call: the email as a spec, with its tags."""
    if not claude.is_configured(settings):
        raise ValueError("no model is configured, so nothing can be derived")

    if image_urls:
        images_block = "\n".join(
            ["# The images, in the order they appear", ""]
            + [f"{index}. {url}" for index, url in enumerate(image_urls, start=1)]
            + [
                "",
                "Use these in `image_url` fields, exactly as written. Do not invent "
                "a URL and do not point at the brand's own CDN.",
            ]
        )
    else:
        images_block = (
            "# The images\n\n"
            "None were recoverable — this was imported as a picture of the email. "
            "Leave every `image_url` empty. Describe the bands that held photographs "
            "anyway, because their shape and position are the design."
        )

    assembled = prompt_assembly.assemble(
        prompts.get("library.derive"),
        brand_context="",
        retrieved=retrieval.RetrievalResult(query=""),
        brief="",
        blocks=composer.blocks_block(),
        tags=library_tags.describe(),
        images=images_block,
        note=(f"# What the operator said about it\n\n{note}" if note else ""),
    )

    # Opus 5.5: this is the creative read of somebody's design, and every tag
    # and principle downstream rests on it.
    text = await _ask(
        settings,
        session,
        import_id,
        stage="derive",
        system=assembled.system,
        prompt=assembled.body,
        images=[claude.Image(data=shot, media_type=_media_type(shot))],
    )
    try:
        answer = _json_object(text)
    except (ValueError, json.JSONDecodeError) as exc:
        _unreadable(session, import_id, "derive", str(exc))
        raise
    raw_spec = answer.get("spec")
    spec: dict[str, Any] = raw_spec if isinstance(raw_spec, dict) else {}
    return Derived(
        spec=spec,
        structure=[str(line) for line in (answer.get("structure") or [])][:20],
        email_type=library_tags.nearest(
            str(answer.get("email_type", "")), library_tags.EMAIL_TYPES
        ),
        industry=library_tags.nearest(str(answer.get("industry", "")), library_tags.INDUSTRIES),
        layout_pattern=library_tags.nearest(
            str(answer.get("layout_pattern", "")), library_tags.LAYOUT_PATTERNS
        ),
        why_it_works=str(answer.get("why_it_works", "")).strip(),
        source_brand=str(answer.get("source_brand", "")).strip()[:120],
        tag_note=str(answer.get("tag_note", "")).strip()[:300],
        crop=answer.get("crop") if isinstance(answer.get("crop"), dict) else None,
        address_visible=bool(answer.get("address_visible")),
    )


async def compare(
    settings: Settings,
    session: Session,
    import_id: uuid.UUID,
    *,
    original: bytes,
    ours: bytes,
) -> tuple[str, str]:
    """Did the description keep the structure? `(verdict, why)`."""
    assembled = prompt_assembly.assemble(
        prompts.get("library.compare"),
        brand_context="",
        retrieved=retrieval.RetrievalResult(query=""),
        brief="",
        note=(
            "# What you are looking at\n\n"
            "The first photograph is the email as it was sent. The second is our "
            "render of the specification derived from it, in a stand-in brand kit."
        ),
    )
    text = await _ask(
        settings,
        session,
        import_id,
        stage="compare",
        system=assembled.system,
        prompt=assembled.body,
        images=[
            claude.Image(data=original, media_type=_media_type(original)),
            claude.Image(data=ours, media_type=_media_type(ours)),
        ],
    )
    try:
        answer = _json_object(text)
    except (ValueError, json.JSONDecodeError) as exc:
        _unreadable(session, import_id, "compare", str(exc))
        raise
    verdict = str(answer.get("verdict", "")).strip().lower()
    if verdict not in ("same", "close", "different"):
        verdict = ""
    return verdict, str(answer.get("why", "")).strip()[:600]


def flags(
    *,
    derived: Derived,
    rendered_html: str,
    missing_images: int,
    picture_only: bool,
    existing_shapes: dict[str, list[str]],
    brand_counts: dict[str, int],
    industry_counts: dict[str, int],
) -> list[dict[str, str]]:
    """Reasons to look harder, each with the thing that triggered it.

    `existing_shapes` is slug to block sequence, for the duplicate check —
    the same measure the anti-copy rule uses, because "the same shape" means
    the same thing in both places.
    """
    found: list[dict[str, str]] = []
    spec = derived.as_email_spec()

    if spec is None:
        found.append(
            {
                "code": "no_spec",
                "detail": "the derived specification is not valid, so nothing can be built from it",
            }
        )
    elif not rendered_html:
        found.append(
            {"code": "does_not_render", "detail": "the specification is valid but did not compile"}
        )

    if spec is not None:
        blocks = spec.block_names
        words = [block for block in blocks if block in TEXT_BLOCKS]
        if len(blocks) <= 2 or not words:
            found.append(
                {
                    "code": "one_big_image",
                    "detail": (
                        f"{len(blocks)} band(s), {len(words)} of them carrying words — "
                        "there is little structure here to learn from"
                    ),
                }
            )
        for slug, shape in existing_shapes.items():
            score = plan_rules.similarity(blocks, shape)
            if score >= SAME_SHAPE:
                found.append(
                    {
                        "code": "duplicate",
                        "detail": f"the same shape as {slug} ({score:.2f})",
                    }
                )
                break

    if missing_images:
        found.append(
            {
                "code": "image_missing",
                "detail": f"{missing_images} image(s) could not be fetched and were dropped",
            }
        )
    if picture_only:
        found.append(
            {
                "code": "picture_only",
                "detail": "imported as a picture, so the comparison cannot judge imagery",
            }
        )
    if derived.source_brand and brand_counts.get(derived.source_brand, 0) >= PER_BRAND:
        found.append(
            {
                "code": "brand_over_represented",
                "detail": (
                    f"the library already holds {brand_counts[derived.source_brand]} "
                    f"references from {derived.source_brand}"
                ),
            }
        )
    if derived.industry and industry_counts.get(derived.industry, 0) >= PER_INDUSTRY:
        found.append(
            {
                "code": "industry_over_represented",
                "detail": (
                    f"the library already holds {industry_counts[derived.industry]} "
                    f"references from {derived.industry}"
                ),
            }
        )
    if not derived.why_it_works:
        found.append({"code": "no_principle", "detail": "nothing was written for why_it_works"})
    return found


def _media_type(data: bytes) -> str:
    if data[:4] == b"\x89PNG":
        return "image/png"
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return "image/png"
