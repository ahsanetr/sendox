"""Retrieval over a workspace's brand knowledge (scope M8 FE-1/2).

The vector store client already answers "what is nearest". This adds the two
things a RAG pipeline needs on top of nearest-neighbour search, and they are
both about refusing results rather than finding them.

**A similarity floor.** Chroma always returns `n_results` rows, however bad
they are — ask an empty-ish knowledge base for five chunks and you get five
chunks, ranked. Feeding those into a prompt is how an agent ends up citing the
returns policy as evidence of brand voice. Everything below the floor is
dropped, and the fact that it was dropped is recorded, because "retrieved
nothing" and "retrieved nothing useful" are different problems with different
fixes.

**Deduplication by source.** Chunking splits a long About page into several
chunks that are all about the same thing, so the top five can be five slices of
one page while the catalogue goes unrepresented. Results are capped per source
URL so the context reaching the prompt spans the knowledge base.

Cross-encoder re-ranking (FR23.17) is deliberately not here. It is a second
model in the request path for a prototype whose knowledge bases hold hundreds
of chunks, not millions; BUILD-PLAN defers it to R2 and this notes it so the
absence reads as a decision rather than an oversight.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from sendox_api.clients import chroma
from sendox_api.config import Settings

# Cosine similarity, as `chroma.Match.similarity` reports it (1 - distance/2).
# MiniLM puts genuinely related short texts around 0.45-0.75 and unrelated ones
# near 0.2-0.3, so the floor sits between the two. It is deliberately not
# higher: a brand with a thin storefront would retrieve nothing at all, and an
# agent with no context writes worse copy than one with imperfect context.
DEFAULT_THRESHOLD = 0.32

# Asked for, before filtering. The budgeter trims what survives, so over-asking
# here costs a little search time and nothing else.
DEFAULT_TOP_K = 12

# At most this many chunks from any one page or product, so one verbose About
# page cannot crowd out the rest of the knowledge base.
MAX_PER_SOURCE = 2


@dataclass(frozen=True, slots=True)
class Retrieved:
    """One chunk that cleared the floor, with where it came from."""

    id: str
    text: str
    similarity: float
    source: str
    title: str | None = None
    kind: str | None = None

    def as_log(self) -> dict[str, Any]:
        """What goes in the prompt log: identity and score, not the text.

        The text is already in the logged prompt; storing it twice doubles the
        row for no new information.
        """
        return {
            "id": self.id,
            "similarity": round(self.similarity, 4),
            "source": self.source,
            "kind": self.kind,
        }


@dataclass
class RetrievalResult:
    """What came back, and what was thrown away getting there."""

    query: str
    chunks: list[Retrieved] = field(default_factory=list)
    considered: int = 0
    below_threshold: int = 0
    duplicate_sources: int = 0
    threshold: float = DEFAULT_THRESHOLD
    knowledge_base_empty: bool = False

    @property
    def is_empty(self) -> bool:
        return not self.chunks

    def as_log(self) -> dict[str, Any]:
        return {
            "query": self.query,
            "threshold": self.threshold,
            "considered": self.considered,
            "kept": len(self.chunks),
            "below_threshold": self.below_threshold,
            "duplicate_sources": self.duplicate_sources,
            "knowledge_base_empty": self.knowledge_base_empty,
            "chunks": [chunk.as_log() for chunk in self.chunks],
        }


def _source_of(metadata: dict[str, Any]) -> str:
    """The thing a chunk came from, for deduplication and for citation.

    Deliberately does **not** fall back to the `source` key. The chunker writes
    `source: "storefront"` there — a provenance *class*, not an identity — and
    reading it as one made every chunk in the knowledge base look like the same
    document: the per-source cap then collapsed every result to one chunk, and
    the citation shown to the model was the useless word "storefront".
    """
    for key in ("source_url", "url", "product_title", "title"):
        value = metadata.get(key)
        if isinstance(value, str) and value:
            return value
    return "unknown"


def select(
    matches: list[chroma.Match],
    *,
    threshold: float = DEFAULT_THRESHOLD,
    max_per_source: int = MAX_PER_SOURCE,
    query: str = "",
) -> RetrievalResult:
    """Apply the floor and the per-source cap. Pure, so it can be tested alone."""
    result = RetrievalResult(query=query, threshold=threshold, considered=len(matches))
    seen: dict[str, int] = {}

    for match in sorted(matches, key=lambda m: m.similarity, reverse=True):
        if match.similarity < threshold:
            result.below_threshold += 1
            continue
        source = _source_of(match.metadata)
        if seen.get(source, 0) >= max_per_source:
            result.duplicate_sources += 1
            continue
        seen[source] = seen.get(source, 0) + 1
        result.chunks.append(
            Retrieved(
                id=match.id,
                text=match.text,
                similarity=match.similarity,
                source=source,
                title=match.metadata.get("title"),
                kind=match.metadata.get("content_type") or match.metadata.get("kind"),
            )
        )
    return result


async def retrieve(
    settings: Settings,
    tenant_id: uuid.UUID,
    query: str,
    *,
    top_k: int = DEFAULT_TOP_K,
    threshold: float = DEFAULT_THRESHOLD,
) -> RetrievalResult:
    """Embed the request and return the brand chunks worth putting in a prompt."""
    matches = await chroma.aquery(settings, tenant_id, query, top_k=top_k)
    if not matches:
        stats = await chroma.astats(settings, tenant_id)
        return RetrievalResult(
            query=query,
            threshold=threshold,
            knowledge_base_empty=int(stats.get("chunks", 0)) == 0,
        )
    return select(matches, threshold=threshold, query=query)


def as_prompt_block(result: RetrievalResult) -> str:
    """Render retrieved chunks for a prompt, each labelled with its source.

    The source travels with the text so the model can cite it, and so a reader
    of the logged prompt can check a claim without guessing which page it came
    from.
    """
    if result.is_empty:
        reason = (
            "nothing has been indexed from this brand's storefront yet"
            if result.knowledge_base_empty
            else (
                f"nothing in the knowledge base was close enough to this request "
                f"(looked at {result.considered}, best was below the {result.threshold} floor)"
            )
        )
        return (
            "# The brand's own words\n"
            "\n"
            f"None available: {reason}. Write from the brand context above only, "
            "and say in `notes` that you had no storefront copy to draw on."
        )

    lines = [
        "# The brand's own words, retrieved for this request",
        "",
        "These are extracts from the brand's own site and catalogue. Quote facts "
        "from here; cite the source you used.",
        "",
    ]
    for chunk in result.chunks:
        label = chunk.title or chunk.source
        lines += [
            f"## {label}",
            f"_source: {chunk.source} · similarity {chunk.similarity:.2f}_",
            "",
            chunk.text.strip(),
            "",
        ]
    return "\n".join(lines).strip()
