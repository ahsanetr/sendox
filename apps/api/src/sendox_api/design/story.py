"""Does the email say one thing once, or the same thing three times?

The single creative pass plans a story before it picks a block: a hook, the
products, the proof, a close, each a different thing the reader learns. This
is the check that the plan was kept — read off the assembled email, not off
what the plan claimed, because a section whose job is "close" and whose
headline is the hero's headline again has kept the label and not the rule.

Two things count as a repeat. A later headline made of the hero's words. And
the offer's figure set as a headline a second time: "30 % på alle putetrekk"
at the top and "30 % rabatt, bare i helgen" at the bottom is one message
with a sandwich filling. The offer may be *mentioned* again — in a body line,
on a button — which is how a reader who scrolled past the top learns it.
"""

from __future__ import annotations

import itertools
import re
from dataclasses import dataclass
from typing import Any

# Bands that frame an email without being part of what it says.
FURNITURE = ("logo_header", "footer", "announcement_bar", "fine_print", "usp_row", "icon_usp_row")

# A section that exists only to restate. When it repeats the hero it is
# removed; any other repeat is sent back to be written again.
RESTATEMENTS = ("offer_recap",)

# The share of the shorter line's words found in the other.
SAME_LINE = 0.7

_WORD = re.compile(r"[^\W\d_]{3,}|\d+(?:[.,]\d+)?", re.UNICODE)
_FIGURE = re.compile(r"\d+(?:[.,]\d+)?\s?%")


@dataclass(frozen=True)
class Repeat:
    """One section saying what an earlier one already said."""

    index: int  # position in the spec, from 0
    of: int
    block: str
    line: str
    why: str

    def as_note(self) -> str:
        return f'section {self.index + 1} ({self.block}) "{self.line[:80]}" — {self.why}'


def _words(text: str) -> set[str]:
    return {match.group(0).lower() for match in _WORD.finditer(text)}


def _figures(text: str) -> set[str]:
    return {re.sub(r"\s", "", match.group(0)).replace(",", ".") for match in _FIGURE.finditer(text)}


def lead(section: Any) -> str:
    """The line a reader takes a section to be saying."""
    parts = [
        str(getattr(section, name, "") or "")
        for name in ("headline", "heading")
        if isinstance(getattr(section, name, ""), str)
    ]
    if getattr(section, "block", "") in RESTATEMENTS:
        parts += [
            str(getattr(section, "eyebrow", "") or ""),
            str(getattr(section, "detail", "") or ""),
        ]
    return " ".join(part for part in parts if part.strip()).strip()


def _same(one: str, two: str) -> bool:
    left, right = _words(one), _words(two)
    if min(len(left), len(right)) < 2:
        return False
    return len(left & right) / min(len(left), len(right)) >= SAME_LINE


def repeats(spec: Any) -> list[Repeat]:
    """Every section that says again what an earlier section said."""
    said: list[tuple[int, str]] = []
    found: list[Repeat] = []
    hero: tuple[int, str] | None = None

    for index, section in enumerate(getattr(spec, "sections", None) or []):
        if section.block in FURNITURE:
            continue
        line = lead(section)
        if not line:
            continue
        if hero is None:
            hero = (index, line + " " + str(getattr(section, "badge", "") or ""))
            said.append((index, line))
            continue

        earlier = next(((at, text) for at, text in said if _same(line, text)), None)
        if earlier is not None:
            found.append(
                Repeat(
                    index, earlier[0], section.block, line, "says the same as an earlier headline"
                )
            )
        elif _figures(line) & _figures(hero[1]):
            found.append(
                Repeat(
                    index,
                    hero[0],
                    section.block,
                    line,
                    "sets the offer as a headline a second time",
                )
            )
        said.append((index, line))
    return found


def without_restatements(spec: Any, found: list[Repeat]) -> tuple[list[Repeat], list[str]]:
    """Remove the repeats that are only restatements. Returns the rest, and what went."""
    gone = {repeat.index for repeat in found if repeat.block in RESTATEMENTS}
    if not gone:
        return found, []
    removed = [spec.sections[index].block for index in sorted(gone)]
    spec.sections = [s for index, s in enumerate(spec.sections) if index not in gone]
    # The positions of what is left have moved; read them again.
    return repeats(spec), removed


# A band that is only a heading and a line under it.
HEADING_BANDS = ("section_intro",)


def one_heading(spec: Any) -> list[str]:
    """Take out a heading set directly under another heading.

    A heading band followed by a grid whose first group has a heading of its
    own is two headings back to back: "Finn fargen som fullender soverommet"
    and, an inch below it, "Hele putetrekk-sortimentet". The band above has
    already introduced what follows, so the group's own is the one that goes.
    Returns what was removed.
    """
    removed: list[str] = []
    sections = getattr(spec, "sections", None) or []
    for above, below in itertools.pairwise(sections):
        if above.block not in HEADING_BANDS or not str(getattr(above, "heading", "")).strip():
            continue
        groups = getattr(below, "groups", None) or []
        if groups and str(getattr(groups[0], "heading", "")).strip():
            removed.append(groups[0].heading)
            groups[0].heading = ""
    return removed


# Blocks that can carry the hook: the first thing a reader sees.
HOOKS = ("hero_overlay", "hero_text")


def opens_with_a_hook(spec: Any) -> bool:
    """Whether the first thing after the furniture is a hero.

    A story is planned as a hook, the products, the proof and a close, and a
    plan can keep three of the four: an email that began with a product card
    under the logo was a catalogue page with a footer. Whatever the email is
    for, something has to say so before anything is offered.
    """
    for section in getattr(spec, "sections", None) or []:
        if section.block in FURNITURE:
            continue
        return section.block in HOOKS
    return False


