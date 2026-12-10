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
