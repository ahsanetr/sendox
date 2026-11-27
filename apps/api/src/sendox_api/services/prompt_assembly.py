"""Assemble a prompt, within a budget (scope M8 FE-4/5).

This is where a template, the brand context, the retrieved chunks and the
request itself become the exact text a model is sent — and where that text is
cut down when it is too long.

**The budget is a cost decision, not a capacity one.** Claude Sonnet takes
200k tokens; we send a small fraction of that. A prompt three times the size
does not write three times the email, it just costs three times as much and
takes longer, and every extra paragraph is one more thing for the model to
weigh. FR23.19 asks for the trim; this is the number it trims to.

**Trimming drops the worst context first and says so.** When something has to
go it is the lowest-ranked retrieved chunk, never the brand's own rules and
never the request. The brand context and the brief are the floor: if they alone
do not fit, that is an error worth raising rather than a prompt worth sending,
because a silently truncated instruction produces output that looks fine and is
answering a different question.

**Token counts here are estimates, and the constant was measured.** Anthropic's
tokeniser is server-side, and a round-trip to count tokens before every
generation would double the latency to save nothing. The first version divided
by 3.5 on the usual "English is about four characters per token" rule and
under-counted a real prompt by 19% — 1,661 estimated against 2,044 actual —
because these prompts are not prose: they are headings, JSON, bullet lists and
punctuation, all of which tokenise far denser than sentences. Measured on real
generations the ratio is about 2.84 characters per token, so the divisor is
2.8, which over-estimates slightly and approaches the budget from the safe
side. The *real* usage comes back on the response and is logged as fact —
`estimated_tokens` and `input_tokens` sit next to each other in the log
precisely so this constant can be checked against reality rather than trusted.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from sendox_api.services import retrieval
from sendox_api.services.prompts import PromptTemplate
from sendox_api.services.retrieval import RetrievalResult, Retrieved

# Characters per token. Measured against real generations, not assumed — see
# the module docstring for why the prose rule of thumb is wrong here.
CHARS_PER_TOKEN = 2.8

# What one generation may spend on input. Chosen for cost, not capacity: a
# brand context plus a handful of retrieved extracts plus a brief lands around
# 2-4k, so this leaves room for a rich knowledge base without ever approaching
# the model's real limit.
DEFAULT_TOKEN_BUDGET = 12_000


class ContextTooLarge(ValueError):
    """Even the parts that cannot be trimmed do not fit the budget."""


def estimate_tokens(text: str) -> int:
    return int(len(text) / CHARS_PER_TOKEN) + 1


@dataclass
class AssembledPrompt:
    """The exact text to send, plus everything needed to explain it later."""

    template_id: str
    template_version: int
    system: str
    body: str
    retrieval: RetrievalResult
    chunks_used: list[Retrieved] = field(default_factory=list)
    chunks_trimmed: list[Retrieved] = field(default_factory=list)
    estimated_tokens: int = 0
    budget: int = DEFAULT_TOKEN_BUDGET

    @property
    def was_trimmed(self) -> bool:
        return bool(self.chunks_trimmed)

    def as_log(self) -> dict[str, Any]:
        """The assembly decisions, for the prompt log.

        Not the prompt text — that is stored in its own column, because it is
        the thing people actually read when output goes wrong.
        """
        return {
            "template": {"id": self.template_id, "version": self.template_version},
            "estimated_tokens": self.estimated_tokens,
            "budget": self.budget,
            "trimmed": [chunk.as_log() for chunk in self.chunks_trimmed],
            "retrieval": self.retrieval.as_log(),
        }


def assemble(
    template: PromptTemplate,
    *,
    brand_context: str,
    retrieved: RetrievalResult,
    brief: str,
    product_context: str = "",
    audience_context: str = "",
    tokens: str = "",
    schema: str = "",
    budget: int = DEFAULT_TOKEN_BUDGET,
    **extra: str,
) -> AssembledPrompt:
    """Render the template, trimming retrieved context until it fits the budget.

    Everything except `retrieved_context` is fixed: the brand's own rules, the
    brief and the output schema are the job, and a prompt missing part of the
    job is not a cheaper prompt, it is a wrong one.

    `**extra` carries slots this function has no opinion about — the Design
    Agent's `layouts` and `copy`, and whatever the next agent needs. The named
    arguments are the ones the budgeter treats specially; anything else is
    passed through, and a template that declares a slot nobody supplies still
    raises in `render` rather than reaching a model with a brace in it.
    """
    kept = list(retrieved.chunks)
    trimmed: list[Retrieved] = []

    def render(chunks: list[Retrieved]) -> tuple[str, str]:
        view = RetrievalResult(
            query=retrieved.query,
            chunks=chunks,
            considered=retrieved.considered,
            below_threshold=retrieved.below_threshold,
            duplicate_sources=retrieved.duplicate_sources,
            threshold=retrieved.threshold,
            knowledge_base_empty=retrieved.knowledge_base_empty,
        )
        return template.render(
            brand_context=brand_context,
            retrieved_context=retrieval.as_prompt_block(view),
            product_context=product_context,
            audience_context=audience_context,
            brief=brief,
            tokens=tokens,
            schema=schema,
            **extra,
        )

    system, body = render(kept)
    total = estimate_tokens(system) + estimate_tokens(body)

    # Drop the lowest-ranked chunk and re-render, because the "none available"
    # wording changes the size too — recomputing is cheap and guessing is wrong.
    while total > budget and kept:
        trimmed.append(kept.pop())
        system, body = render(kept)
        total = estimate_tokens(system) + estimate_tokens(body)

    if total > budget:
        raise ContextTooLarge(
            f"{template.id} needs ~{total} tokens with no retrieved context at all, "
            f"over the {budget} budget. The brand context or the brief is too long."
        )

    return AssembledPrompt(
        template_id=template.id,
        template_version=template.version,
        system=system,
        body=body,
        retrieval=retrieved,
        chunks_used=kept,
        chunks_trimmed=trimmed,
        estimated_tokens=total,
        budget=budget,
    )
