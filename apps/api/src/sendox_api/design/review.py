"""Looking at the email before a person has to.

Everything upstream of this judges an email by what it is *made of* — the plan
cites two references, the claims trace to the catalogue, the MJML compiles,
the buttons do not wrap. None of it has ever looked at the thing. The first
real generation came out at 39 KB with no warnings and a 2:3 photograph
stretched across its hero, and nothing in the pipeline had an opinion about
that because nothing in the pipeline had seen it.

So: render it, photograph it at the two widths a reader meets it at, and
score it against one rubric. Where the complaint is mechanical — an empty
band, a hero nobody could read type on, a photograph cropped to a sliver —
repair it and go round again, at most three times.

**The browser measures, the model judges.** How tall the email is, whether
anything overflows sideways, where the large vertical gaps are, how far each
photograph is being stretched: a browser answers those exactly, and a critic
left to infer them from a picture invents them. The model is asked only what
a browser cannot answer — whether the thing reads, in order, as something a
brand would send.

**Three rounds, then stop.** Each round costs a model call and a browser. A
loop that keeps going until it is happy is a loop that spends a merchant's
money arguing with itself, and the evidence from the rounds is more useful to
a person than a fourth attempt.
"""

from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass, field
from typing import Any

import structlog

from sendox_api.clients import claude
from sendox_api.config import Settings

log = structlog.get_logger(__name__)

AGENT = "design-critic"

# One rubric. Each criterion is scored 0, 1 or 2, and what each score means is
# stated so that two runs of the same email land in the same place.
RUBRIC: dict[str, str] = {
    "hierarchy": (
        "Does the eye land in the right order — one clear first thing, then the offer, "
        "then the products? 0: nothing leads, or three things compete. 2: unmistakable."
    ),
    "spacing": (
        "Is the vertical rhythm even, with no band that reads as a mistake? 0: a gap that "
        "looks like something failed to load, or sections jammed together. 2: even."
    ),
    "hero": (
        "If type is set over a photograph, is it readable, and is the photograph the right "
        "shape for a hero? 0: unreadable, or a portrait shot stretched into a band. 2: clean."
    ),
    "images": (
        "Are the photographs sharp, sensibly cropped, and of what the email is about? "
        "0: stretched, pixelated, or a picture of something else. 2: right."
    ),
    "price": (
        "Where a price appears, is it legible and unambiguous — and where something is "
        "reduced, is the old price shown as such? 0: confusing or missing. 2: clear."
    ),
    "brand": (
        "Does it look like this brand: its colours, its typeface, its register? "
        "0: generic, or colours that are not theirs. 2: theirs."
    ),
    "cta": (
        "Is it obvious what to do and where it goes? 0: no clear action, or several "
        "competing. 2: one obvious action."
    ),
    "mobile": (
        "At 375px, does it still work — nothing cut off, nothing shrunk to unreadable, "
        "the order still sensible? 0: broken. 2: as good as the wide one."
    ),
}

# What a round has to reach to stop. Eight criteria, so sixteen is perfect;
# fourteen with nothing scoring zero is "a person would send this".
PASS_TOTAL = 14
MAX_ROUNDS = 3

# Repairs this code can make without asking a model. Anything else is a note
# for the next composition round.
MECHANICAL = ("drop_section", "darken_hero", "swap_image")


@dataclass(frozen=True)
class Shot:
    """One photograph of the email, and what the browser measured in it."""

    width: int
    path: str
    height: int
    overflow: int
    wrapped_buttons: tuple[str, ...]
    gaps: tuple[tuple[int, int], ...]
    stretched: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "width": self.width,
            "path": self.path,
            "height": self.height,
            "overflow": self.overflow,
            "wrapped_buttons": list(self.wrapped_buttons),
            "gaps": [{"after": after, "pixels": pixels} for after, pixels in self.gaps],
            "stretched": list(self.stretched),
        }


@dataclass(frozen=True)
class Finding:
    """One thing wrong, and what to do about it."""

    criterion: str
    score: int
    note: str
    # A mechanical repair, where there is one: `drop_section:4`,
    # `darken_hero:2`, `swap_image:2`.
    repair: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "criterion": self.criterion,
            "score": self.score,
            "note": self.note,
            "repair": self.repair,
        }


@dataclass
class Round:
    """What one look at the email found."""

    number: int
    scores: dict[str, int] = field(default_factory=dict)
    findings: list[Finding] = field(default_factory=list)
    shots: list[Shot] = field(default_factory=list)
    # What was done about it before the next round, in words.
    repairs: list[str] = field(default_factory=list)
    note: str = ""
    # The generation row for this round's critique, so the prompt is readable
    # afterwards like every other model call in the system.
    prompt_log_id: uuid.UUID | None = None

    @property
    def total(self) -> int:
        return sum(self.scores.values())

    @property
    def zeros(self) -> list[str]:
        return [name for name, score in self.scores.items() if score == 0]

    @property
    def passed(self) -> bool:
        """Good enough to stop. A zero anywhere is never good enough."""
        return bool(self.scores) and self.total >= PASS_TOTAL and not self.zeros

    def as_dict(self) -> dict[str, Any]:
        return {
            "round": self.number,
            "total": self.total,
            "passed": self.passed,
            "scores": self.scores,
            "findings": [finding.as_dict() for finding in self.findings],
            "shots": [shot.as_dict() for shot in self.shots],
            "repairs": self.repairs,
            "note": self.note,
        }


