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

# A band that reads as a mistake, in pixels of measured gap. The browser
# reports every gap, so spacing is read off the measurements rather than
# guessed at from the picture: 448px under a logo is a hole, 66px is rhythm.
GAP_BROKEN = 250
GAP_ODD = 120

# What the hero's contrast has to clear. It is computed before anyone is asked
# for an opinion (`design/legibility.py`, MIN_CONTRAST = 4.5) and handed to the
# critic, because "hero" is where a pale wall under white type scored a 1.
HERO_FAIL = 3.0
HERO_PASS = 4.5

# One rubric. Each criterion is scored 0, 1 or 2.
#
# **Every band is defined, including 1.** The first version of this defined 0
# and 2 and left the middle to the model, and the consequence was measurable:
# scored three times, one golden email came back 12, 10 and 11 of 14 while the
# known-bad render came back 6, 8 and 9 — a spread the size of the gap the
# calibration exists to detect. An undefined middle is not a scale, it is a
# coin weighted by whatever the sampler does that second. Where a thing is
# measured — gaps, overflow, stretch, hero contrast — the band is written in
# terms of the measurement, so the same email scores the same twice.
RUBRIC: dict[str, str] = {
    "hierarchy": (
        "Does the eye land in the right order — one clear first thing, then the offer, "
        "then the products? "
        "0: a reader skimming it cannot tell what the email is about, or three things "
        "compete to be first. "
        "1: the subject is clear, but the offer or the single most important fact has to "
        "be hunted for. "
        "1 also where the email says one thing twice: a later band whose headline is the "
        "hero's headline or its offer again, reworded or not. That band costs the reader a "
        "screen and tells them nothing; a mention of the offer in a body line or on a button "
        "is not this. "
        "2: the first thing is unmistakable, the order after it holds, and every band says "
        "something the reader has not been told."
    ),
    "spacing": (
        "Is the vertical rhythm even, with no band that reads as a mistake? Read this off "
        "the measured gaps, which you are given; do not estimate them. "
        f"0: a measured gap of {GAP_BROKEN}px or more, which reads as something that "
        "failed to load, or bands with no separation at all. "
        f"1: a measured gap between {GAP_ODD}px and {GAP_BROKEN}px, or one band whose "
        "rhythm plainly differs from the rest, or one band aligned differently from the "
        "email around it — a left-aligned list under a centred headline, a badge or a mark "
        "floating apart from the thing it belongs to. "
        f"2: no measured gap over {GAP_ODD}px and an even rhythm."
    ),
    "hero": (
        "If type is set over a photograph, can it be read, and is the photograph the right "
        "shape for a hero? The contrast ratio is computed and given to you where a hero "
        "carries type — use that number, do not judge brightness by eye. "
        f"0: a contrast below {HERO_FAIL}:1, or a portrait shot stretched into a band. "
        f"1: a contrast between {HERO_FAIL}:1 and {HERO_PASS}:1, or a crop that cuts the "
        "subject awkwardly, or words set over a part of the photograph that has a pattern "
        "or detail of its own — stripes, folds, foliage, a face — so the lines of type "
        "compete with what is behind them. That is a 1 whatever the contrast number says: "
        "the number is about brightness, and this is about two patterns in one place. "
        f"2: {HERO_PASS}:1 or better — or no type over a photograph — and a shape that "
        "suits a hero."
    ),
    "images": (
        "Are the photographs sharp, sensibly cropped, and of what the email is about? "
        "0: measured as stretched, or pixelated, or a picture of something else, or the "
        "same photograph shown more than once, or a picture shown on its own of which a "
        "half or more is one flat empty colour — a website banner with its space for a "
        "headline left blank. "
        "1: sharp and relevant, but two photographs are near-twins of each other or a crop "
        "loses its subject. "
        "2: sharp, distinct from each other, sensibly cropped."
    ),
    "price": (
        "Where a price appears, is it legible and unambiguous — and where something is "
        "reduced, is the old price shown as such? "
        "0: a price that misleads, or a reduction with no former price shown. "
        "1: prices legible, but a reduction is carried by wording rather than by a former "
        "price beside it. "
        "Also a 1: sale badges, struck-through prices or sale wording in an email whose "
        "brief is not about an offer — a calm newsletter dressed as a sale. "
        "2: every price legible and every reduction shows what it was. "
        "An email with no prices in it is a 2 here, not a 1."
    ),
    "brand": (
        "Does it look like this brand: its colours, its typeface, its register? "
        "0: generic — it could be any shop — or colours that are not theirs. "
        "1: recognisably theirs, but one element (a typeface, a button shape, the register "
        "of the writing) belongs to somebody else's email. Also a 1: a line in quotation "
        "marks in a customer's voice with nobody named as having said it — a brand does not "
        "invent its own testimonials. "
        "2: theirs."
    ),
    "cta": (
        "Is it obvious what to do and where it goes? "
        "0: no clear action at all, or two actions of equal weight pulling at the same "
        "decision so a reader cannot tell which one is the point. "
        "1: the action is clear but its wording or destination is vague, or the same "
        "destination is offered twice in one band. "
        "2: a reader always knows what the next click is. "
        "One button per product section, each going to its own product, is the normal "
        "shape of a shop's email and is a 2: repetition is only a fault when the buttons "
        "compete for one decision. Two buttons styled differently are not a fault if what "
        "each does is clear."
    ),
    "mobile": (
        "At 375px, does it still work — nothing cut off, nothing shrunk to unreadable, the "
        "order still sensible? Read this off the measurements at 375px. "
        "0: measured horizontal overflow, or type that has shrunk below legibility. "
        "1: no overflow, but a button wraps to two lines, or a band stacks into an awkward "
        "order, or four or more products each take the full width of the phone, so the "
        "products alone are several screens of scrolling where a grid would be one or two. "
        "2: no overflow, no wrapped button, the order holds, and the products can be taken "
        "in without a long scroll. "
        "If no 375px photograph was supplied, score 1 and say so: an unseen phone is not a "
        "working one, and it is not a broken one either."
    ),
}

