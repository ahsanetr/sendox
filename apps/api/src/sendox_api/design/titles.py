"""A product's name, as a card should say it.

A catalogue title is written for a catalogue: `BAMBOO SHEET SET - WHITE`,
`Putetrekk i bambus - Hvit (2 pk)`. It is searchable, it sorts, and six of
them in a grid under the heading "Putetrekk" say "Putetrekk" seven times.

Nothing here invents a word. A title is only ever shortened by what its
neighbours also say, or set in ordinary case where the shop typed capitals.
The catalogue's own spelling is what links and alt text still use.
"""

from __future__ import annotations

import re

# Words English titles keep small.
_SMALL = {"a", "an", "and", "at", "for", "in", "of", "on", "or", "the", "to", "with"}

# Capitals that are a size or a standard, in any language.
_KEPT = {"XS", "S", "M", "L", "XL", "XXL", "UV", "LED", "USB", "SPF"}

# What Shopify calls a product with no variants.
_PLACEHOLDER = re.compile(r"\s*[-\u2013\u2014|/]\s*default title\s*$", re.IGNORECASE)

# What is left dangling when a shared phrase is taken off one end.
_JOINERS = " \t-\u2013\u2014|/:\u00b7,"

# A shared phrase is taken out when at least this many cards say it.
MIN_TO_SHORTEN = 3


def _recased(title: str, english: bool) -> str:
    """A title typed in capitals, set in ordinary case.

    Only when the whole title shouts. One capitalised word in a mixed title
    is a name — OEKO-TEX, a model number — and is left exactly as typed.
    Short capitals and anything with a digit in it survive the recasing for
    the same reason: XL, 2PK and UV are not shouting.
    """
    letters = [char for char in title if char.isalpha()]
    if len(letters) < 4 or not all(char.isupper() for char in letters):
        return title

    def word(index: int, raw: str) -> str:
        bare = re.sub(r"[^\w]", "", raw)
        if any(char.isdigit() for char in bare) or bare in _KEPT:
            return raw
        if len(bare) <= 2 and english and bare.lower() not in _SMALL:
            return raw
        lowered = raw.lower()
        if index and (not english or bare.lower() in _SMALL):
            return lowered
        return lowered[:1].upper() + lowered[1:]

    return " ".join(word(index, raw) for index, raw in enumerate(title.split(" ")))


def _stuttered(title: str) -> str:
    """`Sheet Set Sheet Set - White` says its name twice. Once is enough."""
    words = title.split()
    for size in range(len(words) // 2, 0, -1):
        for start in range(len(words) - 2 * size + 1):
            one = [w.lower() for w in words[start : start + size]]
            two = [w.lower() for w in words[start + size : start + 2 * size]]
            if one == two and any(len(w) > 2 for w in one):
                return " ".join(words[: start + size] + words[start + 2 * size :])
    return title


def display(title: str, *, english: bool = True) -> str:
    """One title on its own, cleaned of what is only catalogue."""
    cleaned = _PLACEHOLDER.sub("", (title or "").strip())
    cleaned = re.sub(r"\s+", " ", cleaned)
    return _stuttered(_recased(cleaned, english)) or (title or "").strip()


def _shared(words: list[list[str]], *, from_end: bool) -> int:
    """How many words every title has in common at one end."""
    shortest = min(len(row) for row in words)
    count = 0
    for offset in range(shortest):
        position = -1 - offset if from_end else offset
        first = words[0][position].lower()
        if first.strip(_JOINERS) and all(row[position].lower() == first for row in words):
            count += 1
        else:
            break
    return count


def for_cards(titles: list[str], *, heading: str = "", english: bool = True) -> list[str]:
    """The titles of one band of cards, without what they all repeat.

    `Putetrekk i bambus - Hvit`, `… - Grå`, `… - Sand` under a heading are
    Hvit, Grå and Sand: the band has already said what they are. With no
    heading over them the shared words are the only thing naming the product,
    so they are kept unless what remains still reads as a name on its own —
    two words or more.
    """
    cleaned = [display(title, english=english) for title in titles]
    if len(cleaned) < MIN_TO_SHORTEN or len({c.lower() for c in cleaned}) < len(cleaned):
        return cleaned

    words = [title.split() for title in cleaned]
    # Both ends: `Putetrekk hvit - Dobbel` beside `Putetrekk beige - Dobbel`
    # shares its first word and its last, and "Hvit - Dobbel" on every card
    # still says "Dobbel" on every card.
    lead = _shared(words, from_end=False)
    shortest = min(len(row) for row in words)
    tail = min(_shared(words, from_end=True), max(shortest - lead - 1, 0))
    if not lead and not tail:
        return cleaned

    out: list[str] = []
    for row in words:
        kept = row[lead : len(row) - tail]
        text = " ".join(kept).strip(_JOINERS)
        # A leading "i"/"in"/"med" left behind by the cut says nothing alone.
        if not text or len(text) < 2:
            return cleaned
        out.append(text[:1].upper() + text[1:])

    named = bool(heading.strip())
    if not named and any(len(text.split()) < 2 for text in out):
        return cleaned
    return out