def bands_block(spec: Any) -> str:
    """The email's bands, numbered as the critic must refer to them.

    Without this the critic counted what it could see — an announcement bar,
    a photograph, a row of cards — and its "band 12" was band 9 of ten. Every
    mechanical repair it asked for was discarded as out of range, so three
    rounds of critique produced no repairs at all while reporting that it had
    asked for them.
    """
    lines = ["# The bands, numbered", ""]
    for index, section in enumerate(getattr(spec, "sections", []), start=1):
        lines.append(f"{index}. {section.block}")
    lines += [
        "",
        "These numbers are the only ones that mean anything in a `repair`. Count",
        "bands from this list, not from what you can see: a band may render as "
        "several stripes, and two bands may look like one.",
    ]
    return "\n".join(lines)


def measured_block(shots: list[Shot]) -> str:
    """What the browser found, for the critic to judge rather than guess at."""
    lines = ["# What the browser measured", ""]
    for shot in shots:
        lines.append(f"At {shot.width}px: {shot.height}px tall.")
        if shot.overflow:
            lines.append(f"- **{shot.overflow}px of horizontal overflow** — something is cut off.")
        for name in shot.wrapped_buttons:
            lines.append(f'- the button "{name}" wraps onto more than one line')
        for after, pixels in shot.gaps:
            lines.append(f"- a {pixels}px vertical gap after band {after}")
        for note in shot.stretched:
            lines.append(f"- {note}")
        lines.append("")
    return "\n".join(lines)


def rubric_block() -> str:
    lines = [
        "# The rubric",
        "",
        "Score each criterion 0, 1 or 2. Be hard: 2 means a designer would ship it.",
        "",
    ]
    for name, meaning in RUBRIC.items():
        lines.append(f"- **{name}** — {meaning}")
    lines += [
        "",
        "# How to answer",
        "",
        "One JSON object, no prose around it:",
        "",
        "```json",
        json.dumps(
            {
                "scores": dict.fromkeys(RUBRIC, 2),
                "findings": [
                    {
                        "criterion": "hero",
                        "note": "what is wrong, in one sentence, naming the band",
                        "repair": "darken_hero:3",
                    }
                ],
            },
            indent=2,
        ),
        "```",
        "",
        "`findings` is only for criteria you scored 0 or 1.",
        "",
        "**If a finding is one of the three things below, you must set `repair`.** A",
        "note without a repair is read by a person later; a repair is made now, so",
        "leaving it off where one applies is the difference between the email being",
        "fixed and the email being commented on:",
        "",
        "- `drop_section:<n>` — band n is empty, redundant, or reads as a mistake",
        "- `darken_hero:<n>` — type over the photograph in band n cannot be read",
        "- `swap_image:<n>` — the photograph in band n is the wrong shape or subject",
        "",
        "Anything else you would change, say in `note` and leave `repair` empty. The",
        "next round is written from your notes.",
    ]
    return "\n".join(lines)


# What a picture is, from its first bytes. The screenshotter writes PNG, and
# assuming that was fine until the first picture came from somewhere else: the
# reference library stores WebP, and the API rejected the call outright —
# "specified image/png, appears to be image/webp". A critic that can only read
# its own screenshots cannot be shown anything to compare them against.
_MAGIC = (
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"GIF8", "image/gif"),
)


def media_type(data: bytes) -> str:
    """The media type of this picture, read rather than assumed."""
    for magic, kind in _MAGIC:
        if data.startswith(magic):
            return kind
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    # Unknown: PNG is what everything in this pipeline produces, and a wrong
    # guess fails loudly at the API rather than quietly here.
    return "image/png"


def parse(text: str) -> tuple[dict[str, int], list[Finding]]:
    """The critic's reply, as scores and findings. Raises on nonsense.

    A reply this cannot read is a failed review, not a clean one: scoring an
    unreadable answer as full marks is the one mistake that would make this
    whole step a rubber stamp.
    """
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if not match:
        raise ValueError("the critic did not answer with JSON")
    try:
        parsed = json.loads(match.group(0))
    except json.JSONDecodeError as exc:
        raise ValueError(f"the critic's JSON could not be read: {exc}") from exc

    raw_scores = parsed.get("scores")
    if not isinstance(raw_scores, dict):
        raise ValueError("the critic's answer has no scores")

    scores: dict[str, int] = {}
    for name in RUBRIC:
        value = raw_scores.get(name)
        if not isinstance(value, int | float) or not 0 <= int(value) <= 2:
            raise ValueError(f"{name} was not scored 0, 1 or 2")
        scores[name] = int(value)

    findings: list[Finding] = []
    for item in parsed.get("findings") or []:
        if not isinstance(item, dict):
            continue
        criterion = str(item.get("criterion") or "").strip()
        repair = str(item.get("repair") or "").strip()
        if repair and repair.split(":")[0] not in MECHANICAL:
            # A repair this cannot perform is a note, not a repair. Keeping it
            # as one would mean reporting a fix that never happened.
            repair = ""
        findings.append(
            Finding(
                criterion=criterion,
                score=scores.get(criterion, 0),
                note=str(item.get("note") or "").strip()[:400],
                repair=repair,
            )
        )
    return scores, findings


