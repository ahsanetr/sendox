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


def blocks_for_import() -> str:
    """The blocks, described as the flat object an `EmailSpec` section is.

    Not `composer.blocks_block()`, which was the first version of this and the
    reason every import came back invalid. That description is written for the
    *design plan*: its opening line says text fields are filled by copy slots
    and everything else goes in `props`, because the composer has an assembly
    step that flattens the two into a section afterwards. The importer has no
    such step — it asks for an `EmailSpec` directly — so the model dutifully
    produced `{"block": "hero_overlay", "props": {...}}` for twenty-three of
    twenty-eight files and every one of them failed validation with the fields
    "missing".

    Generated from the models, like the composer's, so a block added to the
    union reaches this the same day.
    """
    from sendox_api.design import spec as spec_module

    lines = [
        "# The blocks you may use",
        "",
        "A section is a **flat object**: `block` plus that block's own fields,",
        "at the top level. There is no `props`, no `copy`, no nesting.",
        "",
        '    {"block": "hero_overlay", "image_url": "", "headline": "Winter sale",',
        '     "body": "Up to 40% off", "align": "bottom"}',
        "",
    ]
    for name, model in sorted(spec_module.BY_BLOCK.items()):
        fields = []
        # `named`, not `field`: `dataclasses.field` is imported at the top of
        # this module and a loop variable of the same name shadows it.
        for named, info in model.model_fields.items():
            if named == "block":
                continue
            mark = "" if info.is_required() else ", optional"
            fields.append(f"      {named}: {_shape(info.annotation, named)}{mark}")
        doc = (model.__doc__ or "").strip().split("\n")[0]
        lines.append(f"- `{name}` — {doc}")
        lines.extend(fields or ["      no fields"])
    lines += [
        "",
        "**`surface`** is what a section sits on: `page` (the email's own",
        "background), `soft` (a pale tint that sets a group apart), `dark` (a dark",
        "band with light type) or `accent` (the one loud colour). Describe what",
        "the original does band by band — a grey band behind a product group is",
        "`soft`, a black one is `dark` — and leave it `page` where the band is",
        "simply the background. Never a colour value.",
        "",
        "**Lists that go together.** `feature_tiles.titles` and `.details` are two",
        "lists in the same order: the first title has the first detail. The same",
        "for `numbered_steps.steps` and `.titles`. A row of icons with a line under",
        "each is `feature_tiles`; numbered cards each with their own name are",
        "`numbered_steps` with `style: cards`.",
        "",
        "**Footer.** `full` when the original's footer has a menu, social links or",
        "contact details; `simple` when it is a logo and an unsubscribe line.",
        "",
        "**Every required field must be present**, even when you have nothing to",
        "put in it: use an empty string rather than leaving the key out.",
        "",
        "**Products.** A product block refers to products by id. You are describing",
        "somebody else's email and have no ids, so make one from the product's",
        "visible name — lower case, hyphens, no spaces — and put the name itself in",
        "`meta`:",
        "",
        '    {"block": "product_grid_2", "products": ['
        '{"product_id": "relaxed-fit-zip-hoodie", "meta": "Relaxed Fit Zip Hoodie"},',
        '     {"product_id": "wide-leg-trouser", "meta": "Wide Leg Trouser"}]}',
        "",
        "Never invent a price. The renderer shows what the id resolves to, and for",
        "a reference that is the name you gave it and nothing else.",
    ]
    return "\n".join(lines)


# Fields whose Python type says `str` and whose real domain is narrower.
#
# Found by reading every interpolation in `blocks.py` rather than by guessing:
# of everything a spec carries, exactly two reach an MJML *attribute*, where a
# wrong value is not a cosmetic problem but a 422 that loses the whole
# document. Everything else interpolated there comes from the brand kit or
# from our own logic, and every other spec field is text content, where any
# string is a legal string.
#
#   height   -> `height` and `background-height` on mj-hero: a CSS length.
#   backdrop -> `background-color` on mj-hero: a colour.
#
# URLs are here for a different reason. A bad one compiles perfectly and
# renders a broken image, which is worse than a 422 because nothing reports
# it — the reference just quietly has a hole in it.
#
# This table is the whole class, in one place, rather than one field per
# round of fixes: `height` cost a round, and `backdrop` was one hero away
# from costing the next.
LENGTH = re.compile(r"^\d+(?:\.\d+)?(px|%)$")
COLOUR = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$")
LINK = re.compile(r"^(?:https?://|/|cid:)")