# What a round has to reach to stop. Eight criteria, so sixteen is perfect;
# fourteen with nothing scoring zero is "a person would send this".
PASS_TOTAL = 14
# Two looks, so one redesign. Three was the first number and the evaluation
# did not bear it out: a third round cost a further minute and a half of
# design time and was the round kept in a small minority of emails, while
# the merchant's draft changed under them twice.
MAX_ROUNDS = 2

# Repairs this code can make without asking a model. Anything else is a note
# for the next composition round.
MECHANICAL = ("drop_section", "darken_hero", "swap_image")

# Everything the one look may ask for. Each is a change to the design that
# code makes, so a fix list is acted on without a second creative pass.
FIXES = (
    "drop_section",
    "swap_image",
    "darken_hero",
    "set_surface",
    "set_composition",
    "set_mobile_order",
    "set_density",
    "set_type_scale",
    "set_tile_ratio",
    "rewrite",
)
# Bands a fix may not remove: without them it is not this email.
NEVER_DROPPED = ("logo_header", "footer", "hero_overlay", "hero_text")

# The ones that cannot make an email worse, and so are made even on a round
# that passed. An email that scores fourteen with a hero nobody can quite
# read used to keep the hero: the round passed, so nothing was repaired, and
# the finding sat beside the draft as a comment. Removing a band is not one
# of these — on an email that passed, that is a redesign nobody looked at.
SAFE = ("darken_hero", "swap_image")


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
    # What the deterministic checks read. Each names the band it is about,
    # by the position the renderer wrote into the markup.
    #   sections        (band, top, height)
    #   pictures        one dict per <img>: band, box, natural, shown, loaded, product
    #   wrapped         (band, label) for every button on more than one line
    #   faint           type whose contrast with the colour behind it is low
    #   first_product   how far down the first product photograph starts
    sections: tuple[tuple[int, int, int], ...] = ()
    pictures: tuple[dict[str, Any], ...] = ()
    wrapped: tuple[tuple[int, str], ...] = ()
    faint: tuple[dict[str, Any], ...] = ()
    first_product: int | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "width": self.width,
            "path": self.path,
            "height": self.height,
            "overflow": self.overflow,
            "wrapped_buttons": list(self.wrapped_buttons),
            "gaps": [{"after": after, "pixels": pixels} for after, pixels in self.gaps],
            "stretched": list(self.stretched),
            "first_product": self.first_product,
        }


