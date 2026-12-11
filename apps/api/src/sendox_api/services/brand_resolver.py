"""One brand context, resolved once, handed to every agent that writes.

Until now each agent assembled its own. The copywriter composed the brand
context, resolved the locale and ranked the catalogue; the design agent did all
three again, from the same tables, with a different focus string and no
guarantee of the same answer. Two consequences, and the second is the one a
merchant sees:

**They could disagree.** The copy ranked products by the brief; the design
ranked them by the brief plus whatever the copy had cited, and took the top
twelve. A product the copy named could fall outside the design's twelve — so
the email talked about a sheet set and showed a duvet cover, because the agent
placing the pictures was never shown the product the agent writing the words
had chosen. Here the named products are pinned to the front of one list that
both agents read.

**Nobody could see what either was given.** When an email came out wrong there
was no record of what the agents knew — only the prompts, which are long, and
the tables, which have moved on since. `handed_to` writes one line per agent
naming the locale it used, which brand fields it had and where each came from,
and which products in which order. That line is the first thing to read when
an email is wrong, and it is what makes "the agent made it up" separable from
"the agent was never told".

This resolves facts only. Retrieval stays with the copywriter: it needs a
model, it can fail, and a failure there is not the same event as a brand
having no colours.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

import structlog
from sqlalchemy import select
from sqlalchemy.orm import Session

from sendox_api.models import Collection, Product
from sendox_api.services import (
    assets,
    brand_context,
    brand_profile,
    catalogue,
    image_pool,
    locale,
    product_lookup,
)

log = structlog.get_logger(__name__)

# How many products an agent is shown. The prompt has room for about a dozen,
# and the same dozen for both agents is the point of this module.
SHOWN = 12


@dataclass(frozen=True)
class Handover:
    """What one agent was given, in a form a human can read back.

    Deliberately not the prompt. The prompt is the rendering; this is the
    decision — which products, which locale, which brand fields and from
    where — and it is short enough to put in a log line and compare between
    two runs of the same brief.
    """

    agent: str
    tenant: str
    focus: str
    language: str | None
    currency: str | None
    locale_sources: dict[str, str]
    # Brand field -> where its value came from (merchant, analysis, …).
    brand_sources: dict[str, str]
    # Titles in the order the agent sees them. Named first.
    products: list[str]
    named: list[str]
    catalogue_size: int
    # Brand facts that are absent. An agent cannot be blamed for not using a
    # colour it was never given, and a run of empty emails usually traces to
    # here rather than to the model.
    missing: list[str]
    # One line per family: the row shown and the colourways behind it.
    families: list[dict[str, Any]]
    # The shop's own page this email points at, if any.
    collection: str | None
    # Which pictures were offered, which could carry a headline, and what was
    # left out. An email with the wrong photograph in it is usually an email
    # that was never offered the right one.
    pictures: dict[str, Any]

    def as_dict(self) -> dict[str, Any]:
        return {
            "agent": self.agent,
            "tenant": self.tenant,
            "focus": self.focus[:200],
            "language": self.language,
            "currency": self.currency,
            "locale_sources": self.locale_sources,
            "brand_sources": self.brand_sources,
            "products": self.products,
            "named": self.named,
            "catalogue_size": self.catalogue_size,
            "missing": self.missing,
            "families": self.families,
            "collection": self.collection,
            "pictures": self.pictures,
        }


@dataclass(frozen=True)
class Context:
    """The facts about one brand, for one email, as both agents see them."""

    tenant_id: uuid.UUID
    where: locale.Locale
    brand: dict[str, Any]
    # What this email is about, as the caller knows it.
    focus: str
    # Products the copy has already committed to, pinned to the front.
    named: tuple[str, ...]
    products: tuple[Product, ...]
    catalogue_size: int
    # The products grouped as a customer sees them: eight colourways of one
    # sheet set are one entry here and eight rows in `products`.
    families: tuple[catalogue.Family, ...] = ()
    # The shop's own page for what this email is about, where there is one.
    # An email for "all our sheets" should send a customer to the sheets
    # page, not to the first of twelve product links.
    collection: Collection | None = None
    # The brand's pictures, ranked for this email. Both agents get the same
    # ones: the copy should know whether there is a photograph of what it is
    # about, and the design can only place a picture it is offered.
    images: image_pool.Pool = field(default_factory=image_pool.Pool)
    handovers: list[Handover] = field(default_factory=list)

    @property
    def language(self) -> str | None:
        """The language tag to drive matching with, region dropped."""
        return self.where.language_tag

    @property
    def titles(self) -> list[str]:
        return [product.title for product in self.products]

    @property
    def leads(self) -> list[Product]:
        """One row per family: what the agent is offered by default.

        A brief about bed linen used to be handed twelve rows that were one
        sheet set in twelve colours, and the email showed the same pillowcase
        twelve times. The colours are not lost — they are on the family, for a
        design that wants a swatch strip.
        """
        return [family.lead for family in self.families]

    @property
    def titled_like(self) -> dict[str, str]:
        """Lead product title to how its colourways are titled, `{colour}` marked.

        Only where every colourway's title really is the lead's with the
        colour swapped: a pattern that holds for most of them names a product
        that does not exist for the rest.
        """
        out: dict[str, str] = {}
        for family in self.families:
            lead = family.lead
            own = (lead.family_variant or "").strip()
            if len(family.members) < 2 or not own or lead.title.count(own) != 1:
                continue
            pattern = lead.title.replace(own, "{colour}")
            if all(
                pattern.replace("{colour}", (row.family_variant or "").strip()) == row.title
                for row in family.members
            ):
                out[lead.title] = pattern
        return out

    @property
    def colours_of(self) -> dict[str, list[str]]:
        """Lead product title to the colourways available in it."""
        return {family.lead.title: family.colours for family in self.families if family.colours}

    def missing(self) -> list[str]:
        """The brand facts that are not there, named rather than implied."""
        absent = [name for name in _EXPECTED if not self.brand.get("fields", {}).get(name)]
        if not self.where.currency:
            absent.append("currency")
        if not self.where.language:
            absent.append("language")
        if not self.products:
            absent.append("products")
        if not self.images.images:
            absent.append("pictures")
        return absent


# The fields an email is hard to write without, as `brand_context.compose`
# names them. Absence is reported, never filled in: a guessed audience reads
# worse than no audience at all.
_EXPECTED = ("what_you_sell", "audience", "tone")


def resolve(
    session: Session,
    tenant_id: uuid.UUID,
    *,
    focus: str = "",
    named: Sequence[str] = (),
    limit: int = SHOWN,
) -> Context:
    """Everything known about this brand that both agents need.

    `named` are the products the email has already committed to — the titles
    the copy cited. They are pinned to the front rather than left to out-score
    the rest, because a product the copy names and the design cannot see
    produces an email about one thing showing another.
    """
    where = brand_profile.resolve_locale(session, tenant_id)
    brand = brand_context.compose(session, tenant_id)

    everything = list(session.scalars(select(Product).order_by(Product.title)))
    wanted = set(named)
    pinned = [product for product in everything if product.title in wanted]
    rest = product_lookup.most_relevant(
        [product for product in everything if product.title not in wanted],
        focus,
        limit,
        where.language_tag,
    )

    shown = (pinned + rest)[:limit]
    # A family is every colourway the catalogue holds, not only the ones that
    # made it into the dozen shown: "comes in seven colours" was a count of
    # the selection, for a pillowcase the shop sells in seventeen.
    whole: dict[str, list[Product]] = {}
    for product in everything:
        if product.family_key:
            whole.setdefault(product.family_key, []).append(product)
    grouped = [
        catalogue.Family(key=family.key, members=tuple(whole.get(family.key, family.members)))
        for family in catalogue.families(shown)
    ]
    # The collection this email is about, from the brief's own words and from
    # how much of what it shows is inside each one. Nothing, where it is about
    # no collection: a call to action pointing at a page the email is not
    # about reads as a mistake rather than as a choice.
    collections = list(session.scalars(select(Collection)))
    group = catalogue.best_collection(
        collections, focus, language=where.language_tag, products=shown
    )

    pictures = image_pool.rank(
        assets.usable(session, tenant_id),
        focus=focus,
        product_titles=[product.title for product in shown],
        product_ids=[product.shopify_product_id for product in shown if product.shopify_product_id],
        language=where.language_tag,
    )

    return Context(
        tenant_id=tenant_id,
        where=where,
        brand=brand,
        focus=focus,
        named=tuple(named),
        products=tuple(shown),
        catalogue_size=len(everything),
        families=tuple(grouped),
        collection=group,
        images=pictures,
    )


def handed_to(context: Context, agent: str) -> Handover:
    """Record what this agent is about to be given, and log it.

    Called at the point the context becomes a prompt, so the record is of what
    was actually used and not of what was available.
    """
    sources = {
        name: str(value.get("source", ""))
        for name, value in (context.brand.get("fields") or {}).items()
        if isinstance(value, dict)
    }
    handover = Handover(
        agent=agent,
        tenant=str(context.tenant_id),
        focus=context.focus,
        language=context.where.language,
        currency=context.where.currency,
        locale_sources=dict(context.where.sources),
        brand_sources=sources,
        products=context.titles,
        named=list(context.named),
        catalogue_size=context.catalogue_size,
        missing=context.missing(),
        families=[family.as_dict() for family in context.families],
        collection=(context.collection.url if context.collection else None),
        pictures=image_pool.describe(context.images),
    )
    context.handovers.append(handover)
    log.info("context.handed_to", **handover.as_dict())
    return handover
