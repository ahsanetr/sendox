"""A shop's own star rating and review count, read off its own pages.

"Rated 4.8 by 8,704 customers" is the strongest line a shop has and the one
an email must never make up. So the figure is not written by a model and not
typed by us: it is read from what the shop publishes — its structured data,
or the sentence its reviews widget prints — kept with the page it was read
from, and drawn into the email from there, the same way a price is.

**Exact or nothing.** A page that says "3,000+ reviews" or "200k+ happy
customers" has stated a slogan, not a count, and it is not read. Nothing
here rounds: 4.75 is shown as 4.75 and never as 4.8.

**The shop's, or one product's.** A rating printed under every product is
the shop's; one found on a single product page is that product's, and is
kept with its name so nothing presents it as more than it is.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from html import unescape
from typing import Any

from sendox_api.services import locale

# The most a rating is out of. A "9 of 12" on a page is something else.
BEST = 5.0

_OUT_OF = "|".join(re.escape(word) for word in sorted(locale.OUT_OF, key=len, reverse=True))
_REVIEWS = "|".join(re.escape(word) for word in sorted(locale.REVIEW_WORDS, key=len, reverse=True))
# "4,7 av 5 - 8 704 anmeldelser": the score, out of five, and within a few
# words an exact count of reviews. A "+" after the count is a slogan.
_SAID = re.compile(
    rf"(?<![\d.,])([1-5](?:[.,]\d{{1,2}})?)\s*(?:{_OUT_OF})\s*5(?!\d|[.,]\d)"
    rf"[^\d\n]{{0,40}}?"
    rf"(?<![\d.,])(\d{{1,3}}(?:[ \xa0\u202f.,]\d{{3}})+|\d+)(\+|k\b)?\s*(?:{_REVIEWS})\b",
    re.IGNORECASE,
)
_LD = re.compile(
    r"<script[^>]*type=[\"']application/ld\+json[\"'][^>]*>(.*?)</script>", re.S | re.I
)
_TAG = re.compile(r"<(script|style|noscript|template)\b.*?</\1>|<[^>]+>", re.S | re.I)


@dataclass(frozen=True)
class Rating:
    """One published rating. `subject` is empty when it is the shop's own."""

    value: float
    count: int
    subject: str = ""
    source: str = ""

    @property
    def pair(self) -> tuple[float, int]:
        return self.value, self.count

    def as_dict(self) -> dict[str, Any]:
        return {
            "value": self.value,
            "best": BEST,
            "count": self.count,
            "subject": self.subject,
            "source": self.source,
        }


def _number(raw: object) -> float | None:
    try:
        return float(str(raw).strip().replace(",", "."))
    except ValueError:
        return None


def _count(raw: object) -> int | None:
    digits = re.sub(r"[ \xa0\u202f.,]", "", str(raw).strip())
    return int(digits) if digits.isdigit() and int(digits) > 0 else None


def _structured(html: str) -> list[Rating]:
    found: list[Rating] = []

    def walk(node: Any) -> None:
        if isinstance(node, list):
            for item in node:
                walk(item)
            return
        if not isinstance(node, dict):
            return
        walk(node.get("@graph"))
        rating = node.get("aggregateRating")
        if not isinstance(rating, dict):
            return
        value = _number(rating.get("ratingValue"))
        best = _number(rating.get("bestRating") or BEST)
        count = _count(rating.get("reviewCount") or rating.get("ratingCount") or "")
        if value is None or count is None or best != BEST or not 0 < value <= BEST:
            return
        kinds = node.get("@type")
        kinds = {kinds} if isinstance(kinds, str) else set(kinds or [])
        of_a_product = bool(kinds & {"Product", "ProductGroup"})
        name = unescape(str(node.get("name") or "")).strip() if of_a_product else ""
        found.append(Rating(value, count, subject=name[:120]))

    for block in _LD.findall(html):
        try:
            walk(json.loads(block))
        except (ValueError, TypeError):
            continue
    return found


def in_text(text: str) -> list[Rating]:
    """Every exact rating a stretch of text states, in its own words."""
    found: list[Rating] = []
    for match in _SAID.finditer(text):
        if match.group(3):
            continue
        value, count = _number(match.group(1)), _count(match.group(2))
        if value is not None and count is not None and 0 < value <= BEST:
            found.append(Rating(value, count))
    return found


def read(html: str) -> list[Rating]:
    """Every exact rating one page publishes, once each."""
    visible = re.sub(r"\s+", " ", unescape(_TAG.sub(" ", html)))
    seen: dict[tuple[float, int], Rating] = {}
    for rating in [*_structured(html), *in_text(visible)]:
        seen.setdefault(rating.pair, rating)
    return list(seen.values())


def settle(pages: list[tuple[str, str, list[Rating]]]) -> Rating | None:
    """The one rating to show, from what each page said.

    `pages` is (address, the page's own title, its ratings). A rating printed
    on two pages or more is the shop's, and the most widely printed wins. If
    none repeats, the product with the most reviews speaks for itself, by
    name. A shop that prints nothing exact has no rating.
    """
    printed: dict[tuple[float, int], list[tuple[str, str, Rating]]] = {}
    for url, title, ratings in pages:
        for rating in ratings:
            printed.setdefault(rating.pair, []).append((url, title, rating))
    if not printed:
        return None
    pair, where = max(printed.items(), key=lambda item: (len(item[1]), item[0][1]))
    url, title, rating = where[0]
    if len(where) >= 2:
        return Rating(pair[0], pair[1], subject="", source=url)
    # Stated once: one product's, under the name its page gives it.
    pair, where = max(printed.items(), key=lambda item: item[0][1])
    url, title, rating = where[0]
    subject = rating.subject or title.split("|")[0].split(" - ")[0].strip()
    if not subject:
        return None
    return Rating(pair[0], pair[1], subject=subject[:120], source=url)