@dataclass
class Finding:
    """One thing wrong, and what to do about it."""

    criterion: str
    score: int
    note: str
    # The fix, as `kind:band` — `drop_section:4`, `swap_image:2` — kept in
    # this form because every stored review has it.
    repair: str = ""
    # What the fix sets, where it sets something: a surface, a step, or the
    # new words of a `rewrite`; and for a rewrite, which field.
    value: str = ""
    field: str = ""
    # fixed, explained or open. See `design/checks.py`: the same three
    # states, and the email is not passed while any finding is open.
    status: str = "open"
    why: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "criterion": self.criterion,
            "score": self.score,
            "note": self.note + (f" — {self.why}" if self.why else ""),
            "repair": self.repair,
            "status": self.status,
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
    # What the browser measured to be wrong, and what became of each
    # (`checks.Issue`). The first layer; `findings` are the second.
    issues: list[Any] = field(default_factory=list)

    @property
    def open(self) -> list[str]:
        """Everything flagged that is neither fixed nor explained."""
        return [issue.key for issue in self.issues if issue.status == "open"] + [
            f"{finding.criterion}: {finding.note[:60]}"
            for finding in self.findings
            if finding.status == "open"
        ]

    @property
    def total(self) -> int:
        return sum(self.scores.values())

    @property
    def zeros(self) -> list[str]:
        return [name for name, score in self.scores.items() if score == 0]

    @property
    def passed(self) -> bool:
        """Good enough to stop. A zero anywhere is never good enough, and
        neither is anything flagged that was neither fixed nor explained."""
        return bool(self.scores) and self.total >= PASS_TOTAL and not self.zeros and not self.open

    def stored_findings(self) -> list[dict[str, Any]]:
        """Both layers, measured first, in the one shape a review stores."""
        return [issue.as_dict() for issue in self.issues] + [
            finding.as_dict() for finding in self.findings
        ]

    def as_dict(self) -> dict[str, Any]:
        return {
            "round": self.number,
            "total": self.total,
            "passed": self.passed,
            "scores": self.scores,
            "findings": self.stored_findings(),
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


def hero_block(readings: list[tuple[str, float]]) -> str:
    """The contrast behind each hero's type, as a number.

    The critic used to be asked whether type on a photograph could be read,
    which is arithmetic dressed up as taste — and it was lenient about it: a
    white headline on a pale cream wall cost one mark out of sixteen. The
    ratio is computed before the email is rendered (`design/legibility.py`),
    so the critic is told it rather than asked for it, and the rubric's hero
    bands are written in terms of this number.
    """
    lines = ["# The contrast behind the type, computed", ""]
    for block, ratio in readings:
        lines.append(f"- {block}: {ratio:.1f}:1 where the words sit")
    lines += [
        "",
        f"{HERO_PASS}:1 is the WCAG bar for ordinary type. These are measured from the "
        "photograph that was rendered, after any move or darkening. Score `hero` against "
        "these numbers, not against how bright the picture looks to you.",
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
        "Score each criterion 0, 1 or 2 against the bands below.",
        "",
        "Look before you score. `seen` comes first in your answer and is filled in from "
        "the pictures, not from the list of bands: every headline in the order a reader "
        "meets it; what is behind the hero's words; how many phone screens the products "
        "take at 375px; any two photographs that are the same or nearly so; any picture "
        "with an empty half; any line in quotation marks and who it is said to be by; and "
        "anything set apart from what it belongs to. The scores have to agree with what you "
        "wrote there — if two headlines in `seen` say the same thing, `hierarchy` is not a "
        "2, and an email with anything in `seen` that a band below calls a defect does not "
        "total sixteen.",
        "",
        "A score under 2 has to name the band of the email it is about, the defect in "
        "it, and what the defect costs the reader — a misread, a missed offer, a click "
        "they cannot find, a screen of scrolling that tells them nothing. A defect the "
        "bands below describe is a defect: score it as the band says, even where the "
        "email is otherwise well made.",
        "",
        "You are judging emails against emails that real brands send, which have "
        "conventions a critic could argue with: a button under each product section, a "
        "second typeface for display. Those are not faults. Sixteen of sixteen is an "
        "email you would change nothing in, and most emails are not that: if you have "
        "scored sixteen, look at each picture once more before you answer.",
        "",
        "1 is one defect a reader would notice and act anyway. 0 is a defect that stops "
        "the email working — it misleads, cannot be read, or looks broken.",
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
                "seen": {
                    "headlines_in_order": ["each band's headline, as written"],
                    "behind_the_hero_words": "flat colour, or what in the photograph",
                    "product_screens_on_a_phone": 1.5,
                    "photographs_alike": "none, or which bands",
                    "pictures_with_an_empty_half": "none, or which bands",
                    "quotations": "none, or the line and who it names",
                    "out_of_line": "none, or what floats or is aligned differently",
                },
                "scores": dict.fromkeys(RUBRIC, 2),
            },
            indent=2,
        ),
        "```",
        "",
        "`findings` is only for criteria you scored 0 or 1, and every finding carries a",
        "`fix`: you are the last person to look at this email before the merchant does,",
        "and a finding without a fix is a comment nobody acts on. The fixes that can be",
        "made, exactly as written here:",
        "",
        "- `drop_section` — band `band` is empty, redundant, or says what another band said",
        "- `swap_image` — the photograph in band `band` is the wrong shape or subject",
        "- `set_surface` — put band `band` on `value`: page, soft or dark",
        "- `set_composition` — draw the hero in band `band` as `value`: overlay, split or framed",
        "- `set_mobile_order` — band `band` puts a picture beside words; on a phone show",
        "  `value` first: image or text",
        "- `set_density` — the whole email, `value`: compact, regular or airy",
        "- `set_type_scale` — the whole email's headings, `value`: small, regular or large",
        "- `set_tile_ratio` — every product photograph, `value`: square, portrait or landscape",
        "- `rewrite` — replace the text of `field` in band `band` with `value`. Only to",
        "  shorten a line that does not fit, or to stop one band repeating another. The",
        "  new words must say nothing the old ones did not: no new fact, figure or offer.",
        "- `none` — nothing here can fix it. Say in `why` what would. This leaves the",
        "  email failed, so use it only for a defect a reader would act on.",
        "",
        "```json",
        json.dumps(
            {
                "findings": [
                    {
                        "criterion": "hierarchy",
                        "band": 5,
                        "note": "what is wrong, in one sentence, naming the band",
                        "fix": "rewrite",
                        "field": "heading",
                        "value": "the replacement line",
                    }
                ],
                "explained": [
                    {"issue": "image_upscaled:4", "why": "why the email is right as it is"}
                ],
            },
            indent=2,
        ),
        "```",
        "",
        "`explained` is only for measured defects marked `open` that you judge acceptable.",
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
        kind = str(item.get("fix") or "").strip()
        band = item.get("band")
        legacy = str(item.get("repair") or "").strip()
        if not kind and legacy:
            kind, _, raw = legacy.partition(":")
            band = band or raw
        if kind not in FIXES:
            # A fix this cannot perform is a note, not a fix. Keeping it as
            # one would mean reporting a repair that never happened.
            kind = "none"
        try:
            where = int(band or 0)
        except (TypeError, ValueError):
            where = 0
        findings.append(
            Finding(
                criterion=criterion,
                score=scores.get(criterion, 0),
                note=str(item.get("note") or "").strip()[:400],
                repair=f"{kind}:{where}" if kind != "none" else "",
                value=str(item.get("value") or "").strip()[:400],
                field=str(item.get("field") or "").strip()[:40],
                why=str(item.get("why") or "").strip()[:300],
            )
        )
    return scores, findings


