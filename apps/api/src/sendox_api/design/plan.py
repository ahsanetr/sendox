"""The design plan: what the agent decided, and why, before anything renders.

The plan is the artefact that makes "the agent designed this" a checkable
claim rather than a slogan. Every section records what it is for in *this*
email, which reference it took its idea from and which element of it, and why
that fits this brief. A section that cannot answer those is a section that
was reached for out of habit.

It is also where the copy slots live. The design decides that the opening
needs an eyebrow, a headline of about six words and a line of support; the
Copywriting Agent then writes those three things knowing exactly how much
room each has and what each is doing. Asking one model to design and write at
the same time gets copy bent to fit a layout, or a layout bent to fit a
sentence, and usually both.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from sendox_api.design.spec import EmailSpec

# Above this, two emails are the same email. Measured on the sequence of
# block types, because that is the shape a reader actually perceives — two
# emails with different words in the same eight blocks in the same order are
# one design used twice.
TOO_SIMILAR = 0.75

# Borrowing from one reference is copying it. The floor is two, and the plan
# must argue its way out rather than silently fall below it.
MIN_REFERENCES = 2


class Borrowing(BaseModel):
    """Where a section's idea came from."""

    # A library slug, or "original" for something the agent reasoned its way
    # to. "original" is a legitimate answer and is not penalised — a plan
    # that attributes everything is a plan that is flattering the prompt.
    reference: str = Field(default="original", max_length=80)
    # The element taken: "the numbered dark band explaining the rule", not
    # "the layout". If it cannot be named this specifically it was not
    # borrowed, it was copied.
    element: str = Field(default="", max_length=240)

    @property
    def is_original(self) -> bool:
        return self.reference.strip().lower() in ("", "original", "none")


class CopySlot(BaseModel):
    """One piece of writing this section needs, and its brief."""

    name: str = Field(..., max_length=60)
    # What the line is for. Empty when the line itself is here: the single
    # creative pass writes the words where it decides they are needed, so
    # there is no second writer to brief.
    intent: str = Field(default="", max_length=300)
    # The finished words, or the lines of a list field.
    text: str | list[str] = ""
    # Roughly how long, in words. A guide for the writer, not a validator:
    # rejecting copy for being seven words instead of six would be absurd,
    # but a headline written without knowing it has to fit on one line of a
    # 375px screen is a headline that will not.
    words: int = Field(default=8, ge=1, le=120)


class ImageChoice(BaseModel):
    """Which picture goes here, and why that one."""

    source: str = Field(default="", max_length=200)
    reason: str = Field(default="", max_length=300)


class PlannedSection(BaseModel):
    # `copy` is the natural name for the slots and is also `BaseModel.copy`,
    # so the field is aliased: the model still returns `"copy"`, and nothing
    # here shadows a method on its own base class.
    #
    # `extra="allow"` because a model writing a section puts a block's own
    # field beside `block` and `purpose`, not inside `props` — which is the
    # natural shape and the one the schema half-invites. Ignoring extras
    # meant `grouped_product_grid.groups` was produced, silently dropped,
    # and then reported back as "field required", so the next attempt wrote
    # it in the same place and the loop could not converge.
    model_config = ConfigDict(populate_by_name=True, extra="allow")

    block: str = Field(..., max_length=40)
    purpose: str = Field(..., max_length=300)
    # The one job this section does in the email's story: the hook, the
    # products, the proof, the close. Two sections with the same job are one
    # section said twice, which is what the story is planned first to stop.
    job: str = Field(default="", max_length=20)
    borrowed_from: Borrowing = Field(default_factory=Borrowing)
    why: str = Field(default="", max_length=400)
    copy_slots: list[CopySlot] = Field(default_factory=list, alias="copy")
    # Structural values the writer has no say in: a list of steps, a layout
    # variant, a discount code, which side the image sits on. Separate from
    # the copy slots because they are decisions, not sentences — and a block
    # like `numbered_steps` is meaningless without them, so there has to be
    # somewhere for them to go.
    props: dict[str, Any] = Field(default_factory=dict)
    image: ImageChoice | None = None
    # Product GIDs only. Prices, URLs and photographs are resolved from the
    # Shopify sync at render time; the design never sees a price and so can
    # never state one.
    products: list[str] = Field(default_factory=list)

    @field_validator("copy_slots", mode="before")
    @classmethod
    def _written_or_briefed(cls, value: Any) -> Any:
        """`copy` as the words themselves, keyed by the field they fill.

        `{"headline": "Soft all night", "titles": ["One", "Two"]}` is how the
        single pass writes. A list of slots — a name and an intent each — is
        how a plan was written when a second pass filled it, and every stored
        plan is in that shape, so both are read.
        """
        if isinstance(value, dict):
            return [
                {"name": str(name), "text": text if isinstance(text, list) else str(text or "")}
                for name, text in value.items()
                if isinstance(text, str | int | float | list)
            ]
        return value


class StoryBeat(BaseModel):
    """One thing the email says, decided before any block is chosen."""

    job: str = Field(default="", max_length=20)
    says: str = Field(default="", max_length=300)


