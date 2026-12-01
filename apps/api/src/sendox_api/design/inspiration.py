"""Choosing what the design agent gets to look at.

Nothing in the library is a template. It is a moodboard: the agent is shown
several designs and asked to design its own email, the way a designer works
from references rather than from a file to fill in. Everything in this module
exists to make that true in practice rather than only in the prompt.

The failure mode is specific and it is not "picks a bad reference". It is
picking six good ones that are all the same idea. A brief about a sale is
closest to every sale email in the library, so a plain top-six by relevance
hands the model six photo-led discount grids, and the only email it can
design from that is a seventh photo-led discount grid. Diversity is not a
nicety here — it is the input that makes synthesis possible at all.

So selection is maximal marginal relevance: each pick trades how well it fits
the brief against how different it is from what has already been picked. The
scores are lexical rather than embedded, deliberately. The corpus is a few
dozen short, hand-written entries, the vocabulary is shared, and a number
that can be explained in a sentence — "these two entries share these words" —
is worth more here than one that cannot.
"""

from __future__ import annotations

import io
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

import structlog

from sendox_api.clients import claude
from sendox_api.design.references import REFERENCES
from sendox_api.design.spec import EmailSpec

log = structlog.get_logger(__name__)

# How far to lean on relevance over difference.
LAMBDA = 0.6

# Two entries this alike are the same idea twice, and the second one buys the
# model nothing. A hard cap rather than more diversity weight, because the
# arithmetic alone does not get there: a near-duplicate of a relevant entry
# still scores slightly positive, while something genuinely different but
# less relevant scores zero, so the duplicate wins on a tie-break nobody
# intended. Near-duplicates are deferred rather than dropped — if there is
# nothing else left, a seventh sale email beats an empty slot.
NEAR_DUPLICATE = 0.8

DEFAULT_K = 6

# Words that appear in nearly every entry and therefore separate none of them.
STOP = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "but",
        "by",
        "for",
        "from",
        "has",
        "have",
        "how",
        "in",
        "into",
        "is",
        "it",
        "its",
        "of",
        "on",
        "or",
        "that",
        "the",
        "their",
        "them",
        "then",
        "there",
        "these",
        "this",
        "to",
        "use",
        "used",
        "uses",
        "using",
        "was",
        "what",
        "when",
        "where",
        "which",
        "who",
        "will",
        "with",
        "you",
        "your",
        "email",
        "emails",
        "customer",
        "customers",
        "brand",
        "brands",
        "shop",
        "store",
        "one",
        "two",
        "three",
        "not",
        "no",
        "yes",
        "can",
        "does",
        "do",
        "done",
    }
)


@dataclass
class Inspiration:
    """One reference, in the three forms the agent is shown it in."""

    slug: str
    name: str
    description: str
    # The structured spec, where this reference has one. Six of them do. The
    # rest contribute their written anatomy and their picture, which is still
    # most of what makes a design worth looking at.
    spec: EmailSpec | None = None
    image: claude.Image | None = None
    relevance: float = 0.0

    @property
    def block_sequence(self) -> list[str]:
        return [section.block for section in self.spec.sections] if self.spec else []


@dataclass
class Candidate:
    """A library row, reduced to what selection needs."""

    slug: str
    name: str
    description: str
    kind: str
    image_url: str | None = None
    tokens: frozenset[str] = field(default_factory=frozenset)


def tokenise(text: str) -> frozenset[str]:
    words = re.findall(r"[a-zA-Z][a-zA-Z'-]+", text.lower())
    return frozenset(w for w in words if len(w) > 2 and w not in STOP)


def jaccard(one: frozenset[str], two: frozenset[str]) -> float:
    if not one or not two:
        return 0.0
    return len(one & two) / len(one | two)