def explanations(text: str) -> dict[str, str]:
    """The measured defects the critic judged acceptable, and why."""
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if not match:
        return {}
    try:
        parsed = json.loads(match.group(0))
    except json.JSONDecodeError:
        return {}
    out: dict[str, str] = {}
    for item in parsed.get("explained") or []:
        if isinstance(item, dict) and str(item.get("why") or "").strip():
            out[str(item.get("issue") or "").strip()] = str(item["why"]).strip()[:300]
    return out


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
    hero: list[tuple[str, float]] | None = None,
    measured: str = "",
    reference: Any = None,
    reference_name: str = "",
    requested_by: uuid.UUID | None = None,
) -> tuple[dict[str, int], list[Finding], Any]:
    """Score one email against the rubric. Raises if no model is available.

    `measured` is what the first layer found and did (`checks.as_block`).
    `reference` is the picture of the nearest approved design, shown last,
    so taste is judged against something rather than in the abstract.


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
        measured="\n\n".join(
            part
            for part in (
                bands_block(spec) if spec is not None else "",
                measured_block(shots),
                hero_block(hero) if hero else "",
                measured,
                (
                    f"# The last picture\n\n`{reference_name}`: an approved design from the "
                    "reference library, the closest in structure to this email. It is another "
                    "brand's, selling something else, possibly in another language — none of "
                    "which is a mark against ours. Use it as the bar for finish: spacing, "
                    "hierarchy, how hard the photographs work."
                    if reference is not None
                    else ""
                ),
            )
            if part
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
        images=[
            *[claude.Image(data=data, media_type=media_type(data)) for data in images],
            *([reference] if reference is not None else []),
        ],
        readable=parse,
    )
    scores, findings = parse(text)
    return scores, findings, _WithExplanations(row, explanations(text))


class _WithExplanations:
    """The generation row, with what the critic explained riding along."""

    def __init__(self, row: Any, explained: dict[str, str]) -> None:
        self.row = row
        self.explained = explained

    @property
    def id(self) -> Any:
        return getattr(self.row, "id", None)


VERDICTS = ("better", "equal", "worse")

COMPARE_AGENT = "design-comparer"


async def compare(
    settings: Settings,
    session: Any,
    tenant_id: uuid.UUID,
    *,
    ours: bytes,
    golden: claude.Image,
    golden_name: str,
    brand: str = "",
    requested_by: uuid.UUID | None = None,
) -> tuple[str, str, Any]:
    """Better, equal or worse than the brand email it most resembles — and why.

    The rubric scores an email against a description of what good is. This
    asks a different question, and a harder one to flatter: put it beside an
    email a real brand paid someone to design and say which one you would
    rather have sent.

    It exists because calibration showed the rubric's total cannot tell a
    sent email from a broken render — the measured criteria can, but four of
    the eight are taste, and on taste a professionally designed email loses
    marks for conventions a critic can argue with. A comparison has no
    absolute scale to drift on: the reference is in the picture.

    The reference is chosen by structure, not by brand or by theme, because
    the claim being tested is about design rather than about subject matter —
    and the prompt is explicit that a different brand, language or product is
    not a mark against us.
    """
    from sendox_api.services import generation, prompt_assembly, prompts, retrieval

    if not claude.is_configured(settings):
        raise ValueError("no model is configured, so the two cannot be compared")

    assembled = prompt_assembly.assemble(
        prompts.get("email.compare"),
        brand_context=brand,
        retrieved=retrieval.RetrievalResult(query=""),
        # No brief: the question is which of two emails is the better piece of
        # design, and handing over the brief would invite marking ours down
        # for not matching a brief the reference was never written against.
        brief="",
        against=(
            f"# The second photograph\n\n`{golden_name}`, from the reference "
            "library: an email this brand designed and sent."
        ),
    )
    row, text = await generation.run(
        settings,
        session,
        tenant_id,
        agent=COMPARE_AGENT,
        assembled=assembled,
        requested_by=requested_by,
        images=[claude.Image(data=ours, media_type=media_type(ours)), golden],
    )

    verdict, why = "", ""
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if match:
        try:
            answer = json.loads(match.group(0))
            verdict = str(answer.get("verdict", "")).strip().lower()
            why = str(answer.get("why", "")).strip()
        except (json.JSONDecodeError, AttributeError, TypeError):
            pass

    if verdict not in VERDICTS:
        # The answer was there and the JSON was not quite: a literal newline
        # inside the `why` string is enough for `json.loads` to refuse an
        # otherwise perfect reply, and two of eleven comparisons were thrown
        # away for it. The verdict is still only accepted as one of the three
        # words — an unreadable comparison must not become "equal" — but it is
        # read out of the text rather than out of a parsed object.
        spotted = re.search(r'"verdict"\s*:\s*"(better|equal|worse)"', text, re.IGNORECASE)
        if spotted:
            verdict = spotted.group(1).lower()
            reason = re.search(r'"why"\s*:\s*"(.+?)"\s*[,}]', text, re.DOTALL)
            why = reason.group(1).replace("\n", " ").strip() if reason else ""
    if verdict not in VERDICTS:
        # Unreadable is not "equal". A comparison that could not be read must
        # not average into the result as a tie.
        raise ValueError(f"the comparison could not be read: {text[:160]}")
    return verdict, why, row


# ------------------------------------------------------------- the repairs


def repair(
    spec: Any,
    findings: list[Finding],
    pool: list[Any],
    only: tuple[str, ...] = MECHANICAL,
) -> tuple[list[str], list[int]]:
    """Make the mechanical repairs the critic asked for, in place.

    `only` narrows which kinds are made — see `SAFE`.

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
        if kind not in only:
            continue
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