class DesignPlan(BaseModel):
    idea: str = Field(..., max_length=400)
    # The story, planned first: each beat a different thing the reader
    # learns. Empty on plans made before the story was planned at all.
    story: list[StoryBeat] = Field(default_factory=list, max_length=8)
    # The design's choices about the whole email, as named steps. Validated
    # where it is used (`design/spec.Look`), so a step that does not exist
    # is the default rather than a failed plan.
    look: dict[str, Any] = Field(default_factory=dict)
    # What the email is sent under, written in the same pass as what is in
    # it: the envelope and the letter by one hand, stating one offer.
    subject_lines: list[str] = Field(default_factory=list, max_length=8)
    preheader: str = Field(default="", max_length=300)
    sections: list[PlannedSection] = Field(..., min_length=3, max_length=20)
    # Required only when fewer than two references were drawn on, which the
    # agent is allowed to do if it can say why.
    single_reference_reason: str = Field(default="", max_length=400)

    @property
    def written(self) -> dict[str, str | list[str]]:
        """Every line the plan wrote, keyed `s<n>.<field>` as assembly reads it."""
        out: dict[str, str | list[str]] = {}
        for index, section in enumerate(self.sections, start=1):
            for slot in section.copy_slots:
                if slot.text:
                    out[f"s{index}.{slot.name}"] = slot.text
        return out

    def rewrite(self, written: dict[str, str | list[str]]) -> None:
        """Put checked words back, so the plan says what the email says."""
        for index, section in enumerate(self.sections, start=1):
            for slot in section.copy_slots:
                key = f"s{index}.{slot.name}"
                if key in written:
                    slot.text = written[key]

    @property
    def block_sequence(self) -> list[str]:
        return [section.block for section in self.sections]

    @property
    def references(self) -> list[str]:
        """Distinct library entries this plan drew on, in first-use order."""
        seen: list[str] = []
        for section in self.sections:
            slug = section.borrowed_from.reference.strip()
            if section.borrowed_from.is_original or slug in seen:
                continue
            seen.append(slug)
        return seen


def levenshtein(one: list[str], two: list[str]) -> int:
    """Edit distance between two sequences of block types."""
    if not one:
        return len(two)
    previous = list(range(len(two) + 1))
    for i, left in enumerate(one, start=1):
        current = [i]
        for j, right in enumerate(two, start=1):
            current.append(
                min(
                    previous[j] + 1,
                    current[j - 1] + 1,
                    previous[j - 1] + (left != right),
                )
            )
        previous = current
    return previous[-1]


def similarity(one: list[str], two: list[str]) -> float:
    """1.0 for the same sequence of blocks, 0.0 for nothing in common."""
    longest = max(len(one), len(two))
    if longest == 0:
        return 1.0
    return 1 - levenshtein(one, two) / longest


def closest_reference(plan: DesignPlan, references: dict[str, EmailSpec]) -> tuple[str, float]:
    """The reference this plan most resembles, and how much."""
    best_slug, best_score = "", 0.0
    for slug, spec in references.items():
        score = similarity(plan.block_sequence, [s.block for s in spec.sections])
        if score > best_score:
            best_slug, best_score = slug, score
    return best_slug, round(best_score, 3)


class TooFewReferences(ValueError):
    """The plan leaned on one reference, without saying why.

    The floor is two because borrowing from one is copying it with extra
    steps. It is not absolute — a plan may fall below it by arguing the
    case in `single_reference_reason` — but it may not fall below it
    silently, which is what happened while this rule lived only in the
    prompt and `MIN_REFERENCES` sat unread.
    """

    def __init__(self, used: list[str]) -> None:
        self.used = used
        named = ", ".join(f"`{slug}`" for slug in used) or "none"
        super().__init__(
            f"this design draws on {len(used)} reference ({named}). Take a "
            f"structural idea from at least one more, or set "
            f"`single_reference_reason` to say why this brief is better served "
            f"by staying with one."
        )


class TooClose(ValueError):
    """The plan reproduced one reference instead of synthesising several."""

    def __init__(self, slug: str, score: float) -> None:
        self.slug = slug
        self.score = score
        super().__init__(
            f"this design is {round(score * 100)}% the same sequence of blocks as "
            f"`{slug}`. The library is for ideas, not layouts to reproduce. "
            f"Recombine: keep what genuinely suits this brief, take at least one "
            f"structural idea from a different reference, and change the rhythm — "
            f"if `{slug}` is product-led, open differently."
        )


def check(plan: DesignPlan, references: dict[str, EmailSpec]) -> None:
    """Raise if the plan is one reference wearing different words.

    Two tests, because they catch different failures. Similarity catches a
    plan that reproduced a shape; the reference count catches one that drew
    on a single source but rearranged it enough to pass.
    """
    slug, score = closest_reference(plan, references)
    if score > TOO_SIMILAR:
        raise TooClose(slug, score)

    used = plan.references
    if len(used) < MIN_REFERENCES and not plan.single_reference_reason.strip():
        raise TooFewReferences(used)