async def critique(
    settings: Settings,
    session: Any,
    tenant_id: uuid.UUID,
    *,
    shots: list[Shot],
    images: list[bytes],
    spec: Any = None,
    brand: str = "",
    brief: str = "",
    requested_by: uuid.UUID | None = None,
) -> tuple[dict[str, int], list[Finding], Any]:
    """Score one email against the rubric. Raises if no model is available.

    Raising rather than passing is deliberate, for the same reason an
    unreadable reply raises: a review that could not run must not look like a
    review that found nothing.
    """
    from sendox_api.services import generation, prompt_assembly, prompts, retrieval

    if not claude.is_configured(settings):
        raise ValueError("no model is configured, so the design cannot be looked at")

    assembled = prompt_assembly.assemble(
        prompts.get("email.review"),
        brand_context=brand,
        retrieved=retrieval.RetrievalResult(query=""),
        brief=(f"# What the email is for\n\n{brief}" if brief else ""),
        measured=(
            bands_block(spec) + "\n\n" + measured_block(shots)
            if spec is not None
            else measured_block(shots)
        ),
        schema=rubric_block(),
    )

    row, text = await generation.run(
        settings,
        session,
        tenant_id,
        agent=AGENT,
        assembled=assembled,
        requested_by=requested_by,
        images=[claude.Image(data=data, media_type=media_type(data)) for data in images],
    )
    scores, findings = parse(text)
    return scores, findings, row


# ------------------------------------------------------------- the repairs


def repair(spec: Any, findings: list[Finding], pool: list[Any]) -> tuple[list[str], list[int]]:
    """Make the mechanical repairs the critic asked for, in place.

    Returns what was done in words, and the sections that need a darkened
    photograph — which the caller performs, because darkening fetches the
    image, shades it and stores the copy, and none of that belongs in a
    function that edits a spec.

    Three things can be fixed without asking anybody:

    - a band that reads as a mistake is removed;
    - a hero nobody could read type on is darkened, which the renderer can
      already do and now gets told to;
    - a photograph of the wrong shape is swapped for the best-ranked one in
      the pool that *is* a hero shape.

    Anything else the critic said goes to the next composition as a note. The
    split is deliberate: a repair this performs is one whose outcome is
    certain, and everything uncertain belongs to the agent that can reason
    about it.
    """
    from sendox_api.services import assets

    done: list[str] = []
    drop: set[int] = set()
    darken: list[int] = []

    for finding in findings:
        if not finding.repair:
            continue
        kind, _, raw = finding.repair.partition(":")
        try:
            index = int(raw) - 1
        except ValueError:
            continue
        if not 0 <= index < len(spec.sections):
            continue
        section = spec.sections[index]

        if kind == "drop_section":
            drop.add(index)
            done.append(f"removed the {section.block} band: {finding.note}")
        elif kind == "darken_hero" and hasattr(section, "image_url"):
            # The renderer can already darken a hero whose photograph is too
            # bright for white type. It decides from the measurement; this is
            # the critic overruling it, having actually looked.
            darken.append(index)
        elif kind == "swap_image":
            better = next(
                (
                    row
                    for row in pool
                    if getattr(row, "orientation", "") in ("landscape", "square")
                    and int(getattr(row, "width", 0) or 0) >= 900
                    and getattr(row, "url", "") != getattr(section, "image_url", "")
                    and assets.shot_of(row) != "graphic"
                ),
                None,
            )
            if better is not None and hasattr(section, "image_url"):
                section.image_url = better.url
                done.append(
                    f"swapped the {section.block} photograph for {better.name or better.url}"
                )

    if drop:
        # A design is not allowed to become nothing. Dropping every band the
        # critic disliked could empty the email, and an empty email is a
        # worse outcome than an ugly one.
        kept = [row for index, row in enumerate(spec.sections) if index not in drop]
        if len(kept) >= 3:
            spec.sections = kept
        else:
            done = [note for note in done if not note.startswith("removed the")]
            done.append("left the bands alone: removing them would have emptied the email")

    return done, darken


def notes_for_next_round(findings: list[Finding]) -> str:
    """The critic's unfixable complaints, as an instruction to the designer."""
    said = [f"- {finding.criterion}: {finding.note}" for finding in findings if finding.note]
    if not said:
        return ""
    return (
        "# A critic looked at your last design and found this\n\n"
        + "\n".join(said)
        + "\n\nDesign it again, addressing these. Keep what was working."
    )