DOMAINS: dict[str, str] = {
    "height": "length",
    "width": "length",
    "backdrop": "colour",
    "background": "colour",
    "color": "colour",
    "colour": "colour",
    "image_url": "url",
    "url": "url",
}

DOMAIN_WORDS = {
    "length": 'a CSS length like "420px" — never a word like "medium"',
    "colour": 'a hex colour like "#1A1A1A" — never a name like "dark navy"',
    "url": "one of the URLs listed above, exactly as written, or an empty string",
}


def _mend(value: Any, info: Any) -> Any:
    """Apply the same repairs inside lists and nested objects.

    The repairs were written for a section's own keys and the full batch found
    the gap one level down: `grouped_product_grid.groups[0].products` with
    eight items where four are allowed, and a `meta` of 140 characters inside
    a `ProductRef`. Same two rules — trim a list to its ceiling, trim a string
    to its limit — applied wherever they belong rather than only at the top.
    """
    import typing

    from pydantic import BaseModel

    annotation = info.annotation if hasattr(info, "annotation") else info
    origin = typing.get_origin(annotation)
    args = typing.get_args(annotation)

    if isinstance(value, list) and origin in (list, set, tuple):
        ceiling = _max_length(info)
        inner = args[0] if args else None
        items = [
            _mend_model(item, inner)
            if isinstance(item, dict) and isinstance(inner, type) and issubclass(inner, BaseModel)
            else item
            for item in value
        ]
        return items[:ceiling] if ceiling is not None else items

    if isinstance(value, dict):
        real = [arg for arg in args if arg is not type(None)] or [annotation]
        nested = real[0]
        if isinstance(nested, type) and issubclass(nested, BaseModel):
            return _mend_model(value, nested)
    return value


def _mend_model(value: dict[str, Any], model: Any) -> dict[str, Any]:
    """One nested object, with its own strings and lists brought into range."""
    out: dict[str, Any] = {}
    for named, item in value.items():
        info = model.model_fields.get(named)
        if info is None:
            continue
        if isinstance(item, str):
            longest = _max_length(info)
            out[named] = item[:longest] if longest is not None and len(item) > longest else item
            continue
        out[named] = _mend(item, info)
    return out


def _max_length(info: Any) -> int | None:
    """The `max_length` a field declares, if it declares one."""
    for item in getattr(info, "metadata", ()) or ():
        found = getattr(item, "max_length", None)
        if isinstance(found, int):
            return found
    return None


def _domain_ok(domain: str, value: str) -> bool:
    if domain == "length":
        return bool(LENGTH.match(value))
    if domain == "colour":
        return bool(COLOUR.match(value))
    return value == "" or bool(LINK.match(value))


def _shape(annotation: Any, named: str = "") -> str:
    """What a field will accept, in words a model can follow.

    The first version of this listed field *names* and whether they were
    required, and nothing about their type — so `button` came back as the
    string "SHOP NOW" rather than `{"label": ..., "url": ...}`, `align` as
    "center" where only top and bottom exist, and `pill` as a string. Shape
    errors replaced the nesting errors one for one.

    Read off the annotations rather than written down, so a field that changes
    type says so here the same day.
    """
    import typing

    from pydantic import BaseModel

    origin = typing.get_origin(annotation)
    args = typing.get_args(annotation)

    if origin is typing.Literal:
        return "one of " + " | ".join(f'"{value}"' for value in args)
    if origin in (list, set, tuple):
        inner = _shape(args[0]) if args else "text"
        return f"a list of {inner}"
    if origin is typing.Union or str(origin) == "<class 'types.UnionType'>":
        real = [arg for arg in args if arg is not type(None)]
        rendered = " or ".join(_shape(arg) for arg in real)
        return f"{rendered}, or null"
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        inner = ", ".join(
            f"{named}: {_shape(info.annotation)}" for named, info in annotation.model_fields.items()
        )
        return "{" + inner + "}"
    if named in DOMAINS and annotation in (str, str | None):
        return DOMAIN_WORDS[DOMAINS[named]]
    if annotation is bool:
        return "true or false"
    if annotation in (int, float):
        return "a number"
    return "text"