NO_HOOK = (
    "# Your previous email had no hook\n\n"
    "It opened straight into a section that is not a hero. The first section after "
    "the logo is the hook: a `hero_overlay` or a `hero_text` that says, in one "
    "headline, what this email is about. Keep the rest of the design; add the hook "
    "above it, saying something the sections below do not."
)


# Words set in quotation marks, three or more of them: somebody being quoted.
_QUOTED = re.compile(
    r"[\u201c\u201e\u00ab\"]\s*([^\u201c\u201d\u201e\u00ab\u00bb\"]{10,}?)\s*[\u201d\u00bb\u201c\"]"
)
_OPEN_OR_CLOSE = re.compile(r"[\u201c\u201d\u201e\u00ab\u00bb\"]")


def _flat(text: str) -> str:
    return re.sub(r"[^\w]+", " ", text.lower(), flags=re.UNICODE).strip()


def _strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [text for item in value.values() for text in _strings(item)]
    if isinstance(value, list):
        return [text for item in value for text in _strings(item)]
    return []


def invented_quotes(spec: Any, said_by_the_brand: str) -> list[str]:
    """Quotations in the email that nobody the brand can name ever said.

    "I didn't notice how much noise I'd got used to" in quotation marks is a
    customer speaking, and a customer who does not exist is a fabricated
    review. A quotation is kept only when its words are in the brand's own
    material as it was given — a review on its site, a line from its about
    page. Anything else in quotation marks is returned.
    """
    known = _flat(said_by_the_brand)
    found: list[str] = []
    for section in getattr(spec, "sections", None) or []:
        if section.block in ("footer", "logo_header"):
            continue
        for text in _strings(section.model_dump(exclude={"art", "button", "photo_marks"})):
            for match in _QUOTED.finditer(text):
                quoted = match.group(1).strip()
                if len(quoted.split()) >= 3 and _flat(quoted) not in known:
                    found.append(quoted)
    return list(dict.fromkeys(found))


def unquoted(spec: Any, quotes: list[str]) -> None:
    """Take the quotation marks off lines that were not anybody's words.

    The last resort, after the email has been asked for once: the sentence
    stays, as the brand's own, and stops claiming to be somebody else's.
    """
    wanted = {_flat(quote) for quote in quotes}

    def mend(value: Any) -> Any:
        if isinstance(value, str):
            if any(_flat(m.group(1)) in wanted for m in _QUOTED.finditer(value)):
                return _OPEN_OR_CLOSE.sub("", value).strip()
            return value
        if isinstance(value, dict):
            return {key: mend(item) for key, item in value.items()}
        if isinstance(value, list):
            return [mend(item) for item in value]
        return value

    for index, section in enumerate(spec.sections):
        if section.block in ("footer", "logo_header"):
            continue
        before = section.model_dump()
        after = mend(before)
        if after != before:
            spec.sections[index] = type(section).model_validate(after)


def quotes_correction(found: list[str]) -> str:
    return (
        "# Your previous email quoted somebody nobody can name\n\n"
        + "\n".join(f'- "{quote[:120]}"' for quote in found[:4])
        + "\n\nThose words are in quotation marks, as if a customer said them, and "
        "nothing in the brand's material says them. Write the line in the brand's own "
        "voice, without quotation marks — or, if the context contains a real review, "
        "quote it exactly and name who said it. Keep the rest of the design."
    )


# Blocks where one named person does speak: a letter is signed.
SIGNED = ("letter_text",)
_SENTENCE = re.compile(r"[^.!?\u2026\n]+[.!?\u2026]*")


def customer_voice(spec: Any, said_by_the_brand: str, language: str | None = None) -> list[str]:
    """Lines written as one person speaking for themselves, whoever that is.

    "I thought I was just tired" as a hero's headline is a customer talking,
    with or without quotation marks round it, and nobody the brand can name
    said it. A shop speaks as "we". A line in the first person singular is
    kept only where its words are in the brand's own material as given — a
    real review — or in a letter, which is signed.
    """
    from sendox_api.services import locale

    words = "|".join(re.escape(word) for word in locale.first_person(language))
    speaking = re.compile(rf"(?<![\w'\u2019-])(?:{words})(?![\w-])")
    known = _flat(said_by_the_brand)
    found: list[str] = []
    for section in getattr(spec, "sections", None) or []:
        if section.block in ("footer", "logo_header", *SIGNED):
            continue
        for text in _strings(section.model_dump(exclude={"art", "button", "photo_marks"})):
            for sentence in _SENTENCE.findall(text):
                said = _OPEN_OR_CLOSE.sub("", sentence).strip()
                if speaking.search(said) and _flat(said) not in known:
                    found.append(said)
    return list(dict.fromkeys(found))


def voice_correction(found: list[str]) -> str:
    return (
        "# Your previous email spoke as a customer nobody can name\n\n"
        + "\n".join(f"- {line[:120]}" for line in found[:4])
        + "\n\nThose lines are in the first person, as one customer speaking, and "
        "nothing in the brand's material says them. The brand speaks as itself: say "
        'the same thing to the reader ("you") or about the product, with no "I" '
        'or "my". Only a real review from the context, quoted exactly with the name '
        "of who said it, may be in the first person. Keep the rest of the design."
    )


def correction(found: list[Repeat]) -> str:
    return (
        "# Your previous email repeated itself\n\n"
        + "\n".join(f"- {repeat.as_note()}" for repeat in found)
        + "\n\nEach section has one job and says something the reader has not been told "
        "yet. Keep the design; give these sections a different thing to say — a reason "
        "to buy from the brand's own facts, a product, a proof — or remove them. The "
        "offer may be mentioned again in a body line or on a button, never as another "
        "headline."
    )