def select(
    candidates: list[Candidate],
    brief_text: str,
    *,
    k: int = DEFAULT_K,
    lambda_: float = LAMBDA,
) -> list[Candidate]:
    """Top `k` by relevance to the brief, re-ranked so they differ from each other.

    The first pick is simply the most relevant. Each one after it maximises
    `lambda * relevance - (1 - lambda) * (closest similarity to anything already picked)`, so
    a near-duplicate of an earlier pick has to be a great deal more relevant
    to earn its place.
    """
    wanted = tokenise(brief_text)
    scored = sorted(
        ((jaccard(wanted, c.tokens), c) for c in candidates),
        key=lambda pair: (-pair[0], pair[1].slug),
    )
    if not scored:
        return []

    chosen: list[tuple[float, Candidate]] = [scored[0]]
    pool = scored[1:]

    while pool and len(chosen) < k:
        best_index, best_score = -1, float("-inf")
        fallback_index, fallback_score = 0, float("-inf")

        for index, (relevance, candidate) in enumerate(pool):
            closest = max(
                (jaccard(candidate.tokens, picked.tokens) for _, picked in chosen),
                default=0.0,
            )
            score = lambda_ * relevance - (1 - lambda_) * closest
            if score > fallback_score:
                fallback_index, fallback_score = index, score
            if closest < NEAR_DUPLICATE and score > best_score:
                best_index, best_score = index, score

        chosen.append(pool.pop(best_index if best_index >= 0 else fallback_index))

    return [candidate for _, candidate in chosen]


def _thumbnail(image_url: str | None, library_dirs: Sequence[Path]) -> claude.Image | None:
    """The reference's own picture, read off disk.

    Served from a URL the agent cannot fetch, so the filename is taken from
    the URL and the bytes from the directory the uploader wrote them to. A
    missing file is not an error: the entry still contributes its anatomy and
    its spec, and an exception here would cost the whole design.
    """
    if not image_url:
        return None
    name = image_url.split("?")[0].rsplit("/", 1)[-1]
    if not name or "/" in name or ".." in name:
        return None
    path = next((d / name for d in library_dirs if (d / name).is_file()), None)
    if path is None:
        log.info("inspiration.thumbnail_missing", file=name)
        return None
    try:
        data = path.read_bytes()
    except OSError:
        log.info("inspiration.thumbnail_unreadable", file=name)
        return None

    suffix = path.suffix.lower()
    media = {
        ".webp": "image/webp",
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".gif": "image/gif",
    }.get(suffix)
    if media is None:
        return None
    return _readable(data, media)


# A full-length email screenshot is about 640 by 5000. Vision scales the long
# edge down to roughly 1568 pixels, which turns that into a strip 190 pixels
# wide — a picture of an email in which nothing can be read, costing real
# tokens to convey nothing.
#
# So the top is taken instead, at full width. Everything the moodboard is
# for — the palette, the typography, how much air the design leaves, how the
# photography is treated — is established above the fold. The anatomy
# further down is already in the written description.
MAX_ASPECT = 2.5


def _readable(data: bytes, media_type: str) -> claude.Image:
    """The top of a long screenshot, at a width the model can actually read."""
    try:
        from PIL import Image as Pillow
        from PIL import UnidentifiedImageError

        image = Pillow.open(io.BytesIO(data))
        width, height = image.size
        if height <= width * MAX_ASPECT:
            return claude.Image(data=data, media_type=media_type)

        cropped = image.convert("RGB").crop((0, 0, width, int(width * MAX_ASPECT)))
        buffer = io.BytesIO()
        cropped.save(buffer, format="WEBP", quality=80)
        return claude.Image(data=buffer.getvalue(), media_type="image/webp")
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        log.info("inspiration.thumbnail_not_cropped", error=str(exc))
        return claude.Image(data=data, media_type=media_type)


def gather(
    candidates: list[Candidate],
    brief_text: str,
    library_dirs: Sequence[Path],
    *,
    k: int = DEFAULT_K,
) -> list[Inspiration]:
    """The moodboard: `k` diverse references, each with its spec and picture."""
    out: list[Inspiration] = []
    wanted = tokenise(brief_text)
    for candidate in select(candidates, brief_text, k=k):
        out.append(
            Inspiration(
                slug=candidate.slug,
                name=candidate.name,
                description=candidate.description,
                spec=REFERENCES.get(candidate.slug),
                image=_thumbnail(candidate.image_url, library_dirs),
                relevance=round(jaccard(wanted, candidate.tokens), 3),
            )
        )
    log.info(
        "inspiration.gathered",
        picked=[i.slug for i in out],
        with_spec=sum(1 for i in out if i.spec),
        with_image=sum(1 for i in out if i.image),
    )
    return out
