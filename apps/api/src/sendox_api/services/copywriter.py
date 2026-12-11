"""The Copywriting Agent (scope M10, phase 1.7).

It writes one email: three to five subject lines, a preheader, a body in four
parts and a call to action, in the brand's voice. Everything that makes that
possible was built in M6, M7 and M8 — this module is mostly the business of
deciding what to retrieve, and of refusing to trust the answer.

**The retrieval query is not the brief.** Asking the vector store for "write a
campaign about the winter range" retrieves whatever page happens to use the
words "write" and "campaign". The query is built from the *subject* of the
brief plus the brand's own vocabulary, which is what the chunks are actually
about. This is the single biggest quality difference in the pipeline and it is
four lines of code.

**Products are given as facts, not retrieved as text.** Prices and titles come
from the Shopify tables directly. A price that has been through an embedding
and come back as the nearest chunk is a price you cannot trust, and FR23.22
will shortly require checking every claim against exactly this data.

**The output is checked before it is stored.** Not validated — that is M12 —
but the things only we can know are checked here: that the subjects exist and
are short enough, that every personalisation token is one we can fill, that the
CTA URL was not invented. A draft with warnings is still a draft worth seeing;
a draft whose warnings were discarded is a trap.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import structlog
from sqlalchemy import select
from sqlalchemy.orm import Session

from sendox_api.config import Settings
from sendox_api.models import (
    Message,
    MessageChannel,
    MessageStatus,
    Product,
    PromptLog,
    Tenant,
)
from sendox_api.services import (
    brand_context,
    brand_resolver,
    copy_guard,
    figure_guard,
    generation,
    personalisation,
    product_lookup,
    prompt_assembly,
    prompts,
    retrieval,
)

log = structlog.get_logger(__name__)

AGENT = "copywriter"

# How many products reach the prompt as facts. Enough for the agent to pick
# something relevant, few enough that the list does not drown the brand voice.
MAX_PRODUCTS = 12

SUBJECT_MAX_CHARS = 60
PREHEADER_MAX_CHARS = 100
MIN_SUBJECTS = 3


@dataclass
class Brief:
    """What the merchant asked for."""

    goal: str
    channel: MessageChannel = MessageChannel.EMAIL
    product_titles: list[str] = field(default_factory=list)

    def as_prompt_block(self) -> str:
        lines = [f"Write one {self.channel.value} with this goal, in the brand's voice:", ""]
        lines.append(self.goal.strip() or "A general message to the brand's subscribers.")
        if self.product_titles:
            lines += [
                "",
                "These products were found on the shop for this brief, closest match "
                "first. Feature the ones the goal is about; you need not use them all: "
                + ", ".join(self.product_titles),
            ]
        return "\n".join(lines)


def retrieval_query(brief: Brief, context: dict[str, Any]) -> str:
    """What to actually search the knowledge base for.

    The brief says what to *do*; the knowledge base holds what the brand *is*.
    Searching it with the instruction retrieves documents that sound like
    instructions. So the query is the subject matter: the goal, the products
    named, and the brand's own vocabulary where we have it.
    """
    parts = [brief.goal]
    parts.extend(brief.product_titles)
    fields = context.get("fields", {})
    for key in ("what_you_sell", "product_themes", "vocabulary"):
        entry = fields.get(key)
        if not entry:
            continue
        value = entry["value"]
        parts.append(", ".join(map(str, value)) if isinstance(value, list) else str(value))
    return " ".join(part for part in parts if part).strip()[:1000]


def product_block(context: brand_resolver.Context) -> str:
    """The catalogue facts the agent may state, straight from Shopify's data.

    The products are the resolver's, so the design agent is shown the same
    ones in the same order. Choosing them here as well is how the copy came
    to name a product the design had never seen.
    """
    # One row per family, like the design agent sees. The copy naming eight
    # colourways of one sheet set reads as eight products and is one.
    chosen = context.leads or list(context.products)
    if not chosen:
        return (
            "# Products\n\nNone imported. Do not name a product, a price or a "
            "link: there is nothing here to be right about."
        )

    lines = [
        "# Products, from the store's own catalogue",
        "",
        "These are facts. Prices and titles must be used exactly as written here, or not at all.",
        "",
    ]
    for product in chosen:
        price = f"{product.price:.2f} {product.currency or ''}".strip() if product.price else "—"
        if product.on_sale and product.compare_at_price:
            # The one place a reduction was ever recorded was a sentence glued
            # to the description. It is a figure now, so the saving can be
            # stated exactly or not at all.
            was = f"{product.compare_at_price:.2f} {product.currency or ''}".strip()
            saving = product.saving
            price = f"{price} (was {was}" + (f", {round(saving * 100)}% off)" if saving else ")")
        lines.append(
            f"- **{product.title}** · {price}"
            + (f" · {product.product_type}" if product.product_type else "")
        )
        if product.description:
            lines.append(f"  {product.description[:400].strip()}")
        if product.handle:
            lines.append(f"  Link: {product.handle}")
    if context.catalogue_size > len(chosen):
        lines += ["", f"({len(chosen)} of {context.catalogue_size} products shown.)"]

    colours = context.colours_of
    stated = [
        f"- **{title}** comes in {len(names)} colours: {', '.join(names)}"
        for title, names in colours.items()
        if len(names) > 1
    ]
    if stated:
        lines += ["", "These are facts too, and may be stated:", *stated]
    lines += [
        "",
        "State no other count of colours, products or styles. The list above is a "
        "selection from the catalogue, and counting it counts the selection.",
    ]

    if context.collection and context.collection.url:
        lines += [
            "",
            f"The shop groups these on its own **{context.collection.title}** page "
            f"({context.collection.product_count} products). "
            "A call to action for the whole group belongs there; its address is resolved "
            "at render, so name it rather than writing a URL.",
        ]
    return "\n".join(lines)


def audience_block(session: Session) -> str:
    """Who this is going to, in aggregate. No personal data reaches the prompt.

    The agent needs to know whether it is writing to repeat buyers or to a list
    that has never ordered. It does not need anybody's name or address, and
    sending those to a third-party model to write one subject line would be a
    poor trade.
    """
    from sendox_api.models import ConsentState, Contact

    total = session.scalar(select(Contact.id).limit(1))
    if total is None:
        return (
            "# Audience\n\nNo contacts imported yet. Write for a first-time "
            "reader who does not know this brand."
        )

    contacts = list(session.scalars(select(Contact)))
    subscribed = sum(1 for c in contacts if c.email_consent == ConsentState.SUBSCRIBED)
    buyers = sum(1 for c in contacts if c.orders_count > 0)
    repeat = sum(1 for c in contacts if c.orders_count > 1)
    return "\n".join(
        [
            "# Audience",
            "",
            f"- {len(contacts)} contacts, {subscribed} of whom may be emailed",
            f"- {buyers} have bought at least once; {repeat} have bought more than once",
            "",
            "Aggregates only — no individual's data is sent to the model.",
        ]
    )


# ----------------------------------------------------------------- the pipeline


async def open_draft(
    settings: Settings,
    session: Session,
    tenant_id: uuid.UUID,
    brief: Brief,
    *,
    requested_by: uuid.UUID | None = None,
) -> Message:
    """A draft that is a brief and nothing else yet. No model is asked.

    The email's words are written by the pass that designs it — subject
    lines, preheader and every line in the body, by one hand, stating one
    offer. A draft written first by a separate call was a second voice: its
    subject line could advertise what the email then did not show, and its
    body, which nobody was ever sent, was claim-checked beside the email
    that was. So the draft is opened here and written when it is built.

    The products the brief is about are still looked up on the shop now,
    because the design needs them in the catalogue before it starts.
    """
    context = brand_resolver.resolve(
        session, tenant_id, focus=brief.goal, named=brief.product_titles, limit=MAX_PRODUCTS
    )
    looked_up = await product_lookup.ensure_for_brief(
        session, tenant_id, brief.goal, context.language, context.where.currency
    )
    # What the merchant named and what the brief was found to be about: the
    # design is shown these first.
    named = list(dict.fromkeys([*brief.product_titles, *(looked_up or [])[:6]]))
    message = Message(
        tenant_id=tenant_id,
        channel=brief.channel,
        status=MessageStatus.DRAFT,
        goal=brief.goal,
        subject_variants=[],
        preheader="",
        body={},
        cta={},
        tokens_used=[],
        sources=named,
        notes="",
        warnings=[],
        created_by=requested_by,
    )
    session.add(message)
    session.flush()
    log.info("copywriter.opened", tenant=str(tenant_id), message=str(message.id))
    return message


async def write(
    settings: Settings,
    session: Session,
    tenant_id: uuid.UUID,
    brief: Brief,
    *,
    requested_by: uuid.UUID | None = None,
    existing_log: PromptLog | None = None,
    into: Message | None = None,
) -> Message:
    """Retrieve, assemble, generate, check, store. Raises on failure.

    `into` is a draft opened without words (`open_draft`) whose email could
    not be designed: the fixed layouts need copy to lay out, so it is
    written into that draft instead of a second one being made.

    Raising rather than storing a broken draft is deliberate: the Celery task
    above this retries, and a `failed` row that looks like an email is worse
    than no row.
    """
    # The products the brief is about, looked up on the shop before anything
    # is written. Without this the agent can only be right about whichever
    # sixty products the shop happened to list first.
    context = brand_resolver.resolve(
        session, tenant_id, focus=brief.goal, named=brief.product_titles, limit=MAX_PRODUCTS
    )
    looked_up = await product_lookup.ensure_for_brief(
        session, tenant_id, brief.goal, context.language, context.where.currency
    )
    if looked_up:
        brief.product_titles = list(dict.fromkeys([*brief.product_titles, *looked_up[:6]]))
        # The catalogue just changed, so what the agent should be shown has too.
        context = brand_resolver.resolve(
            session, tenant_id, focus=brief.goal, named=brief.product_titles, limit=MAX_PRODUCTS
        )
    brand_resolver.handed_to(context, AGENT)

    query = retrieval_query(brief, context.brand)
    retrieved = await retrieval.retrieve(settings, tenant_id, query)

    tenant = session.get(Tenant, tenant_id)
    # The same evidence the claim checker will read this draft against, so a
    # figure with no source is refused here rather than questioned there.
    guard = figure_guard.Guard(session, tenant_id, brief.goal)
    assembled = prompt_assembly.assemble(
        prompts.get("email.copy"),
        brand_context=brand_context.as_prompt_block(context.brand),
        retrieved=retrieved,
        brief=brief.as_prompt_block() + "\n\n" + guard.rule(),
        product_context=product_block(context),
        audience_context=audience_block(session),
        tokens=personalisation.as_prompt_block(),
        schema=prompts.EMAIL_COPY_SCHEMA,
    )

    row, text = await generation.run(
        settings,
        session,
        tenant_id,
        agent=AGENT,
        assembled=assembled,
        requested_by=requested_by,
        existing_log=existing_log,
        readable=parse_response,
    )

    parsed = parse_response(text)
    removed = _without_unsourced_figures(parsed, guard)
    unfinished = _finished(parsed)
    warnings = check(parsed, known=known_sources(session))
    if unfinished:
        warnings.append(
            f"Took out {len(unfinished)} unfinished piece(s) the draft left for somebody "
            "to fill in: " + "; ".join(unfinished[:4])
        )
        log.info("copywriter.unfinished_removed", tenant=str(tenant_id), removed=unfinished[:8])
    if removed:
        warnings.append(
            f"Left out {len(removed)} figure(s) the draft stated with no source: "
            + "; ".join(removed[:4])
        )
        log.info("copywriter.figures_removed", tenant=str(tenant_id), removed=removed[:8])

    if into is not None:
        into.subject_variants = parsed["subject_variants"]
        into.preheader = parsed["preheader"]
        into.body, into.cta = parsed["body"], parsed["cta"]
        into.tokens_used, into.sources = parsed["tokens_used"], parsed["sources"]
        into.notes, into.warnings = parsed["notes"], warnings
        into.prompt_log_id, into.model = row.id, row.model
        into.generated_at = datetime.now(UTC)
        session.flush()
        return into

    message = Message(
        tenant_id=tenant_id,
        channel=brief.channel,
        status=MessageStatus.DRAFT,
        goal=brief.goal,
        subject_variants=parsed["subject_variants"],
        preheader=parsed["preheader"],
        body=parsed["body"],
        cta=parsed["cta"],
        tokens_used=parsed["tokens_used"],
        sources=parsed["sources"],
        notes=parsed["notes"],
        warnings=warnings,
        prompt_log_id=row.id,
        created_by=requested_by,
        model=row.model,
        generated_at=datetime.now(UTC),
    )
    session.add(message)
    session.flush()

    log.info(
        "copywriter.wrote",
        tenant=str(tenant_id),
        brand=tenant.name if tenant else None,
        subjects=len(message.subject_variants),
        retrieved=len(retrieved.chunks),
        trimmed=len(assembled.chunks_trimmed),
        warnings=len(warnings),
    )
    return message


def _finished(parsed: dict[str, Any]) -> list[str]:
    """Make the draft's copy finished, and refuse a draft that cannot be.

    A subject line with a gap in it is dropped when another is left; if every
    one had a gap they are kept with the gap cut out, and if that leaves
    nothing the draft is not stored.
    """
    removed: list[str] = []
    subjects = [copy_guard.mend(str(s)) for s in parsed.get("subject_variants") or []]
    whole = [s for s in subjects if not copy_guard.problems(s)]
    if len(whole) < len(subjects):
        removed += [gap for s in subjects for gap in copy_guard.problems(s)]
        subjects = whole or [
            cleaned for cleaned in (copy_guard.clean(s)[0] for s in subjects) if cleaned
        ]
    if parsed.get("subject_variants") is not None:
        parsed["subject_variants"] = subjects
    for key in ("preheader", "body", "cta"):
        if key in parsed:
            parsed[key], found = copy_guard.clean_within(parsed[key])
            removed += found
    if parsed.get("subject_variants") == [] and removed:
        raise copy_guard.UnfinishedCopy("every subject line the draft offered was unfinished")
    copy_guard.insist(
        {key: parsed.get(key) for key in ("subject_variants", "preheader", "body", "cta")},
        "the draft",
    )
    return list(dict.fromkeys(removed))


def _without_unsourced_figures(parsed: dict[str, Any], guard: figure_guard.Guard) -> list[str]:
    """Take sentences stating an unsourced figure out of a parsed draft.

    A subject line is one sentence, so one with such a figure is dropped —
    unless every variant has one, in which case they are kept and the checker
    asks the merchant: an email with no subject is not an improvement.
    """
    removed: list[str] = []
    # First, the merchant's own offer put back wherever another figure was
    # written over it. A subject line advertising the catalogue's deepest
    # markdown instead of the sale the merchant announced is not unsourced,
    # it is wrong — and mending it keeps the line, where removing it could
    # leave none.
    for key in ("subject_variants", "preheader", "body", "cta"):
        if parsed.get(key):
            parsed[key] = figure_guard.restate_within(parsed[key], guard)
    subjects = [str(s) for s in parsed.get("subject_variants") or []]
    honest = [s for s in subjects if not guard.unsourced(s)]
    if honest and len(honest) < len(subjects):
        removed += [q for s in subjects for q in guard.unsourced(s)]
        parsed["subject_variants"] = honest
    cleaned, found = guard.clean(str(parsed.get("preheader") or ""))
    if found:
        parsed["preheader"], removed = cleaned, removed + found
    body = parsed.get("body")
    if isinstance(body, dict):
        for part, value in list(body.items()):
            if isinstance(value, str):
                cleaned, found = guard.clean(value)
                if found:
                    body[part], removed = cleaned, removed + found
    return list(dict.fromkeys(removed))


def parse_response(text: str) -> dict[str, Any]:
    """Pull the JSON out of the reply and normalise it to a known shape.

    Normalising here rather than at every reader means a model that returns a
    string where a list was asked for produces one warning, not a crash three
    screens away.
    """
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.split("```")[1]
        if cleaned.startswith("json"):
            cleaned = cleaned[4:]
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start == -1 or end == -1:
        raise ValueError(f"no JSON object in the reply: {text[:200]}")
    raw: dict[str, Any] = json.loads(cleaned[start : end + 1])

    def as_list(value: Any) -> list[str]:
        if isinstance(value, list):
            return [str(item).strip() for item in value if str(item).strip()]
        if isinstance(value, str) and value.strip():
            return [value.strip()]
        return []

    raw_body = raw.get("body")
    body: dict[str, Any] = raw_body if isinstance(raw_body, dict) else {}
    raw_cta = raw.get("cta")
    cta: dict[str, Any] = raw_cta if isinstance(raw_cta, dict) else {}

    return {
        "subject_variants": as_list(raw.get("subject_variants"))[:5],
        "preheader": str(raw.get("preheader") or "").strip(),
        "body": {
            part: str(body.get(part) or "").strip() for part in ("hook", "value", "proof", "close")
        },
        "cta": {
            "label": str(cta.get("label") or "").strip(),
            "url": (str(cta["url"]).strip() if cta.get("url") else None),
        },
        "tokens_used": as_list(raw.get("tokens_used")),
        "sources": as_list(raw.get("sources")),
        "notes": str(raw.get("notes") or "").strip(),
    }


def known_sources(session: Session) -> set[str]:
    """Everything the agent is allowed to cite: products, and crawled pages.

    Both halves matter. The first version passed product titles only, so an
    email that correctly cited the About page — which is exactly where brand
    voice comes from — was flagged as citing something that does not exist. A
    warning that fires on correct behaviour trains people to ignore warnings.
    """
    from sendox_api.models import BrandPage

    sources: set[str] = {product.title for product in session.scalars(select(Product))}
    for page in session.scalars(select(BrandPage)):
        sources.add(page.url)
        if page.title:
            sources.add(page.title)
    return sources


def check(parsed: dict[str, Any], *, known: set[str]) -> list[str]:
    """What only we can know about our own output. Not validation — M12 is that.

    Every check here is one the model cannot do for itself: how many subject
    lines there are, which tokens this system can fill, whether a product it
    named exists in the catalogue it was given.
    """
    warnings: list[str] = []

    subjects = parsed["subject_variants"]
    if len(subjects) < MIN_SUBJECTS:
        warnings.append(f"only {len(subjects)} subject line(s); FR9.1 asks for {MIN_SUBJECTS} to 5")
    for subject in subjects:
        if len(subject) > SUBJECT_MAX_CHARS:
            warnings.append(f"subject over {SUBJECT_MAX_CHARS} chars, will truncate: {subject!r}")
    if len({s.lower() for s in subjects}) < len(subjects):
        warnings.append("two subject lines are identical")

    if len(parsed["preheader"]) > PREHEADER_MAX_CHARS:
        warnings.append(f"preheader over {PREHEADER_MAX_CHARS} chars")

    if not parsed["body"].get("hook"):
        warnings.append("no hook: the email opens with nothing")
    if not parsed["cta"].get("label"):
        warnings.append("no call to action")

    # Tokens: the agent's own list is a claim; the copy is the fact.
    everything = " ".join(
        [*subjects, parsed["preheader"], *parsed["body"].values(), parsed["cta"].get("label") or ""]
    )
    warnings.extend(personalisation.problems_in(everything))

    # A source naming a product we do not have is the exact failure mode M12
    # exists to catch. Flag it now; blocking on it is 1.9's job.
    unknown = [source for source in parsed["sources"] if source not in known]
    if unknown:
        warnings.append(
            "cites sources not found in the catalogue or crawl: " + ", ".join(unknown[:3])
        )

    return warnings