def _product_refs(section: Any) -> list[Any]:
    from sendox_api.design import renderer

    return list(renderer.refs(section))


def apply(
    spec: Any,
    findings: list[Finding],
    pool: list[Any],
    *,
    unsourced: Any = None,
) -> list[str]:
    """Make the fixes the one look asked for, in the design. Returns what was done.

    Each finding is marked `fixed` when its change was made and left `open`
    when it could not be — an unknown band, a value that is not a step, a
    rewrite that names a field the block does not have or says something
    with a figure nobody can source. Nothing here asks a model anything.

    `unsourced` is the figure guard's test, a function from text to the
    figures in it that have no source. A rewrite exists to shorten a line or
    stop a repeat, and one that arrives carrying a new number is refused.
    """
    from pydantic import ValidationError

    from sendox_api.design.spec import Look
    from sendox_api.services import assets

    done: list[str] = []
    drop: set[int] = set()

    def step(name: str, value: str) -> bool:
        try:
            Look.model_validate({name: value})
        except ValidationError:
            return False
        if getattr(spec.look, name) == value:
            return False
        setattr(spec.look, name, value)
        return True

    for finding in findings:
        kind, _, raw = finding.repair.partition(":")
        if not kind:
            continue
        try:
            index = int(raw or 0) - 1
        except ValueError:
            index = -1
        section = spec.sections[index] if 0 <= index < len(spec.sections) else None
        block = getattr(section, "block", "")
        value = finding.value.strip().lower()

        if kind in ("set_density", "set_type_scale", "set_tile_ratio"):
            name = kind.removeprefix("set_")
            if step(name, value):
                finding.status = "fixed"
                done.append(f"set the email's {name.replace('_', ' ')} to {value}")
            continue

        if section is None:
            continue

        if kind == "drop_section":
            if block not in NEVER_DROPPED:
                drop.add(index)
                finding.status = "fixed"
                done.append(f"removed the {block} band: {finding.note}")
        elif kind == "set_surface":
            if "surface" in type(section).model_fields and value in ("page", "soft", "dark"):
                section.surface = value
                finding.status = "fixed"
                done.append(f"put the {block} band on the {value} surface")
        elif kind == "set_mobile_order":
            if (
                "mobile_order" in type(section).model_fields
                and value in ("image", "text")
                and section.mobile_order != value
            ):
                section.mobile_order = value
                finding.status = "fixed"
                done.append(f"on a phone the {block} band now shows its {value} first")
        elif kind == "set_composition":
            if block == "hero_overlay" and value in ("overlay", "split", "framed"):
                section.composition = value
                section.art = None
                finding.status = "fixed"
                done.append(f"recomposed the hero as {value}")
        elif kind == "darken_hero":
            if block == "hero_overlay":
                # A drawn hero is shaded until its words read; asked for by
                # eye, the words come off the photograph altogether.
                section.composition = "split"
                section.art = None
                finding.status = "fixed"
                done.append("moved the hero's words off the photograph, onto the brand's colour")
        elif kind == "swap_image" and _product_refs(section):
            # A band of products: another photograph of one of them, if the
            # brand has one. Two products photographed the same way are
            # different pictures to a hash and twins to a reader, so this is
            # the look's call, and this is what it gets. The last card is
            # tried first: it is the one that repeats what is above it.
            for ref in reversed(_product_refs(section)):
                theirs = [
                    row.url
                    for row in pool
                    if str(getattr(row, "product_id", "") or "") == str(ref.product_id)
                    and bool(getattr(row, "url", ""))
                ]
                # The first is the catalogue's own, which is what is showing.
                other = next((url for url in theirs[1:] if url != ref.photo), None)
                if other is not None:
                    ref.photo, ref.image_url, ref.badged = other, "", False
                    finding.status = "fixed"
                    done.append(f"showed another photograph of a product in the {block} band")
                    break
        elif kind == "swap_image":
            current = str(getattr(section, "photo", "") or getattr(section, "image_url", ""))
            better = next(
                (
                    row
                    for row in pool
                    if getattr(row, "url", "") not in ("", current)
                    and assets.shot_of(row) == "scene"
                    and int(getattr(row, "width", 0) or 0) >= 900
                ),
                None,
            )
            if better is not None and hasattr(section, "image_url"):
                section.image_url = better.url
                if hasattr(section, "photo"):
                    section.photo = better.url
                if hasattr(section, "art"):
                    section.art = None
                finding.status = "fixed"
                done.append(f"swapped the {block} photograph for {better.name or better.url}")
        elif kind == "rewrite":
            words = finding.value.strip()
            fields = type(section).model_fields
            name = finding.field
            if not words or name not in fields or fields[name].annotation is not str:
                continue
            if unsourced is not None and unsourced(words):
                finding.why = "the replacement stated a figure with no source, so it was not used"
                continue
            try:
                checked = type(section).model_validate({**section.model_dump(), name: words})
            except ValidationError:
                continue
            spec.sections[index] = checked
            if hasattr(checked, "art"):
                checked.art = None
            finding.status = "fixed"
            done.append(f"rewrote the {block} {name}")

    if drop:
        kept = [row for index, row in enumerate(spec.sections) if index not in drop]
        if len(kept) >= 4:
            spec.sections = kept
        else:
            for finding in findings:
                if finding.repair.startswith("drop_section"):
                    finding.status = "open"
            done = [note for note in done if not note.startswith("removed the")]
    return done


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