def flatten_sections(spec: dict[str, Any]) -> dict[str, Any]:
    """Lift a section's `props` up into the section.

    Belt and braces beside the prompt. A model shown a flat example will still
    nest sometimes, and the cost of accepting both shapes is four lines, while
    the cost of refusing one is a file that has to be read again at the price
    of another vision call.
    """
    sections = spec.get("sections")
    if not isinstance(sections, list):
        return spec
    lifted: list[Any] = []
    for section in sections:
        if isinstance(section, dict) and isinstance(section.get("props"), dict):
            inner = section.pop("props")
            section = {**inner, **section}
        lifted.append(section)
    return {**spec, "sections": lifted}


def coerce_sections(spec: dict[str, Any]) -> dict[str, Any]:
    """Repair the near-misses rather than rejecting the whole description.

    A spec is all-or-nothing: one optional field of the wrong shape and the
    entire email is "no usable spec", which costs another vision call to ask
    again. These three slips accounted for every remaining failure after the
    nesting was fixed, and each has one obvious reading:

    * a button given as `"SHOP NOW"` means `{"label": "SHOP NOW", "url": ""}`;
    * `"true"` means `true`;
    * a Literal given a value outside its list — `align: "center"` where only
      top and bottom exist — means the model had something in mind the block
      cannot express, and the field is optional, so the default is a better
      answer than discarding the email.

    Anything not understood is dropped rather than guessed at. A key the block
    does not have is not information, and leaving it in only fails validation
    later.
    """
    import typing

    from pydantic import BaseModel

    from sendox_api.design import spec as spec_module

    sections = spec.get("sections")
    if not isinstance(sections, list):
        return spec

    mended: list[Any] = []
    for section in sections:
        if not isinstance(section, dict):
            continue
        model = spec_module.BY_BLOCK.get(str(section.get("block")))
        if model is None:
            # A block that does not exist cannot be rendered under any
            # reading, and keeping it fails the whole spec.
            continue
        out: dict[str, Any] = {"block": section.get("block")}
        for named, value in section.items():
            if named in spec_module.SYSTEM_FIELDS:
                # Written by this system when the email is built. A model
                # that fills one in is describing something it cannot know.
                continue
            if named == "block":
                continue
            info = model.model_fields.get(named)
            if info is None:
                continue
            annotation = info.annotation
            args = typing.get_args(annotation)
            real = [arg for arg in args if arg is not type(None)]

            if typing.get_origin(annotation) is typing.Literal and value not in args:
                continue
            domain = DOMAINS.get(named)
            if domain and isinstance(value, str) and not _domain_ok(domain, value):
                # A real intention the block cannot express — `height:
                # "medium"`, `backdrop: "dark navy"`, a URL from the brand's
                # own CDN. MJML rejects the whole document over the first two
                # and silently renders a hole for the third, so the block's
                # own default beats any of them.
                #
                # Unless the field is required, where dropping it is the one
                # thing worse than keeping it: `hero_overlay.image_url` has no
                # default, so a dropped one fails validation with "field
                # required" and the email is lost for the opposite reason. An
                # empty string is a legal value there, and the renderer
                # already drops a band with no picture rather than drawing a
                # hole.
                if info.is_required():
                    out[named] = ""
                continue

            if isinstance(value, str):
                longest = _max_length(info)
                if longest is not None and len(value) > longest:
                    # `product_grid_2.joiner` allows three characters. A model
                    # writing a sentence there invalidates the whole email,
                    # and a sentence cut to three characters is still closer
                    # to the design than no email at all.
                    value = value[:longest]
            if annotation is bool and isinstance(value, str):
                value = value.strip().lower() in ("true", "yes", "1")
            if isinstance(value, str) and real:
                nested = real[0]
                if isinstance(nested, type) and issubclass(nested, BaseModel):
                    labels = [f for f in nested.model_fields if f in ("label", "text", "heading")]
                    if labels:
                        # The string is the label; the model's other required
                        # fields get an empty one. `Button` needs a `url` too,
                        # and a button pointing nowhere is what a reference's
                        # button is — we do not keep other brands' links.
                        value = {
                            named_field: ""
                            for named_field, field_info in nested.model_fields.items()
                            if field_info.is_required()
                        } | {labels[0]: value}
            out[named] = _mend(value, info)
        mended.append(out)

    # An email longer than the spec allows is trimmed rather than refused. A
    # long sale email genuinely runs past twenty bands, and twenty of them
    # describe the design well enough to borrow from; nothing of it describes
    # the design at all.
    ceiling = _max_length(spec_module.EmailSpec.model_fields["sections"])
    if ceiling is not None and len(mended) > ceiling:
        log.info("library_derive.sections_trimmed", was=len(mended), now=ceiling)
        mended = mended[:ceiling]
    return {**spec, "sections": mended}


