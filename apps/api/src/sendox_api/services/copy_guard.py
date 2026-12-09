"""Nothing unfinished reaches a draft.

Three emails were built with "[RABATT]" where the discount should have been.
A model told not to invent a figure leaves a gap for somebody to fill, and
nobody fills it: the gap is the email. The same is true of a `{first_name}`
with no fallback, which a contact we know nothing about receives as an empty
space after "Hi", and of "lorem ipsum" and "TODO", which are a writer's notes
to themselves.

This is the last thing copy passes before it is stored, for both the written
draft and the designed email, and it does not ask a model anything:

* a known token with no fallback is given the one this system suggests —
  that is a repair, and it loses nothing;
* anything else unfinished has its sentence taken out;
* and what is stored is checked once more, so that a way round this that
  nobody has thought of fails loudly instead of being sent.
"""

from __future__ import annotations

import re
from typing import Any

from sendox_api.services import personalisation

# "[RABATT]", "[date to be confirmed]". Square brackets have no other job in
# marketing copy.
_BRACKETS = re.compile(r"\[[^\[\]{}]{2,120}\]")
# "<discount>", "<<name>>" — the same gap in another spelling. Short and
# lower-case words only, so it cannot be mistaken for markup.
_ANGLES = re.compile(r"<{1,2}[a-zA-Z][a-zA-Z _-]{1,30}>{1,2}")
# A blank to write on, or a figure to be supplied: "___", "XX%", "X kr".
_BLANKS = re.compile(r"_{3,}|\bX{2,}\s?%|\b\d*X{2,}\b")
_NOTES = re.compile(
    r"\blorem\b|\bipsum\b|\bplaceholder\b|\binsert\b[^.!?]{0,40}\bhere\b"
    r"|\bsettes inn her\b|\bfylles inn\b|\bto be (?:confirmed|added)\b",
    re.IGNORECASE,
)
# A writer's note to themselves, in capitals only: "todo" is Spanish for
# "everything" and belongs in a great many honest sentences.
_SHOUTED = re.compile(r"\b(?:TODO|TBD|TBC|FIXME)\b")
# Filled in by the sender for every recipient, never by a writer.
SYSTEM_TOKENS = frozenset({"unsubscribe_url", "view_in_browser_url"})
_FALLBACKS = {token.name: token.suggested_fallback for token in personalisation.TOKENS}
# Not prose: an address may hold braces, and an id is not a sentence.
NOT_COPY = frozenset({"block", "url", "image_url", "product_id", "variant_id", "surface"})


class UnfinishedCopy(RuntimeError):
    """Copy with a gap in it got as far as being stored."""


def mend(text: str) -> str:
    """`{first_name}` becomes `{first_name|there}`. Nothing else changes."""

    def with_fallback(match: re.Match[str]) -> str:
        name = match.group(1)
        if name in SYSTEM_TOKENS or name not in _FALLBACKS:
            return match.group(0)
        return f"{{{name}|{_FALLBACKS[name]}}}"

    return personalisation.BARE_TOKEN_PATTERN.sub(with_fallback, text)


def problems(text: str) -> list[str]:
    """Everything in this text that is a gap rather than a word."""
    if not text or not text.strip():
        return []
    found = [m.group(0) for m in _BRACKETS.finditer(text)]
    found += [m.group(0) for m in _ANGLES.finditer(text)]
    found += [m.group(0) for m in _BLANKS.finditer(text)]
    found += [m.group(0) for m in _NOTES.finditer(text)]
    found += [m.group(0) for m in _SHOUTED.finditer(text)]
    for match in personalisation.BARE_TOKEN_PATTERN.finditer(text):
        if match.group(1) not in SYSTEM_TOKENS:
            found.append(match.group(0))
    for match in personalisation.TOKEN_PATTERN.finditer(text):
        if match.group(1) not in personalisation.TOKEN_NAMES:
            found.append(match.group(0))
    return list(dict.fromkeys(found))


def clean(text: str) -> tuple[str, list[str]]:
    """The text, finished: tokens mended, and any sentence with a gap removed."""
    from sendox_api.services.validation import strike

    out = mend(text)
    found = problems(out)
    for gap in found:
        out = strike(out, gap)
    # A sentence splitter cannot be trusted with every gap; what it missed
    # is cut out by itself rather than left.
    for gap in problems(out):
        out = out.replace(gap, "")
    return " ".join(out.split()) if found else out, found


def clean_within(value: Any) -> tuple[Any, list[str]]:
    """Every piece of prose in a nested document, cleaned."""
    removed: list[str] = []

    def walk(item: Any) -> Any:
        if isinstance(item, str):
            cleaned, found = clean(item)
            removed.extend(found)
            return cleaned
        if isinstance(item, list):
            return [walk(one) for one in item]
        if isinstance(item, dict):
            return {key: (inner if key in NOT_COPY else walk(inner)) for key, inner in item.items()}
        return item

    return walk(value), list(dict.fromkeys(removed))


def problems_within(value: Any) -> list[str]:
    found: list[str] = []
    if isinstance(value, str):
        return problems(value)
    if isinstance(value, list):
        for one in value:
            found += problems_within(one)
    elif isinstance(value, dict):
        for key, inner in value.items():
            if key not in NOT_COPY:
                found += problems_within(inner)
    return list(dict.fromkeys(found))


def insist(value: Any, what: str) -> None:
    """The last check. Raises if anything unfinished is still there."""
    left = problems_within(value)
    if left:
        raise UnfinishedCopy(f"{what} still holds unfinished copy: {', '.join(left[:4])}")
