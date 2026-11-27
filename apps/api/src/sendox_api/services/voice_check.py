"""Does this sound like the brand? (scope M12 FE-2)

The knowledge base already holds the brand's own writing as embeddings. The
score is how close the email sits to it: embed the copy, ask Chroma for its
nearest brand chunks, average the similarities.

**The raw number means nothing on its own, so it is not used on its own.**
A MiniLM cosine between a marketing email and an About page lands somewhere
around 0.3 to 0.6 for almost any pair of texts in the same language, and
picking 0.45 as the pass mark would be inventing a threshold and then
defending it. Instead the brand's own pages are measured against each other
first. That baseline is what "sounding like this brand" is worth in this
embedding space for *this* brand — a company with a tight, consistent voice
scores high against itself, a company whose pages were written by four people
over six years does not — and the email is judged relative to it.

So a brand whose own copy is inconsistent gets a lenient test, which is
correct: there is no single voice there to miss.

**Two reasons it declines to score, and both are reported rather than
defaulted.** An empty knowledge base means nothing to compare against, and a
knowledge base of one chunk has no internal baseline. Returning 0.5 with a
shrug in either case would put a number in front of a merchant that means
"we did not check".

**It is never a blocker.** Being off-voice is a judgement, it is sometimes
deliberate, and no customer is harmed by an email that reads a little flat.
Blocking on a similarity score would mean a cosine distance deciding what a
brand is allowed to say.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

import structlog

from sendox_api.clients import chroma
from sendox_api.config import Settings
from sendox_api.services.findings import Finding, Severity

log = structlog.get_logger(__name__)

# How many neighbours make up a score. Few enough that one unrelated page
# cannot carry it, many enough that one close paraphrase cannot either.
NEIGHBOURS = 5

# How many of the brand's own chunks are sampled to build the baseline. Each
# costs one local embedding query; the model runs on the host, so this is
# milliseconds, but there is no reason to do forty.
BASELINE_SAMPLE = 6

# Below this share of the brand's own internal similarity, the email reads as
# something written by somebody else. Chosen as "noticeably below, not merely
# below": a brand's pages vary against each other, so a small shortfall is
# inside the noise of the baseline itself.
OFF_VOICE_RATIO = 0.80


@dataclass(frozen=True, slots=True)
class VoiceScore:
    """What was measured, including when nothing could be."""

    score: float | None
    baseline: float | None
    ratio: float | None
    neighbours: list[tuple[str, float]]
    note: str = ""

    def as_log(self) -> dict[str, Any]:
        return {
            "score": round(self.score, 3) if self.score is not None else None,
            "baseline": round(self.baseline, 3) if self.baseline is not None else None,
            "ratio": round(self.ratio, 3) if self.ratio is not None else None,
            "neighbours": [
                {"source": source, "similarity": round(similarity, 3)}
                for source, similarity in self.neighbours
            ],
            "note": self.note,
        }


def _similarity(distance: float) -> float:
    """Chroma's cosine distance to the 0-1 similarity the rest of the app uses.

    The same conversion as `retrieval`, deliberately spelled the same way: two
    similarity scales in one product is how a 0.5 in the prompt log stops
    meaning what a 0.5 on the brand screen means.
    """
    return 1.0 - distance / 2.0


def measure(settings: Settings, tenant_id: uuid.UUID, text: str) -> VoiceScore:
    """Score the copy against the brand's own writing, with its own baseline."""
    if not text.strip():
        return VoiceScore(None, None, None, [], "there was no copy to measure")

    try:
        matches = chroma.query(settings, tenant_id, text, top_k=NEIGHBOURS)
    except Exception as exc:  # noqa: BLE001 — the store being down is not fatal here
        log.warning("voice_check.unavailable", tenant=str(tenant_id), error=str(exc))
        return VoiceScore(None, None, None, [], f"the knowledge base could not be read: {exc}")

    if not matches:
        return VoiceScore(
            None,
            None,
            None,
            [],
            "nothing has been indexed from your storefront yet, so there is no "
            "voice to compare against",
        )

    neighbours = [
        (
            str(match.metadata.get("source_url") or match.metadata.get("source") or match.id),
            _similarity(match.distance),
        )
        for match in matches
    ]
    score = sum(similarity for _, similarity in neighbours) / len(neighbours)

    baseline = _baseline(settings, tenant_id, [match.text for match in matches])
    if baseline is None:
        return VoiceScore(
            score,
            None,
            None,
            neighbours,
            "only one page is indexed, so there is no baseline to judge the score "
            "against and the number on its own means little",
        )

    return VoiceScore(score, baseline, score / baseline if baseline else None, neighbours)


def _baseline(settings: Settings, tenant_id: uuid.UUID, samples: list[str]) -> float | None:
    """How similar the brand's own writing is to itself.

    Each sampled chunk is queried against the collection and its own match is
    dropped — a chunk is trivially identical to itself, and leaving that in
    would pin the baseline near 1.0 and make every email look off-voice.
    """
    scores: list[float] = []
    for sample in samples[:BASELINE_SAMPLE]:
        matches = chroma.query(settings, tenant_id, sample, top_k=NEIGHBOURS + 1)
        others = [
            _similarity(match.distance) for match in matches if _similarity(match.distance) < 0.9999
        ][:NEIGHBOURS]
        if others:
            scores.append(sum(others) / len(others))
    if len(scores) < 2:
        return None
    return sum(scores) / len(scores)


def findings_for(voice: VoiceScore) -> list[Finding]:
    """One finding, or none. Never a blocker — see the module docstring."""
    if voice.note:
        return [
            Finding(
                check="voice",
                severity=Severity.NOTE,
                summary="Brand voice could not be scored.",
                detail=voice.note,
            )
        ]
    if voice.ratio is None or voice.ratio >= OFF_VOICE_RATIO:
        return []
    return [
        Finding(
            check="voice",
            severity=Severity.WARNING,
            summary="This reads less like your brand than your own pages do.",
            detail=(
                f"The email sits at {voice.score:.2f} similarity to your closest "
                f"pages, where your pages sit at {voice.baseline:.2f} with each "
                f"other — {(1 - (voice.ratio or 0)) * 100:.0f}% below your own "
                "baseline. Closest: " + ", ".join(source for source, _ in voice.neighbours[:2])
            ),
        )
    ]


def score_of(voice: VoiceScore) -> float:
    """0 to 1 for the confidence calculation.

    An unscoreable voice is 1.0, not 0.0 and not 0.5. The email is not worse
    for the knowledge base being empty, and penalising it would make the
    overall confidence a measure of how much crawling the merchant has done.
    The missing check is reported as its own finding instead.
    """
    if voice.ratio is None:
        return 1.0
    return max(0.0, min(1.0, voice.ratio))