def neutral_kit() -> BrandKit:
    """A brand kit belonging to nobody.

    The derived spec is rendered to prove it compiles and to be compared with
    the original. Rendering it in the *source* brand's colours would be a
    better-looking comparison and a worse test: it would hide a spec that
    depends on a palette we do not have.
    """
    from sendox_api.design.kit import FooterLink

    # Stand-ins for what a real brand's footer is filled with from its site.
    # A reference whose footer had a menu and social links is described as
    # `full`, and with nothing to draw it would be compared as a footer that
    # lost them.
    return BrandKit(
        name="Reference",
        footer_nav=[FooterLink(label=f"Category {n}", url="#") for n in ("one", "two", "three")],
        socials=[FooterLink(label=name, url="#") for name in ("Instagram", "Facebook")],
        contact="contact details",
    )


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


# Narrower than this and it is a logo, an icon, a payment badge or a social
# glyph — never a photograph to build a band around.
SMALL_IMAGE = 300


async def derive(
    settings: Settings,
    session: Session,
    import_id: uuid.UUID,
    *,
    shot: bytes,
    image_urls: tuple[str, ...] = (),
    image_sizes: dict[str, tuple[int, int]] | None = None,
    note: str = "",
    picture_only: bool = False,
) -> Derived:
    """One model call: the email as a spec, with its tags."""
    if not claude.is_configured(settings):
        raise ValueError("no model is configured, so nothing can be derived")

    if image_urls:
        sizes = image_sizes or {}
        listed = []
        for index, url in enumerate(image_urls, start=1):
            size = sizes.get(url)
            if size is None:
                listed.append(f"{index}. {url}")
                continue
            width, height = size
            note_for = (
                " — small: a logo, icon or badge, never a hero" if width < SMALL_IMAGE else ""
            )
            listed.append(f"{index}. {url} ({width}x{height}){note_for}")
        images_block = "\n".join(
            [
                "# The images, in the order they appear",
                "",
                *listed,
                "",
                "Use these in `image_url` fields, exactly as written. Do not invent "
                "a URL and do not point at the brand's own CDN.",
                "",
                "**The first image in an email is almost always the logo.** Put it in "
                f"`logo_header` and nowhere else. Anything under {SMALL_IMAGE}px wide "
                "is a mark or a badge: a hero or a lifestyle band built around one "
                "renders as a single letter blown up to full width, which is what "
                "happened before this paragraph existed.",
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
        blocks=blocks_for_import(),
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
    spec: dict[str, Any] = (
        coerce_sections(flatten_sections(raw_spec)) if isinstance(raw_spec, dict) else {}
    )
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
    picture_only: bool = False,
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
            + (
                "\n\n**This one was imported as a picture, so there are no "
                "photographs to render at all.** Where a photograph belongs the "
                "render shows a grey box labelled with what goes there — `hero "
                "image`, `lifestyle image`, `product image` — and a grey box in "
                "the right place is the band being kept, not lost. None of that "
                "is a difference worth reporting: the first three comparisons "
                "reported it anyway and said `different` about descriptions that "
                "had kept the whole structure. Judge the order of the bands, what "
                "each band is for, and where the emphasis sits. Nothing else."
                if picture_only
                else ""
            )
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
    render_errors: list[str] | None = None,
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
        why = "; ".join(render_errors or [])[:300]
        found.append(
            {
                "code": "does_not_render",
                "detail": (
                    f"the specification is valid but did not compile: {why}"
                    if why
                    else "the specification is valid but did not compile"
                ),
            }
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
