"""Designing an email instead of choosing one.

The pipeline, and why it is shaped this way:

  **Brief.** What the email must achieve — goal, offer, urgency, audience,
  tone. Deliberately says nothing about shape. An archetype here is a
  description of a goal, never a layout, because naming a layout at this
  point settles the design before anything has been looked at. A reading
  task, so it is given to the checking model rather than the creative one.

  **Inspiration.** Several references, re-ranked for difference from each
  other, each shown as its picture, its written anatomy, and — for the six
  that have one — the exact structure it was built from. The picture matters:
  a model shown only structure learns structure, and the thing being asked
  for is taste.

  **One creative pass.** The story first — what the email says, beat by
  beat, each a different thing — then a section per beat, then the words.
  One model, once. It used to be two passes, a designer declaring slots and
  a writer filling them, on the theory that one model doing both bends copy
  to a layout. What two passes produced instead was an email that said its
  offer in the hero, again in a recap, and again in the close: the designer
  could not see the words and the writer could not see the email. The plan
  is stored, and readable by a person, so "the agent designed this" is
  checkable.

  **Checks on what came back.** The sequence of blocks is compared against
  every reference (past three quarters similar it is a reference with
  different words in it). Figures nobody can source are removed. The story
  is read off the assembled email for a section repeating an earlier one.

  **EmailSpec.** Assembled from the plan, validated by the same
  discriminated union everything else renders through, one band at a time,
  so a band that cannot be built costs that band and not the email.
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

import structlog
from pydantic import ValidationError
from sqlalchemy.orm import Session

from sendox_api.config import Settings
from sendox_api.design import blocks, renderer, story
from sendox_api.design import plan as plan_module
from sendox_api.design.inspiration import Candidate, Inspiration, gather
from sendox_api.design.kit import BrandKit
from sendox_api.design.plan import DesignPlan, TooClose, TooFewReferences
from sendox_api.design.references import REFERENCES
from sendox_api.design.spec import EmailSpec, Look, Section
from sendox_api.models import PromptLog
from sendox_api.services import (
    assets,
    figure_guard,
    generation,
    offer,
    prompt_assembly,
    prompts,
    retrieval,
)

log = structlog.get_logger(__name__)

AGENT = "design"
# What the one creative pass may be sent. It carries what two prompts used
# to carry between them — the block vocabulary, the brand, the catalogue, the
# pictures, the references, the output shape — and the default budget, sized
# for one of those, refused every brand with a long brand context. Most of
# this is the same from one email to the next and is read from the cache.
CREATE_TOKEN_BUDGET = 28_000

# Reading the request is not creative work: it runs on the checking model.
BRIEF_AGENT = "brief"

# Attempts at the whole of design, write and assemble.
#
# One loop, not two. Retrying the design and then separately retrying the
# assembly nests them, so a brief that goes wrong twice at each level costs
# six design calls — and a design call looks at six images and writes a plan,
# which is minutes, not seconds. Every rejection is the same kind of thing
# anyway: here is what was wrong, try again knowing it.
#
# Three is the ceiling because a model that has twice reproduced the same
# reference is not going to stop while it is still looking at it.
MAX_ATTEMPTS = 3


class CannotCompose(RuntimeError):
    """The design could not be produced. The caller falls back."""


class UnreadablePlan(ValueError):
    """The reply was not a plan — carrying the log row it came from.

    Without the row, a retry opens a second log entry and the record shows
    two generations that each failed once rather than one that took three
    goes, which is both untrue and harder to read.
    """

    def __init__(self, row: PromptLog, cause: Exception) -> None:
        self.row = row
        super().__init__(str(cause))


@dataclass
class Brief:
    goal: str = ""
    offer: str = ""
    urgency: str = ""
    audience: str = ""
    tone: str = ""
    archetype: str = ""
    key_products: list[str] = field(default_factory=list)
    constraints: list[str] = field(default_factory=list)

    def as_prompt_block(self) -> str:
        lines = [f"Goal: {self.goal}"]
        for label, value in (
            ("Offer", self.offer),
            ("Urgency", self.urgency),
            ("Audience", self.audience),
            ("Tone", self.tone),
            ("What it is for", self.archetype),
        ):
            if value.strip():
                lines.append(f"{label}: {value.strip()}")
        if self.key_products:
            lines.append("Products that matter: " + ", ".join(self.key_products))
        for item in self.constraints:
            lines.append(f"Constraint: {item}")
        return "\n".join(lines)

    @property
    def search_text(self) -> str:
        """What the library is searched with: the situation, not the shape."""
        return " ".join(
            [self.goal, self.offer, self.urgency, self.audience, self.tone, self.archetype]
        )


@dataclass
class Composition:
    """Everything one run produced, for storing and for showing."""

    brief: Brief
    plan: DesignPlan
    spec: EmailSpec
    inspirations: list[str]
    attempts: int
    rejected: list[str] = field(default_factory=list)
    similarity: float = 0.0
    closest: str = ""
    # What the same pass wrote for the envelope. Empty when the email was
    # designed for a subject line that already existed.
    subjects: list[str] = field(default_factory=list)
    preheader: str = ""


# ------------------------------------------------------------------ parsing


def only_json(text: str) -> dict[str, Any]:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        parts = cleaned.split("```")
        cleaned = parts[1] if len(parts) > 1 else cleaned
        if cleaned.startswith("json"):
            cleaned = cleaned[4:]
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start == -1 or end == -1:
        raise ValueError(f"no JSON object in the reply: {text[:200]}")
    try:
        parsed: dict[str, Any] = json.loads(cleaned[start : end + 1])
    except json.JSONDecodeError:
        # "Extra data": one complete object, then something after it — a
        # second object, a closing remark with a brace in it. The first
        # object is the answer; what follows it is not a reason to lose it.
        parsed, _ = json.JSONDecoder().raw_decode(cleaned[start:])
        if not isinstance(parsed, dict):
            raise
    return parsed


def _as_list(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value.strip()] if value.strip() else []
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    return []


def parse_brief(text: str) -> Brief:
    raw = only_json(text)
    return Brief(
        goal=str(raw.get("goal") or "").strip(),
        offer=str(raw.get("offer") or "").strip(),
        urgency=str(raw.get("urgency") or "").strip(),
        audience=str(raw.get("audience") or "").strip(),
        tone=str(raw.get("tone") or "").strip(),
        archetype=str(raw.get("archetype") or "").strip(),
        key_products=_as_list(raw.get("key_products")),
        constraints=_as_list(raw.get("constraints")),
    )


# ------------------------------------------------------------ prompt blocks


def _field_note(name: str, field: Any) -> str:
    """One field, as the designer needs to know it."""
    from pydantic import BaseModel

    from sendox_api.design.spec import ProductRef

    annotation = field.annotation
    required = field.is_required()
    bits: list[str] = []

    origin = getattr(annotation, "__origin__", None)
    args = getattr(annotation, "__args__", ())
    if annotation is ProductRef or ProductRef in args:
        low = next((m.min_length for m in field.metadata if hasattr(m, "min_length")), None)
        high = next((m.max_length for m in field.metadata if hasattr(m, "max_length")), None)
        if origin is list:
            bits.append(f"{low or 1} to {high} products" if high else "products")
        else:
            bits.append("exactly one product")
    elif origin is list:
        low = next((m.min_length for m in field.metadata if hasattr(m, "min_length")), None)
        high = next((m.max_length for m in field.metadata if hasattr(m, "max_length")), None)
        count = f"{low or 0} to {high}" if high else "any number"
        nested = next(
            (
                a
                for a in args
                if isinstance(a, type) and issubclass(a, BaseModel) and a is not ProductRef
            ),
            None,
        )
        if nested is not None:
            # A list of objects needs its object described, or the model
            # omits the field entirely — which is what happened to
            # `grouped_product_grid.groups`, a shape "list of 1 to 4" tells
            # nobody how to build.
            shape = ", ".join(f"{name}" for name in nested.model_fields if name != "block")
            bits.append(f"{count} objects in `props`, each with: {shape}")
        else:
            bits.append(f"list of {count}")
    elif annotation is bool:
        bits.append("true or false — a choice, so it goes in `props`")
    elif annotation is int:
        bits.append("a number — goes in `props`")
    elif getattr(annotation, "__name__", "") == "Literal" or (
        origin is None and hasattr(annotation, "__args__")
    ):
        bits.append("one of " + " | ".join(repr(a) for a in args) + " — goes in `props`")
    else:
        high = next((m.max_length for m in field.metadata if hasattr(m, "max_length")), None)
        if high:
            bits.append(f"text, max {high} chars")

    shape = ", ".join(bits) if bits else "text"
    return f"    - `{name}`{' (required)' if required else ''}: {shape}"


def blocks_block() -> str:
    """The blocks available, what each is for, and what each needs.

    Generated from the models rather than hand-written, which is the only
    version of this that stays true. The first attempts failed on exactly
    what a hand-written list would have omitted: that `product_grid_2` holds
    two products and not four, that `product_feature` takes one product
    rather than a list, and that `numbered_steps` is meaningless without its
    steps. None of that is guessable, and a model asked to guess it produces
    a plan that validates into nothing.
    """
    from sendox_api.design import spec as spec_module

    lines = [
        "# Blocks you can build from",
        "",
        "Text fields are filled by the copy slots you declare. Everything else —",
        "a style, a list of steps, a discount code — goes in `props`.",
        "",
        "`surface` is what a section sits on: `page` (the email's background),",
        "`soft` (the brand's quiet tint), `dark` (its dark colour, light type) or",
        "`accent` (its one loud colour). The colours are the brand's; you choose",
        "the role. An email that is one white column from top to bottom has no",
        "rhythm — set a group apart with `soft`, give one band weight with `dark`",
        "— and one where every band is a different colour has no calm. Use",
        "`accent` at most once.",
        "",
        "A picture in `image_row.images` is named exactly like any other picture:",
        "by its name in the list of pictures, as `image_url`.",
        "",
        "`feature_tiles.titles` and `.details`, and `numbered_steps.titles`, are",
        "writing: they go in `copy`, one line per tile or step, in order.",
        "",
        "`badge` is a few characters on every product photograph in a band —",
        "the offer in the merchant's own figures, or a word like New. It is",
        "writing too, and a figure in it must be one the merchant or the",
        "catalogue states.",
        "",
        "A hero is drawn as one composed picture from the brand's own fonts,",
        "colours and photograph. `hero_overlay.composition` chooses how:",
        "`overlay` sets the words over the photograph, `split` sets them on a",
        "band of the brand's colour above it, `framed` sets the photograph",
        "inside a border of the brand's colour with the words beneath.",
        "",
    ]
    for name, model in sorted(spec_module.BY_BLOCK.items()):
        doc = (model.__doc__ or "").strip().split("\n")[0]
        lines.append(f"- `{name}` — {doc}")
        for field_name, model_field in model.model_fields.items():
            if field_name == "block" or field_name in spec_module.SYSTEM_FIELDS:
                continue
            lines.append(_field_note(field_name, model_field))
    return "\n".join(lines)


# How many pictures to put in front of the designer. More is not better: a
# list of two hundred filenames is a list nobody reads to the end.
SHOWN_IMAGES = 50

# At most this many of any one product. A product carries six near-identical
# packshots, and alphabetical order put sixty of them at the top of the list
# — so the designer never reached a single room, which is the only kind of
# picture a hero wants.
PER_PRODUCT = 2


_SHOT_NOTE = {
    "scene": "scene — suits a hero or a lifestyle band",
    "product": "product shot — for a product block, not behind a headline",
    "detail": "close-up — a supporting image, not a hero",
    "graphic": "graphic with its own lettering — never put type over it",
}


def _worth_showing(
    images: dict[str, str], facts: dict[str, Any], order: Sequence[str] = ()
) -> list[str]:
    """The pictures most worth offering, best first.

    Described before undescribed, because a picture whose subject is known
    is one a design can choose on purpose. Wide before tall, because a hero
    is a wide band. And capped per product, so six angles on one pair of
    pyjamas cannot crowd out every room in the catalogue.

    `order` is the pool's own ranking — which pictures are of what *this*
    email is about. It decides between pictures the rules above cannot
    separate, which is most of them: the bands here are guards (never put
    type over lettering) and they used to be the whole answer, so a brief
    about bed linen was offered the widest photograph the brand owned
    whatever it was of.
    """
    position = {name: index for index, name in enumerate(order)}
    last = len(position)

    def rank(name: str) -> tuple[int, int, int, int, int, int, int]:
        row = facts.get(name)
        if row is None:
            return (0, 1, 1, 1, last, 1, 0)
        return (
            # A snapshot after everything that was photographed properly: it
            # is offered only when there is room left for it.
            1 if assets.is_casual(row) else 0,
            # What the merchant marked as theirs to lead with, then scenes:
            # a hero is chosen from the top of this list, and a hero wants a
            # room or a person, not the product on a white background.
            0 if assets.is_pinned(row) else 1,
            # Only a scene somebody has looked at. An undescribed picture
            # from a page is guessed to be one, and the guess is wrong for
            # every menu banner with a sale slogan printed on it — which is
            # exactly the picture that must not end up behind a headline.
            0 if assets.shot_of(row) == "scene" and (row.subject or "").strip() else 1,
            0 if (row.subject or "").strip() else 1,
            position.get(name, last),
            0 if row.orientation in ("landscape", "square") and row.width >= 900 else 1,
            -int(row.width or 0),
        )

    taken: dict[str, int] = {}
    out: list[str] = []
    for name in sorted(images, key=rank):
        row = facts.get(name)
        key = (getattr(row, "product_id", None) or name) if row is not None else name
        if taken.get(key, 0) >= PER_PRODUCT:
            continue
        taken[key] = taken.get(key, 0) + 1
        out.append(name)
        if len(out) >= SHOWN_IMAGES:
            break
    return out


def images_block(
    images: dict[str, str], pool: list[Any] | None = None, led_recently: Sequence[str] = ()
) -> str:
    """The pictures the brand has, by name, with what each is good for.

    Named rather than listed as URLs, because a design asks for "the folded
    towels" and should not have to carry a CDN path around to do it. What it
    names is resolved back to a URL at assembly; anything it names that is
    not here is rejected rather than rendered as a broken image.

    Shape and brightness are stated because they decide where a picture can
    go. A hero is a wide band with type over it, and a portrait packshot of
    a pillowcase makes a very tall one; a bright photograph cannot carry
    white type at all unless it is darkened first, which is worth the model
    knowing before it designs around one.
    """
    if not images:
        return "# Pictures available\n\nNone. Design without photography."

    facts: dict[str, Any] = {row.name: row for row in (pool or []) if getattr(row, "name", "")}
    # The pool arrives ranked for this email; its order is that ranking.
    order = [row.name for row in (pool or []) if getattr(row, "name", "")]
    lines = [
        "# Pictures available",
        "",
        "Name one of these exactly, in `image.source`. Never describe a picture "
        "you would like — if it is not on this list the brand does not have it.",
        "",
        "How pictures are used, which is how every brand's emails use them:",
        "- A hero or a lifestyle band takes a **scene**: people, a room, the product in use.",
        "- A **product shot** belongs in a product block, which already shows it. Do not",
        "  put a headline over a product on a plain background.",
        "- A **graphic** already has lettering on it. Show it on its own or not at all.",
        "- An email about a product or a launch leads with a scene marked **product in use**",
        "  where there is one: the thing being slept in, worn or held.",
        "- A **casual snapshot** is never the hero and never sits beside studio photographs.",
        "- When this list has pictures, an email with none is the wrong design, unless the",
        "  brief asks for a plain letter. A brand that photographs its products expects",
        "  to see them.",
        "",
    ]
    for name in _worth_showing(images, facts, order):
        row = facts.get(name)
        if row is None:
            lines.append(f"- {name}")
            continue
        # The ratio, not the label. A 2:3 portrait at 600px makes a 900px
        # hero, which is a good one; "portrait" on its own reads as a
        # warning and would rule out every room this brand has photographed.
        ratio = (row.height / row.width) if row.width else 1.0
        notes = [_SHOT_NOTE[assets.shot_of(row)], row.orientation]
        if assets.is_pinned(row):
            notes.insert(0, "chosen by the brand")
        if assets.shot_of(row) == "scene" and assets.shows_use(row):
            notes.append("product in use")
        if assets.is_casual(row):
            notes.append("casual snapshot")
        if name in led_recently:
            # A subscriber who opens three emails with the same photograph at
            # the top has seen one email three times.
            notes.append("led one of this brand's recent emails — lead with another scene")
        if ratio > 1.9:
            notes.append("very tall — a hero built on it is a long way to scroll")
        elif row.width >= 900:
            notes.append("big enough for a hero")
        notes.append(
            "already dark enough for white type"
            if row.text_color == "light"
            else "bright; it will be darkened if you overlay type"
        )
        # What it is a picture of, where that has been catalogued. This is
        # the line that makes choosing possible at all — without it a
        # designer is picking between forty filenames.
        subject = (row.subject or "").strip()
        described = f"{subject}. " if subject else ""
        lines.append(f"- {name} — {described}{', '.join(notes)}")
    return "\n".join(lines)


# How much of a reference's spec to show. Enough to see how a block was
# used; not so much that six of them crowd out the brief.
SKETCH_FIELDS = (
    "block",
    "align",
    "style",
    "on_dark",
    "pill",
    "badge",
    "joiner",
    "image_side",
    "mobile_order",
)


def _spec_sketch(spec: EmailSpec) -> str:
    """A reference's structure, with its copy stripped out.

    The words are the other brand's and must not be reused, so they are
    dropped and only the shape is kept — which is the part that is
    reusable, and the part the prompt is asking the model to learn from.
    """
    import json

    sections: list[dict[str, Any]] = []
    for section in spec.sections:
        dumped = section.model_dump()
        kept = {k: v for k, v in dumped.items() if k in SKETCH_FIELDS and v not in ("", None)}
        # Which slots the reference filled, without their contents.
        wrote = [
            k
            for k, v in dumped.items()
            if k not in SKETCH_FIELDS and isinstance(v, str) and v.strip()
        ]
        if wrote:
            kept["writes"] = wrote
        if dumped.get("products"):
            kept["products"] = len(dumped["products"])
        sections.append(kept)
    return json.dumps(sections, indent=None, ensure_ascii=False)


def library_block(inspirations: list[Inspiration]) -> str:
    """The moodboard, in words, in the order the pictures were attached.

    The order matters and is stated: the model is looking at six images and
    needs to know which is which, and "the first picture" is the only handle
    it has.
    """
    lines = [
        "# References you are looking at",
        "",
        "These are on the wall, not on a menu. Take ideas from several; reproduce none.",
        "",
    ]
    for index, item in enumerate(inspirations, start=1):
        lines.append(f"## Picture {index} — `{item.slug}` ({item.name})")
        if item.description:
            lines.append(item.description)
        if item.spec is not None:
            # The spec itself, not only the sequence of block names. How a
            # reference used a block — what it put in the eyebrow, whether
            # the hero's words sit top or bottom, which section carries the
            # code — is most of what makes it worth looking at, and it was
            # being loaded and then thrown away.
            lines.append("Built from:")
            lines.append("```json")
            lines.append(_spec_sketch(item.spec))
            lines.append("```")
        lines.append("")
    return "\n".join(lines)


# ------------------------------------------------------------------- stages


async def analyse(
    settings: Settings,
    session: Session,
    tenant_id: uuid.UUID,
    request: str,
    *,
    brand_context: str,
    product_context: str,
    requested_by: uuid.UUID | None = None,
) -> tuple[Brief, PromptLog | None]:
    """Stage A. What the email has to achieve, said plainly."""
    assembled = prompt_assembly.assemble(
        prompts.get("email.brief"),
        brand_context=brand_context,
        retrieved=retrieval.RetrievalResult(query=""),
        brief=request,
        product_context=product_context,
        schema=prompts.EMAIL_BRIEF_SCHEMA,
    )
    row, text = await generation.run(
        settings,
        session,
        tenant_id,
        agent=BRIEF_AGENT,
        assembled=assembled,
        requested_by=requested_by,
        readable=parse_brief,
    )
    return parse_brief(text), row


async def create(
    settings: Settings,
    session: Session,
    tenant_id: uuid.UUID,
    brief_block: str,
    inspirations: list[Inspiration],
    *,
    brand_context: str,
    product_context: str,
    requested_by: uuid.UUID | None = None,
    correction: str = "",
    existing: PromptLog | None = None,
) -> tuple[DesignPlan, PromptLog]:
    """The one creative pass: story, design and words. Raises if unreadable.

    `correction` is whatever went wrong last time, named. A retry that only
    says "try again" gets the same answer again.
    """
    assembled = prompt_assembly.assemble(
        prompts.get("email.create"),
        brand_context=brand_context,
        retrieved=retrieval.RetrievalResult(query=""),
        brief=brief_block,
        product_context=product_context,
        blocks=blocks_block(),
        library=library_block(inspirations),
        retry=correction,
        schema=prompts.EMAIL_CREATE_SCHEMA,
        budget=CREATE_TOKEN_BUDGET,
    )
    row, text = await generation.run(
        settings,
        session,
        tenant_id,
        agent=AGENT,
        assembled=assembled,
        requested_by=requested_by,
        existing_log=existing,
        images=[item.image for item in inspirations if item.image is not None],
    )
    try:
        return DesignPlan.model_validate(only_json(text)), row
    except (ValueError, ValidationError) as exc:
        raise UnreadablePlan(row, exc) from exc


def look_of(design_plan: DesignPlan) -> Look:
    """The plan's choices about the whole email, each one a step that exists.

    Read one at a time, so `density: "tight"` costs that one choice and not
    the other two.
    """
    chosen: dict[str, Any] = {}
    for name in ("density", "type_scale", "tile_ratio"):
        value = str((design_plan.look or {}).get(name) or "").strip().lower()
        try:
            Look.model_validate({name: value})
        except ValidationError:
            continue
        chosen[name] = value
    return Look(**chosen)


def brief_block(
    brief: Brief, request: str, guard: figure_guard.Guard, *, title: str = "", preview: str = ""
) -> str:
    """Everything the creative pass is told about this one email.

    The merchant's sentence is given as they wrote it, after our reading of
    it, and said to win: a reading is a summary, and the one thing a summary
    must never do is replace the figure the merchant typed.
    """
    lines = [brief.as_prompt_block()]
    if request.strip():
        lines += [
            "",
            "The merchant's own words. Where they differ from anything else here, these win:",
            f"> {request.strip()}",
        ]
    if title.strip() or preview.strip():
        lines += [
            "",
            "This email is sent under a subject line and preheader that are already",
            "written. Deliver on them; do not repeat them word for word, and leave",
            "`subject_lines` and `preheader` empty:",
        ]
        if title.strip():
            lines.append(f"- Subject: {title.strip()}")
        if preview.strip():
            lines.append(f"- Preheader: {preview.strip()}")
    else:
        lines += [
            "",
            "Nothing is written yet. The subject lines and the preheader are yours,",
            "with the rest.",
        ]
    lines += ["", guard.rule()]
    return "\n".join(lines)


def about_an_offer(request: str) -> bool:
    """Whether the merchant asked for an email about money off.

    Read from their own sentence and nothing else. Not from the catalogue —
    a shop with markdowns in it can still want a calm newsletter — and not
    from our reading of the brief, which is a summary and can add a sale the
    merchant never mentioned.
    """
    return bool(figure_guard.stated_percents(request)) or offer.mentions_a_sale(request)


# Said to the creative pass when the brief is not about an offer.
CALM = (
    "This email is not about an offer. The merchant asked for no sale, so it has no "
    'offer badge, no "reduced" or "on sale" wording, and no urgency. Products show '
    "what they cost today and nothing else, even where the catalogue marks one down."
)

SUBJECT_MAX = 5
PREHEADER_MAX_CHARS = 140


def envelope(design_plan: DesignPlan, guard: figure_guard.Guard) -> tuple[list[str], str]:
    """The subject lines and preheader the pass wrote, held to the same rules.

    The merchant's own figure is put back where another replaced it. A
    subject line that still states a figure nobody can source, or has a gap
    left in it for somebody to fill, is dropped — unless that would leave
    none, when the ones with gaps cut out are kept and the claim check asks.
    """
    from sendox_api.services import copy_guard

    lines = [
        copy_guard.mend(str(figure_guard.restate_within(str(line).strip(), guard)))
        for line in design_plan.subject_lines
        if str(line).strip()
    ]
    lines = list(dict.fromkeys(lines))
    sound = [s for s in lines if not guard.unsourced(s) and not copy_guard.problems(s)]
    if not sound:
        sound = [cleaned for cleaned in (copy_guard.clean(s)[0] for s in lines) if cleaned]
    preheader = str(figure_guard.restate_within(design_plan.preheader.strip(), guard))
    preheader, _ = guard.clean(preheader)
    preheader, _ = copy_guard.clean(preheader)
    return sound[:SUBJECT_MAX], preheader[:PREHEADER_MAX_CHARS].strip()


# ------------------------------------------------- plan plus copy to a spec


def _slot(filled: dict[str, Any], index: int, *names: str) -> Any:
    for name in names:
        value = filled.get(f"s{index}.{name}")
        if isinstance(value, list) and value:
            return value
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _is_writing(field: Any) -> bool:
    """Whether this field holds words, as opposed to a decision.

    A copy slot named after a boolean is the model making a reasonable
    mistake — `on_dark` reads like something to describe — and the cost is
    the whole email, because "Norsk merkevare med lager i Norge" is not a
    boolean. Structural fields take their value from `props` only.
    """
    from sendox_api.design.spec import Button

    annotation = field.annotation
    if annotation in (bool, int, float):
        return False
    if annotation is Button or Button in getattr(annotation, "__args__", ()):
        return True
    if annotation is str:
        return True
    # A list of strings is writing; a Literal is a choice between fixed
    # strings and is not.
    return getattr(annotation, "__origin__", None) is list and str in getattr(
        annotation, "__args__", ()
    )


def _wants_button(field: Any) -> bool:
    from sendox_api.design.spec import Button

    annotation = field.annotation
    return annotation is Button or Button in getattr(annotation, "__args__", ())


def _wants_string_list(field: Any) -> bool:
    annotation = field.annotation
    return getattr(annotation, "__origin__", None) is list and str in getattr(
        annotation, "__args__", ()
    )


def _coerce(
    field: Any,
    value: Any,
    existing: Any,
    kit: BrandKit,
    destinations: dict[str, str] | None = None,
) -> Any:
    """A written slot, in the shape the block's field actually wants.

    Two cases, both of which cost a whole email when they are not handled.

    A call to action is two things — words and a destination — but only the
    words are writing, so the writer returns a string and the destination
    comes from whatever the design put in `props`, falling back to the
    brand's site.

    `destinations` are the pages this email may send a reader to, by name —
    the shop's own collection page for what the email is about, and its home
    page. The plan names one, exactly as it names a product, and the URL is
    resolved here. Without it the first real run of a collection brief put
    "see all our sheets" on a button pointing at the shop's front door: the
    collection's address was in the context and the plan asked for it in
    words, and the renderer had nowhere to read it from.

    A list field like `numbered_steps.steps` is *also* writing, which is why
    telling the designer to put it in `props` does not work: it hands the
    slot to the writer, correctly, and the writer returns three lines. They
    arrive as a list, or as one string the writer separated itself.
    """
    if _wants_string_list(field):
        if isinstance(value, list):
            return value
        parts = [p.strip(" -•\t") for p in re.split(r"[\n|;]+", str(value))]
        return [p for p in parts if p]

    if isinstance(value, list):
        value = " ".join(str(v) for v in value)

    if not _wants_button(field):
        return value
    url = ""
    if isinstance(existing, dict):
        url = str(existing.get("url") or "")
    known = destinations or {}
    # A name resolves to its page; anything else is passed through, so a
    # product URL the design already resolved still works.
    resolved = known.get(url.strip().lower(), url)
    if not resolved or not resolved.startswith(("http://", "https://", "{")):
        resolved = known.get("collection", "") or kit.site_url or "#"
    return {"label": value, "url": resolved}


def _resolve_products_within(value: Any, product_ids: dict[str, str]) -> Any:
    """Turn catalogue titles into product references, however deep they sit.

    A grouped grid's products live inside its groups, and the model names
    them the way it names every other product — by title. Without this they
    arrive as strings where a `ProductRef` belongs and the block fails
    validation, which reads as the model getting the schema wrong when it
    was being consistent.
    """
    if isinstance(value, list):
        return [_resolve_products_within(item, product_ids) for item in value]
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, inner in value.items():
            if key == "products" and isinstance(inner, list):
                out[key] = [
                    {"product_id": product_ids[t]} if isinstance(t, str) and t in product_ids else t
                    for t in inner
                    if not isinstance(t, str) or t in product_ids
                ]
            else:
                out[key] = _resolve_products_within(inner, product_ids)
        return out
    return value


def _resolve_image(source: str, images: dict[str, str]) -> str:
    """A named image, resolved to a URL the brand owns, or nothing.

    Matched loosely because the plan says "the folded towels lifestyle shot"
    where the catalogue says "Ultramykt håndkle" — an exact-match lookup
    would reject almost everything the design legitimately asked for.
    """
    wanted = source.strip()
    if not wanted:
        return ""
    # Already a URL we handed it.
    if wanted in images.values():
        return wanted
    lowered = {name.lower(): url for name, url in images.items()}
    if wanted.lower() in lowered:
        return lowered[wanted.lower()]
    for name, url in lowered.items():
        if name and (name in wanted.lower() or wanted.lower() in name):
            return url
    log.info("composer.image_not_found", source=wanted[:80])
    return ""


def _unsourced_in(filled: dict[str, str | list[str]], guard: figure_guard.Guard) -> list[str]:
    found: list[str] = []
    for value in filled.values():
        for text in value if isinstance(value, list) else [value]:
            found += guard.unsourced(str(text))
    return list(dict.fromkeys(found))


def _scrubbed(
    filled: dict[str, str | list[str]], guard: figure_guard.Guard
) -> tuple[dict[str, str | list[str]], list[str]]:
    """Every slot, without the sentences that state an unsourced figure."""
    out: dict[str, str | list[str]] = {}
    removed: list[str] = []
    for key, value in filled.items():
        if isinstance(value, list):
            kept: list[str] = []
            for item in value:
                cleaned, found = guard.clean(str(item))
                kept.append(cleaned)
                removed += found
            out[key] = kept
        else:
            cleaned, found = guard.clean(str(value))
            out[key] = cleaned
            removed += found
    return out, list(dict.fromkeys(removed))


# Product blocks that hold a few, and the number from which a set of
# products is a grid whatever block the design reached for. Three, because
# three in any of these was three full-width cards on a phone: a grid keeps
# them two and one, on a phone and at full width alike.
ROWS_OF_PRODUCTS = ("product_card_stack", "product_grid_2", "product_grid_3")
GRID_FROM = 3

# Bands that frame an email without being what it says.
FURNITURE = ("logo_header", "footer", "announcement_bar", "fine_print", "usp_row", "icon_usp_row")
MIN_SECTIONS_AFTER_REPAIR = 4


def _validated(model: Any, props: dict[str, Any]) -> Any:
    """The section, mended first if it does not validate as it stands.

    The importer's repairs — a string too long for its field, a list over its
    ceiling, a choice outside its list — are the same near-misses a designing
    model makes, so they are applied here too rather than paid for with a
    redesign.
    """
    try:
        return model.model_validate(props)
    except ValidationError:
        from sendox_api.services import library_derive

        mended = library_derive.coerce_sections({"sections": [props]})["sections"]
        if not mended:
            raise
        return model.model_validate(mended[0])


def _product_capacity(field: Any) -> int | None:
    """How many products a field holds, or None if it is not a product field."""
    from sendox_api.design.spec import ProductRef

    annotation = field.annotation
    args = getattr(annotation, "__args__", ())
    if annotation is ProductRef:
        return 1
    if getattr(annotation, "__origin__", None) is list and ProductRef in args:
        high = next((m.max_length for m in field.metadata if hasattr(m, "max_length")), None)
        return int(high) if high else 99
    return None


def to_spec(
    design_plan: DesignPlan,
    filled: dict[str, str | list[str]],
    kit: BrandKit,
    *,
    product_ids: dict[str, str],
    images: dict[str, str] | None = None,
    destinations: dict[str, str] | None = None,
    title: str = "",
    preview: str = "",
    built: list[int] | None = None,
) -> EmailSpec:
    """Assemble the spec the renderer takes.

    `built`, when given, is filled with the positions in the plan of the
    sections that made it into the spec, so the caller can make the plan say
    what was built rather than what was hoped for.

    Three kinds of value meet here. Structural `props` go in as the design
    gave them. Copy slots fill the text fields they are named after. Products
    are looked up by catalogue title and turned into references — never
    prices or URLs, which are resolved from the live sync at render time.

    Products are clamped to what the block holds rather than overflowing it.
    A design that names four products for a two-up grid has made a judgement
    about which four matter, in order, and taking the first two keeps that
    judgement; failing the whole email throws it away over an off-by-two.
    """
    from sendox_api.design import spec as spec_module

    def build(index: int, planned: Any) -> Section:
        model = spec_module.BY_BLOCK.get(planned.block)
        if model is None:
            raise ValueError(
                f"section s{index}: `{planned.block}` is not a block. "
                f"Use one of the block types you were given."
            )

        fields = model.model_fields
        props: dict[str, Any] = {"block": planned.block}

        # Structural decisions first, so a copy slot of the same name wins.
        # Taken from `props` and from anything the model wrote beside
        # `block`, because both are places it reasonably puts them.
        structural = {**(planned.model_extra or {}), **planned.props}
        for key, value in structural.items():
            if key in fields and key != "block" and key not in spec_module.SYSTEM_FIELDS:
                props[key] = _resolve_products_within(value, product_ids)

        for slot in planned.copy_slots:
            value = _slot(filled, index, slot.name)
            if not value:
                continue
            target = slot.name if slot.name in fields else ("button" if slot.name == "cta" else "")
            if not target or not _is_writing(fields[target]):
                continue
            props[target] = _coerce(fields[target], value, props.get(target), kit, destinations)

        # An image the brand actually has, or none. The plan names a source
        # in words — a product title, an asset name — and a model asked for
        # a picture will happily invent a plausible URL for one. Resolving
        # through what the sync and the brand profile actually hold is the
        # difference between an email with a photograph in it and an email
        # with a broken image icon where the photograph should be.
        if "image_url" in fields and planned.image and planned.image.source:
            found = _resolve_image(planned.image.source, images or {})
            if found:
                props["image_url"] = found
            elif planned.block == "hero_overlay":
                # The words are worth keeping; only the photograph is
                # missing. They go on a band of the brand's colour instead.
                model = spec_module.BY_BLOCK["hero_text"]
                props = {
                    key: value
                    for key, value in props.items()
                    if key in ("eyebrow", "headline", "body", "button")
                }
                props["block"] = "hero_text"
            elif fields["image_url"].is_required():
                # Named, required, and not a picture the brand has. Said
                # plainly, because "image_url: field required" would send the
                # model looking for a missing field rather than for the
                # photograph it invented.
                raise ValueError(
                    f"section s{index} ({planned.block}) asks for the image "
                    f"'{planned.image.source}', which this brand does not have. "
                    f"Name one of the pictures listed, or use a block that "
                    f"needs no photograph."
                )

        # A row of pictures names each one the same way, inside `images`.
        # Anything the brand does not have is left out, and a row that ends
        # up with fewer than two is not a row: said plainly, so the next
        # attempt names real pictures or uses another block.
        if "images" in fields and isinstance(props.get("images"), list):
            found_all: list[dict[str, str]] = []
            for item in props["images"]:
                source = (
                    item
                    if isinstance(item, str)
                    else str(item.get("image_url") or item.get("source") or "")
                    if isinstance(item, dict)
                    else ""
                )
                url = _resolve_image(source, images or {})
                if url and url not in [one["image_url"] for one in found_all]:
                    alt = str(item.get("alt") or "") if isinstance(item, dict) else ""
                    found_all.append({"image_url": url, "alt": alt[:160]})
            if len(found_all) < 2:
                raise ValueError(
                    f"section s{index} ({planned.block}) needs at least two pictures this "
                    f"brand has, named from the list. Name two to four of them in "
                    f"`props.images`, or use a block that needs fewer."
                )
            props["images"] = found_all[:4]

        named = [t for t in planned.products if t in product_ids]

        # Four or more is a grid. A row each for six products was six screens
        # on a phone, and a two-up block given six showed two of them. What
        # the design said about the band — its surface, its badge, the words
        # on its button — goes with it.
        if len(named) >= GRID_FROM and planned.block in ROWS_OF_PRODUCTS:
            model = spec_module.BY_BLOCK["grouped_product_grid"]
            fields = model.model_fields
            props = {
                "block": "grouped_product_grid",
                "surface": props.get("surface", "page"),
                "badge": props.get("badge", ""),
                "button_label": props.get("button_label") or props.get("link_label") or "",
            }

        for field_name, model_field in fields.items():
            capacity = _product_capacity(model_field)
            if capacity is None or not named:
                continue
            refs = [{"product_id": product_ids[t]} for t in named[:capacity]]
            props[field_name] = refs[0] if capacity == 1 else refs

        # A grid of groups, designed as a plain list of products. The design
        # for the studio's putetrekk sale named six pillowcases beside the
        # section and no `groups` inside it — a reasonable way to say "these
        # six" — and the whole band was dropped for a missing field while
        # the sidebar still listed it. The products are the content; they
        # are put in groups of four under the heading the section was given.
        if "groups" in fields and not props.get("groups") and named:
            heading = _slot(filled, index, "heading")
            label = str(heading[0] if isinstance(heading, list) and heading else heading or "")
            per_group = 4
            props["groups"] = [
                {
                    "heading": (label if start == 0 else "")[:60],
                    "products": [
                        {"product_id": product_ids[t]} for t in named[start : start + per_group]
                    ],
                }
                for start in range(0, len(named), per_group)
            ][:6]

        # `BY_BLOCK` is built from the union itself, so whatever comes back
        # is a member of it — but it is typed as its base class, and casting
        # here is honest about where the knowledge lives.
        section = cast(Section, _validated(model, props))

        # A band that draws itself from the brand kit, for a brand whose kit
        # has nothing for it: a reassurance row with no reassurances renders
        # as no markup at all, silently. Better left out here, by name, than
        # listed as designed and absent from the email.
        if not renderer.refs(section) and not blocks.render_section(section, kit, []).strip():
            raise ValueError(
                f"section s{index} ({planned.block}) has nothing to show for this brand"
            )
        return section

    sections: list[Section] = []
    left_out: list[str] = []
    for index, planned in enumerate(design_plan.sections, start=1):
        try:
            sections.append(build(index, planned))
            if built is not None:
                built.append(index - 1)
        except (ValueError, ValidationError) as exc:
            # One band that cannot be built is one band, not the email. It
            # used to send the whole design back to be drawn again — another
            # minute and a half of model time, in half of all emails, to fix
            # what was usually a missing list or a picture nobody has.
            left_out.append(f"s{index} ({planned.block}): {str(exc)[:160]}")

    if left_out:
        log.info("composer.sections_left_out", left_out=left_out, kept=len(sections))
    # Unless what is left is not an email: then it is designed again, and
    # told why, exactly as before.
    substance = [s_ for s_ in sections if s_.block not in FURNITURE]
    if left_out and (len(sections) < MIN_SECTIONS_AFTER_REPAIR or len(substance) < 2):
        raise ValueError("too little of the design could be built — " + "; ".join(left_out[:4]))

    return EmailSpec(title=title or design_plan.idea[:200], preview=preview, sections=sections)


def thumbnail_dirs(settings: Settings) -> list[Path]:
    """Everywhere a reference's picture might be, best guess first.

    Uploads go to `library_dir`; the seeded references ship with the web app
    and are served by it. Both are real and a reference from either has to
    reach the model, so both are searched. The package-relative fallback
    covers being run from somewhere other than `apps/api`.
    """
    here = Path(__file__).resolve()
    candidates = [
        Path(settings.library_dir),
        Path(settings.library_seed_dir),
        here.parents[4] / "web" / "public" / "library",
    ]
    seen: list[Path] = []
    for directory in candidates:
        resolved = directory.resolve()
        if resolved.is_dir() and resolved not in seen:
            seen.append(resolved)
    return seen


def candidates_from(rows: list[Any]) -> list[Candidate]:
    """Library rows, reduced to what selection needs.

    Archetypes and references are both kept. An archetype describes a goal
    and carries no picture; it still sharpens what the email is for, which is
    exactly the thing the brief is about.
    """
    from sendox_api.design.inspiration import tokenise

    out: list[Candidate] = []
    for row in rows:
        description = " ".join(
            part for part in (row.goal, row.when_to_use, row.notes, row.pitfall) if part
        ).strip()
        out.append(
            Candidate(
                slug=row.slug,
                name=row.name,
                description=description,
                kind=row.kind,
                image_url=row.image_url,
                tokens=tokenise(" ".join([row.name, description, " ".join(row.structure or [])])),
            )
        )
    return out


async def compose(
    settings: Settings,
    session: Session,
    tenant_id: uuid.UUID,
    request: str,
    kit: BrandKit,
    *,
    library_rows: list[Any],
    brand_context: str = "",
    product_context: str = "",
    product_ids: dict[str, str],
    images: dict[str, str] | None = None,
    asset_pool: list[Any] | None = None,
    led_recently: Sequence[str] = (),
    image_counts: str = "",
    destinations: dict[str, str] | None = None,
    critique: str = "",
    requested_by: uuid.UUID | None = None,
    title: str = "",
    preview: str = "",
    brief: Brief | None = None,
) -> Composition:
    """The whole pipeline, A through E.

    `brief` is the reading of the request from an earlier pass, when there
    was one. A redesign after the visual review is the same email asked for
    by the same sentence; reading the request again cost eleven seconds a
    round to arrive at the same brief.

    `title` and `preview` are the subject and preheader, when a draft
    already has them: an email is designed to deliver on the subject line a
    merchant has seen. With neither, the same pass writes them, so the
    envelope and the email are one voice stating one offer.
    """
    if brief is None:
        brief, _ = await analyse(
            settings,
            session,
            tenant_id,
            request,
            brand_context=brand_context,
            product_context=product_context,
            requested_by=requested_by,
        )

    # The designer sees the catalogue *and* what photography exists; the
    # writer sees only the catalogue, because a list of picture names is
    # nothing a sentence is written from.
    design_context = f"{product_context}\n\n{images_block(images or {}, asset_pool, led_recently)}"
    if image_counts:
        design_context += f"\n\n{image_counts}"

    # Only library entries that have a picture. An archetype is a
    # description of a goal — "clear outgoing stock" — and belongs to the
    # brief, which has already been written by this point. Letting
    # archetypes compete for moodboard places is how a sale brief came to be
    # shown five paragraphs and one photograph: their wording matches a sale
    # brief closely, and none of them can teach a model what a sale email
    # looks like.
    designs = [row for row in library_rows if getattr(row, "image_url", None)]
    inspirations = gather(
        candidates_from(designs or library_rows),
        brief.search_text,
        thumbnail_dirs(settings),
    )

    # One loop over the things that can be wrong with what came back: it is
    # not a readable plan, it is a reference reproduced, it states a figure
    # nobody can source, it does not assemble, or it says the same thing
    # twice. All are the same kind of problem — here is what was wrong, try
    # again knowing it — and separate loops for each multiply into minutes of
    # model time for no extra correction.
    rejected: list[str] = []
    guard = figure_guard.Guard(session, tenant_id, request)
    told = brief_block(brief, request, guard, title=title, preview=preview)
    # Whether this email is about money off at all. A newsletter is not, and
    # a catalogue with markdowns in it does not make it one.
    calm = not about_an_offer(request)
    if calm:
        told += "\n\n" + CALM
    figures_refused = figures_removed = 0
    # A critic looked at the last attempt and said what was wrong with it.
    # It enters the same channel as a rejected plan, because it is the same
    # kind of information.
    correction = critique
    design_plan: DesignPlan | None = None
    spec: EmailSpec | None = None
    existing: PromptLog | None = None
    # An email that assembled but repeats itself is kept while it is written
    # again: the second go is not guaranteed to assemble at all.
    kept: tuple[DesignPlan, EmailSpec] | None = None
    asked_about_figures = asked_about_story = asked_about_quotes = False
    asked_about_voice = False
    attempts = 0

    for attempt in range(1, MAX_ATTEMPTS + 1):
        attempts = attempt
        last = attempt == MAX_ATTEMPTS
        design_plan, spec = None, None
        try:
            design_plan, existing = await create(
                settings,
                session,
                tenant_id,
                told,
                inspirations,
                brand_context=brand_context,
                product_context=design_context,
                requested_by=requested_by,
                correction=correction,
                existing=existing,
            )
        except UnreadablePlan as exc:
            existing = exc.row
            rejected.append(f"unreadable plan: {exc}")
            correction = (
                "# Your previous attempt was rejected\n\n"
                f"It could not be read as the schema: {exc}\n\n"
                "Return the schema exactly, with no prose around it."
            )
            continue

        try:
            plan_module.check(design_plan, REFERENCES)
        except TooClose as exc:
            rejected.append(str(exc))
            correction = f"# Your previous attempt was rejected\n\n{exc}"
            log.info(
                "composer.too_close",
                tenant=str(tenant_id),
                reference=exc.slug,
                similarity=exc.score,
                attempt=attempt,
            )
            design_plan = None
            continue
        except TooFewReferences as exc:
            rejected.append(str(exc))
            correction = f"# Your previous attempt was rejected\n\n{exc}"
            log.info(
                "composer.too_few_references",
                tenant=str(tenant_id),
                used=exc.used,
                attempt=attempt,
            )
            design_plan = None
            continue

        # No source means no number. The merchant's own figure is put back
        # where a catalogue figure replaced it; anything else unsourced is
        # asked about once, by name, and after that its sentence is removed.
        # See `figure_guard`.
        filled = figure_guard.restate_within(design_plan.written, guard)
        invented = _unsourced_in(filled, guard)
        if invented and not asked_about_figures and not last:
            asked_about_figures = True
            figures_refused = len(invented)
            rejected.append(f"unsourced figures: {', '.join(invented[:6])}")
            correction = figure_guard.correction(invented)
            log.info("composer.figures_refused", tenant=str(tenant_id), figures=invented[:8])
            design_plan = None
            continue
        if invented:
            filled, removed = _scrubbed(filled, guard)
            figures_removed = len(removed)
        design_plan.rewrite(filled)
        subjects, preheader = ([], "") if title.strip() else envelope(design_plan, guard)
        design_plan.subject_lines, design_plan.preheader = subjects, preheader

        try:
            built: list[int] = []
            spec = to_spec(
                design_plan,
                filled,
                kit,
                product_ids=product_ids,
                images=images,
                destinations=destinations,
                title=(title or (subjects[0] if subjects else "") or brief.goal)[:200],
                preview=(preview or preheader or brief.offer or brief.goal)[:200],
                built=built,
            )
            spec.look = look_of(design_plan)
            # The plan says what was built. A band left out above is left
            # out of the plan too, or the merchant is shown a design with
            # nine sections beside an email with seven.
            design_plan.sections = [design_plan.sections[i] for i in built]
        except (ValueError, ValidationError) as exc:
            rejected.append(f"did not assemble: {exc}")
            correction = (
                "# Your previous design could not be built\n\n"
                f"{exc}\n\n"
                "Read the block list again — it states every field each block "
                "takes, which are required, and how many products each holds. "
                "Structural values go in `props`; writing goes in `copy`."
            )
            log.info(
                "composer.spec_rejected",
                tenant=str(tenant_id),
                attempt=attempt,
                error=str(exc)[:200],
            )
            design_plan, spec = None, None
            continue

        # The story, read off the email. A section that only restates is
        # taken out here; anything else that repeats is written again, once.
        story.one_heading(spec)
        again = story.repeats(spec)
        gone = {repeat.index for repeat in again if repeat.block in story.RESTATEMENTS}
        if gone:
            log.info("composer.restatements_removed", blocks=[spec.sections[i].block for i in gone])
            spec.sections = [s for i, s in enumerate(spec.sections) if i not in gone]
            design_plan.sections = [s for i, s in enumerate(design_plan.sections) if i not in gone]
            again = story.repeats(spec)
        if calm:
            for section in spec.sections:
                if getattr(section, "badge", ""):
                    section.badge = ""  # type: ignore[union-attr]

        quoted = story.invented_quotes(spec, f"{brand_context}\n{product_context}\n{request}")
        if quoted and not asked_about_quotes and not last:
            asked_about_quotes = True
            kept = (design_plan, spec)
            rejected.append("quotes nobody said: " + "; ".join(quoted[:3]))
            correction = story.quotes_correction(quoted)
            log.info("composer.invented_quotes", tenant=str(tenant_id), quotes=quoted[:3])
            continue
        if quoted:
            story.unquoted(spec, quoted)

        spoken = story.customer_voice(
            spec, f"{brand_context}\n{product_context}\n{request}", kit.language
        )
        if spoken and not asked_about_voice and not last:
            asked_about_voice = True
            kept = (design_plan, spec)
            rejected.append("a customer's voice nobody said: " + "; ".join(spoken[:3]))
            correction = story.voice_correction(spoken)
            log.info("composer.customer_voice", tenant=str(tenant_id), lines=spoken[:3])
            continue
        if spoken:
            log.warning("composer.customer_voice_kept", tenant=str(tenant_id), lines=spoken[:3])

        if not story.opens_with_a_hook(spec) and not asked_about_story and not last:
            asked_about_story = True
            kept = (design_plan, spec)
            rejected.append("no hook: the email does not open with a hero")
            correction = story.NO_HOOK
            log.info("composer.no_hook", tenant=str(tenant_id), first=spec.sections[1].block)
            continue
        if again and not asked_about_story and not last:
            asked_about_story = True
            kept = (design_plan, spec)
            rejected.append("repeats itself: " + "; ".join(r.as_note() for r in again[:4]))
            correction = story.correction(again)
            log.info(
                "composer.story_repeats",
                tenant=str(tenant_id),
                repeats=[repeat.as_note() for repeat in again[:4]],
            )
            continue
        break

    if (design_plan is None or spec is None) and kept is not None:
        design_plan, spec = kept

    if design_plan is None or spec is None:
        raise CannotCompose(
            f"no usable design in {MAX_ATTEMPTS} attempts: {rejected[-1] if rejected else ''}"
        )

    closest, score = plan_module.closest_reference(design_plan, REFERENCES)
    log.info(
        "composer.composed",
        tenant=str(tenant_id),
        sections=len(spec.sections),
        references=design_plan.references,
        attempts=attempts,
        closest=closest,
        similarity=score,
        figures_refused=figures_refused,
        figures_removed=figures_removed,
    )
    return Composition(
        brief=brief,
        plan=design_plan,
        spec=spec,
        inspirations=[item.slug for item in inspirations],
        attempts=attempts,
        rejected=rejected,
        similarity=score,
        closest=closest,
        subjects=list(design_plan.subject_lines),
        preheader=design_plan.preheader,
    )
