"""Which of a brand's pictures this email should be offered, best first.

The pool knows a great deal about each picture — what it is of, whether type
can sit on it, how big it is, whether the merchant pinned it — and nothing at
all about the email being written. `assets.usable` returns it ordered by
source and then by width, so a brief about bed linen was offered the widest
photograph the brand owns whatever it was of, and the design agent chose from
a list where the relevant pictures might not appear.

Two things are ranked here, and keeping them apart is the point:

**Is it right for this email.** Pictures of the products the email shows, and
pictures whose subject reads like what the brief is about — scored with the
same locale-aware matching the catalogue uses, so a Norwegian brief matches a
Norwegian caption.

**Is it usable at all.** A described scene beats an undescribed one, because a
design can place it on purpose. A picture wide enough for a hero beats one that
would make a very long band. These are properties of the picture and they do
not change per email, which is why they are a tie-break and not the ranking:
the widest unrelated photograph in the catalogue is not the best picture for
*this* email, which is the thing the old order got backwards.

Near-duplicates are dropped rather than ranked. The same photograph re-encoded
by a CDN is two rows with one perceptual hash between them, and offering both
spends two of the few slots a prompt has on one picture.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

import structlog

from sendox_api.models import BrandAsset
from sendox_api.services import assets, product_lookup

log = structlog.get_logger(__name__)

# How close two perceptual hashes have to be to count as the same picture.
# Measured against the brands we have: the same photograph at two sizes lands
# within 5 bits, and two different photographs of the same room land outside
# 10.
SAME_PICTURE = 6

# How many pictures of one product to offer. Six angles on one duvet cover
# cannot crowd out every other room the brand has photographed.
PER_PRODUCT = 2

# What one design call is shown. More than this is prompt the model skims.
OFFERED = 12

# A picture wide enough to be a hero on a retina screen.
HERO_WIDTH = 900


@dataclass(frozen=True)
class Scored:
    """One picture, with why it is where it is.

    The reasons are not decoration: when an email uses the wrong photograph
    the question is whether the pool offered the right one, and a score with
    no reasons cannot answer it.
    """

    asset: BrandAsset
    score: float
    reasons: tuple[str, ...] = ()

    @property
    def name(self) -> str:
        return self.asset.name

    @property
    def url(self) -> str:
        return self.asset.url


@dataclass(frozen=True)
class Pool:
    """The pictures offered for one email, best first."""

    images: tuple[Scored, ...] = ()
    # Pictures left out because the pool already holds the same photograph.
    duplicates: tuple[str, ...] = ()
    # Pictures left out because this email only has room for so many.
    not_offered: int = 0
    reasons: dict[str, tuple[str, ...]] = field(default_factory=dict)

    @property
    def rows(self) -> list[BrandAsset]:
        """The assets themselves, in the order they were ranked."""
        return [item.asset for item in self.images]

    @property
    def names(self) -> list[str]:
        return [item.name for item in self.images if item.name]

    def by_name(self) -> dict[str, str]:
        """Name to URL, keeping the best-ranked picture of each name.

        A dict comprehension over the pool keeps the *last* of a repeated
        name, which is the worst one — and names repeat, because two pictures
        of one product are both called after it.
        """
        out: dict[str, str] = {}
        for item in self.images:
            if item.name:
                out.setdefault(item.name, item.url)
        return out

    def summary(self) -> list[str]:
        """One short line per picture, for the handover record."""
        return [
            f"{item.name or '(unnamed)'} · {item.score:.1f} · {', '.join(item.reasons)}"
            for item in self.images
        ]


def _subject_text(asset: BrandAsset) -> str:
    """Everything said about this picture, for matching against the brief."""
    return " ".join(
        part
        for part in (asset.name, asset.subject or "", asset.mood or "", asset.product_id or "")
        if part
    )


def _quality(asset: BrandAsset) -> tuple[float, list[str]]:
    """What this picture is worth regardless of the email it goes in."""
    score = 0.0
    reasons: list[str] = []
    shot = assets.shot_of(asset)
    described = bool((asset.subject or "").strip())

    if assets.is_pinned(asset):
        score += 3.0
        reasons.append("chosen by the brand")
    if shot == "scene" and described:
        # The only picture anybody has confirmed is a scene. An undescribed
        # page image is guessed to be one, and the guess is wrong for every
        # sale banner with its own lettering — which is exactly the picture
        # that must not end up behind a headline.
        score += 1.5
        reasons.append("a scene, described")
    elif described:
        score += 0.75
        reasons.append("described")
    if shot == "scene" and assets.shows_use(asset):
        # A launch or a product email is about the thing: a scene with it
        # being used says more than a room it might be somewhere in.
        score += 0.75
        reasons.append("the product in use")
    if assets.is_casual(asset):
        # A phone snapshot beside a studio photograph makes both look wrong.
        score -= 2.0
        reasons.append("a casual snapshot")
    if shot == "graphic":
        # It has lettering of its own. Usable alone, never under type.
        score -= 1.0
        reasons.append("a graphic")
    if asset.orientation in ("landscape", "square") and (asset.width or 0) >= HERO_WIDTH:
        score += 0.5
        reasons.append("big enough for a hero")
    ratio = (asset.height / asset.width) if asset.width else 1.0
    if ratio > 1.9:
        score -= 0.5
        reasons.append("very tall")
    if asset.safe_text_area not in ("", "none"):
        score += 0.25
        reasons.append(f"type can sit {asset.safe_text_area}")
    return score, reasons


def _without_duplicates(pool: Sequence[BrandAsset]) -> tuple[list[BrandAsset], list[str]]:
    """One row per photograph, keeping the biggest copy of each.

    Exact duplicates are already one row — the content hash is unique per
    workspace. This is for the near ones: the same picture re-encoded or
    served at a second size.
    """
    kept: list[BrandAsset] = []
    dropped: list[str] = []
    for asset in sorted(pool, key=lambda a: -(a.width or 0)):
        twin = next(
            (
                other
                for other in kept
                if asset.phash
                and other.phash
                and assets.hamming(asset.phash, other.phash) <= SAME_PICTURE
            ),
            None,
        )
        if twin is None:
            kept.append(asset)
        else:
            dropped.append(f"{asset.name or asset.url} (same picture as {twin.name or twin.url})")
    return kept, dropped


def rank(
    pool: Sequence[BrandAsset],
    *,
    focus: str = "",
    product_titles: Sequence[str] = (),
    product_ids: Sequence[str] = (),
    language: str | None = None,
    limit: int = OFFERED,
    per_product: int = PER_PRODUCT,
) -> Pool:
    """The pictures to offer this email, best first.

    `product_titles` and `product_ids` are the products the email actually
    shows. A picture of one of them is the strongest signal there is — it is
    the photograph of the thing being sold — and it outranks any amount of
    width.
    """
    if not pool:
        return Pool()

    kept, duplicates = _without_duplicates(pool)
    wanted_ids = {str(pid) for pid in product_ids if pid}
    wanted_titles = {title.lower() for title in product_titles if title}

    scored: list[Scored] = []
    for asset in kept:
        score, reasons = _quality(asset)

        if asset.product_id and str(asset.product_id) in wanted_ids:
            score += 4.0
            reasons.insert(0, "of a product this email shows")
        elif asset.name and asset.name.lower() in wanted_titles:
            score += 3.0
            reasons.insert(0, "named after a product this email shows")

        # What the picture is of, against what the email is about, in the
        # brand's own language. The same scoring the catalogue is ranked with,
        # so a Norwegian caption matches a Norwegian brief.
        if focus:
            about = product_lookup.score(
                focus, _subject_text(asset), assets.shot_of(asset), language=language
            )
            if about:
                score += about
                reasons.append(f"matches the brief ({about:.1f})")

        scored.append(Scored(asset=asset, score=score, reasons=tuple(reasons)))

    # Highest first, and ties keep the order they arrived in, which is the
    # pool's own (product shots before page images, widest first).
    scored.sort(key=lambda item: -item.score)

    offered: list[Scored] = []
    taken: dict[str, int] = {}
    for item in scored:
        key = str(item.asset.product_id or item.name or item.asset.url)
        if taken.get(key, 0) >= per_product:
            continue
        taken[key] = taken.get(key, 0) + 1
        offered.append(item)
        if len(offered) >= limit:
            break

    return Pool(
        images=tuple(offered),
        duplicates=tuple(duplicates),
        not_offered=max(0, len(kept) - len(offered)),
        reasons={item.name: item.reasons for item in offered if item.name},
    )


def heroes(pool: Pool) -> list[Scored]:
    """The pictures a headline could actually sit on.

    Not a filter the design agent is forced through — it may use a picture
    plainly — but the answer to "is there anything here to build a hero on",
    which decides whether an email with no photograph is a failure or the
    only honest option.
    """
    return [
        item
        for item in pool.images
        if assets.shot_of(item.asset) != "graphic"
        and (item.asset.width or 0) >= HERO_WIDTH
        and item.asset.orientation in ("landscape", "square")
    ]


def describe(pool: Pool) -> dict[str, Any]:
    """The pool as a record, for the handover log."""
    return {
        "offered": pool.names,
        "heroes": [item.name for item in heroes(pool)],
        "duplicates_dropped": len(pool.duplicates),
        "not_offered": pool.not_offered,
    }
