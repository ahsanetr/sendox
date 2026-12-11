"""The Design Agent (scope M11, phase 1.8).

It turns a written message into an email: picks the layout, fills the product
blocks from Shopify, applies the brand's styling, compiles MJML to HTML, writes
the plain-text alternative, and checks the result against the handful of things
that actually break in real inboxes.

**The model chooses the shape, not the markup.** It would be possible to ask it
for MJML directly, and it would mostly work, which is the problem: "mostly"
means a malformed layout reaching an inbox, and nothing downstream could tell a
deliberate design from a hallucinated tag. So the model returns a layout id and
a list of product titles — a choice between three known-good shapes — and the
markup is built by code that is tested. The agent's judgement is applied where
judgement helps and withheld where it only adds risk.

**There is always a layout.** A missing API key, a timeout, a model that names
a fourth layout — none of those may leave a message unrenderable, because the
rule that would have chosen the layout is two lines long and reads the same
copy. `fallback_layout` is not error handling; it is the default behaviour that
the agent improves on when it is available. The stored render records which one
decided.

**Products come from the catalogue, by title, after the fact.** The agent names
titles; this module looks them up. A product block built from the model's own
recollection of a price is the exact failure M12 exists to catch, and the
cheapest way not to need catching is not to do it.

**Plain text is written, not stripped.** Converting the HTML back to text
produces the shape of a table with the words in it. The copy already exists in
four named parts, so the text alternative is built from those, which is the
version a screen reader and a spam filter both want (FE-6).
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import tempfile
import uuid
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import structlog
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from sendox_api.clients import claude, mjml
from sendox_api.config import Settings
from sendox_api.db import global_session
from sendox_api.models import (
    EmailRender,
    EmailReview,
    LayoutChoiceSource,
    Message,
    Product,
    PromptLog,
    ShopifyStore,
)
from sendox_api.services import (
    asset_store,
    assets,
    brand_context,
    brand_profile,
    brand_resolver,
    copy_guard,
    email_layouts,
    email_styling,
    generation,
    personalisation,
    prompt_assembly,
    prompts,
    retrieval,
    templates,
)
from sendox_api.services import locale as locale_reader
from sendox_api.services.email_layouts import Copy, EmailLayout, ProductBlock

log = structlog.get_logger(__name__)

AGENT = "designer"

# Gmail clips a message body past roughly 102KB and hides the rest behind "View
# entire message" — which hides the unsubscribe link, and an unsubscribe link
# nobody can reach is the kind of thing regulators ask about.
GMAIL_CLIP_BYTES = 102_000

# How many products the agent gets to choose between. The same cap as the
# copywriter's, for the same reason: enough to be relevant, few enough not to
# become the whole prompt.
MAX_PRODUCTS = 12


@dataclass(frozen=True, slots=True)
class LayoutChoice:
    layout: EmailLayout
    product_titles: list[str]
    reason: str
    confidence: str
    chosen_by: LayoutChoiceSource


# ------------------------------------------------------------- the copy to use


def copy_for(message: Message, *, brand_name: str) -> Copy:
    """The message's copy with personalisation resolved to fallbacks.

    Resolving here, before anything is escaped or compiled, is what keeps the
    escaping honest: a fallback containing `&` is escaped along with the rest
    of the sentence instead of being injected into finished markup. The send
    pipeline will resolve per recipient from the same message through the same
    path — there is one way to fill a token in this codebase and this is it.
    """
    values = personalisation.values_for(None, brand_name)
    body = message.body or {}
    cta = message.cta or {}
    return Copy(
        subject=personalisation.render(
            message.subject_variants[0] if message.subject_variants else "", values
        ),
        preheader=personalisation.render(message.preheader or "", values),
        hook=personalisation.render(str(body.get("hook") or ""), values),
        value=personalisation.render(str(body.get("value") or ""), values),
        proof=personalisation.render(str(body.get("proof") or ""), values),
        close=personalisation.render(str(body.get("close") or ""), values),
        cta_label=personalisation.render(str(cta.get("label") or ""), values),
        cta_url=str(cta.get("url")) if cta.get("url") else None,
    )


def copy_as_prompt_block(copy: Copy, message: Message) -> str:
    """The written email, for the agent deciding what shape it should take."""
    lines = [
        f"Goal the merchant gave: {message.goal or '(none stated)'}",
        "",
        f"Subject: {copy.subject}",
        f"Preheader: {copy.preheader}",
        "",
        f"Hook: {copy.hook}",
        f"Value: {copy.value}",
        f"Proof: {copy.proof or '(none — the context did not support one)'}",
        f"Close: {copy.close}",
        f"Call to action: {copy.cta_label or '(none)'}",
    ]
    if message.sources:
        lines += ["", "The copy says its facts came from: " + ", ".join(message.sources)]
    return "\n".join(lines)


# ------------------------------------------------------------- product lookup


def _focus(message: Message) -> str:
    """What this email is about, for choosing which products to show.

    The goal, and everything the copy says it drew on — which includes the
    titles of the products it named, so those are always on the list.
    """
    return " ".join(
        [message.goal or "", *(message.sources or []), *(message.subject_variants or [])]
    )


def catalogue_block(context: brand_resolver.Context, *, offers: bool = True) -> str:
    """The products the agent may put in blocks, with what a block needs.

    Image presence is stated. A product with no image is a poor choice for a
    layout built around one, and the agent cannot see that unless it is told.

    The list is the resolver's, which is the same list the copy was written
    from and has the products the copy named at the front. A design can only
    place a product it is shown, so a list that leaves out the product the
    copy names produces an email about it with no picture of it.
    """
    # One row per family. Eight colourways of one sheet set were eight
    # entries here, and a product grid built from them showed the same
    # pillowcase eight times.
    products = context.leads or list(context.products)
    total = context.catalogue_size
    if not products:
        return (
            "# Catalogue\n\nEmpty. No products have been imported, so choose a "
            "layout with no product blocks and return an empty product list."
        )

    colours = context.colours_of
    money = context.where.currency
    lines = ["# Catalogue", "", "Use these titles exactly as written.", ""]
    for product in products:
        price = _price_of(product, money)
        image = "has an image" if product.image_url else "**no image**"
        notes = [product.title, price, image]
        if offers and product.on_sale and product.compare_at_price:
            # Stated so a design can choose a layout that has somewhere to put
            # it. The figure itself is resolved at render, never written here.
            notes.append("**reduced** — was " + _amount(product.compare_at_price, product, money))
        available = colours.get(product.title) or []
        if len(available) > 1:
            notes.append(f"{len(available)} colours: {', '.join(available)}")
        lines.append("- " + " · ".join(notes))
        titled = context.titled_like.get(product.title)
        if titled:
            # Each colourway is a row of its own in the shop, so a design
            # that is about the colours can show them as cards.
            lines.append(
                f"  Each colour is a product of its own, titled `{titled}`: name one "
                "that way to show that colour as a card."
            )
    if total > len(products):
        lines += ["", f"({len(products)} of {total} products shown.)"]
    lines += [
        "",
        "How many colours a product comes in is stated above where it is known, counted "
        "over the whole catalogue. State no other count of colours, products or styles: "
        "what is listed here is a selection, and counting it counts the selection.",
    ]
    if context.collection and context.collection.url:
        lines += [
            "",
            f"This email is about the shop's own **{context.collection.title}** page, "
            f"which holds {context.collection.product_count} products. A call to action for "
            "the whole group belongs there rather than on one product: put "
            '`"url": "collection"` in that button\'s props and the address is resolved for '
            "you. Never write the address yourself.",
        ]
    return "\n".join(lines)


def _amount(value: float, product: Product, fallback: str | None = None) -> str:
    return locale_reader.money(value, product.currency or fallback)


def _price_of(product: Product, fallback: str | None = None) -> str:
    """A price, written the way the brand's own market writes it.

    Two things used to be wrong with this. The public catalogue feed carries
    no currency, so a price rendered as a bare "345.00" — a number with no
    idea what it is; `fallback` is the brand's own, which is a fact about the
    shop and not about the row. And the format was ours rather than theirs:
    "280.00 NOK" beside copy that said "280 kr" is what the design critic
    complained about three rounds running, and it was right.
    """
    if product.price is None:
        return "price not set"
    return locale_reader.money(product.price, product.currency or fallback)


def blocks_for(session: Session, titles: list[str], limit: int) -> tuple[list[ProductBlock], str]:
    """Look the chosen titles up in the catalogue, in the order given.

    Returns the blocks and a note about anything that could not be found, which
    becomes a warning rather than an exception: an email showing two of the
    three products the agent asked for is still a sendable email, and one that
    refuses to render is not.
    """
    if limit == 0 or not titles:
        return [], ""

    store_domain = session.scalar(select(ShopifyStore.shop_domain).limit(1))
    wanted = titles[:limit]
    found: list[ProductBlock] = []
    missing: list[str] = []
    for title in wanted:
        product = session.scalars(select(Product).where(Product.title == title)).first()
        if product is None:
            missing.append(title)
            continue
        found.append(
            ProductBlock(
                title=product.title,
                price=_price_of(product),
                url=_storefront_url(product, store_domain),
                image_url=product.image_url,
                description=(product.description or "")[:160].strip(),
            )
        )
    note = (
        "the layout asked for products not in the catalogue: " + ", ".join(missing[:3])
        if missing
        else ""
    )
    return found, note


def _storefront_url(product: Product, store_domain: str | None) -> str | None:
    """Where a product block links to.

    Built from the connected store's domain and the product handle, because
    that is the only URL we hold that is certain to resolve. Shopify's import
    does not keep a canonical URL per product, and inventing one from a guessed
    domain produces links that 404 in a real send — worse than no link, because
    a missing link is visible in review and a wrong one is not.
    """
    if not store_domain or not product.handle:
        return None
    return f"https://{store_domain}/products/{product.handle}"


def cta_destination(
    copy: Copy, products: list[ProductBlock], store_domain: str | None
) -> tuple[str | None, str]:
    """Where the button goes, and where that destination came from.

    Found by the first real run against a seeded catalogue: the copywriter's
    schema allows a null CTA URL, and it returns null whenever the brand
    context contains no link to a collection — which is most of the time,
    because the crawler stores page text rather than a site map of
    destinations. The result was an email whose main button was not a button.

    Nothing here invents a URL. A product block's URL is built from the
    connected store's domain and the product's own handle, and the storefront
    root is the shop's domain with nothing appended; both are facts we hold and
    neither can 404. What is deliberately *not* done is guessing a collection
    path like `/collections/winter` from the copy — that is the "broken link
    that looks fine in the preview pane" case, and it is worse than no link.

    The source is returned rather than swallowed, because a merchant should be
    able to see that we chose the destination and correct it.
    """
    chosen = email_layouts.safe_url(copy.cta_url)
    if chosen:
        return chosen, "copy"
    for product in products:
        if product.url:
            return product.url, "product"
    if store_domain:
        return f"https://{store_domain}", "storefront"
    return None, "none"


# --------------------------------------------------------------- the selection


def named_products(message: Message) -> list[str]:
    """The products the copy says it used, as opposed to the pages it cited.

    `sources` mixes the two: a product title and a crawled page URL are both
    things the copywriter took facts from. Only the titles can go in a product
    block, and the URLs are what distinguishes them.
    """
    return [source for source in (message.sources or []) if not source.startswith("http")]


def fallback_layout(message: Message, product_count: int) -> LayoutChoice:
    """The rule the agent is competing with: how many products does the copy use?

    It is deliberately simple and deliberately readable, because it is what
    runs whenever the model does not. The copy's own `sources` list is the
    signal — the agent that wrote the email already said which products it was
    talking about, and that is better evidence than anything inferred from the
    prose.
    """
    named = named_products(message)
    if product_count == 0 or not named:
        layout = email_layouts.ANNOUNCEMENT
        reason = (
            "no products were available to show"
            if product_count == 0
            else "the copy does not build to a specific product"
        )
    elif len(named) == 1:
        layout = email_layouts.SINGLE_PRODUCT
        reason = f"the copy is about one product, {named[0]}"
    else:
        layout = email_layouts.PRODUCT_SHOWCASE
        reason = f"the copy names {len(named)} products, so the reader is choosing between them"
    return LayoutChoice(
        layout=layout,
        product_titles=named[: layout.product_slots],
        reason=reason,
        confidence="",
        chosen_by=LayoutChoiceSource.RULE,
    )


def parse_choice(text: str) -> dict[str, Any]:
    """Pull the layout decision out of the reply, normalised.

    Same shape of defence as the copywriter's parser: a model that returns a
    string where a list was asked for produces one usable answer, not a crash.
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

    products = raw.get("products")
    if isinstance(products, str):
        products = [products]
    confidence = str(raw.get("confidence") or "").strip().lower()
    # The library entry this email resembles, when the model found one.
    # It was asked for and then dropped here, so the match the agent made was
    # never visible to anybody — the whole point of showing it the library.
    # `null` is a real answer: a forced match is worse than none.
    reference = raw.get("reference")
    reference = str(reference).strip() if isinstance(reference, str) else ""

    return {
        "layout": str(raw.get("layout") or "").strip(),
        "products": [str(item).strip() for item in (products or []) if str(item).strip()],
        "reason": str(raw.get("reason") or "").strip(),
        "reference": reference,
        "confidence": confidence if confidence in ("high", "medium", "low") else "",
    }


def _library_block(settings: Settings) -> str:
    """The campaign library, or nothing if it cannot be read."""
    try:
        with global_session(settings) as session:
            return templates.as_prompt_block(session)
    except Exception as exc:  # noqa: BLE001 - a shape chosen blind beats no email
        log.warning("designer.library_unavailable", error=str(exc))
        return ""


async def choose_layout(
    settings: Settings,
    session: Session,
    tenant_id: uuid.UUID,
    message: Message,
    copy: Copy,
    *,
    product_count: int,
    requested_by: uuid.UUID | None = None,
) -> tuple[LayoutChoice, PromptLog | None]:
    """Ask the agent which shape this copy wants (FE-2), or apply the rule.

    The prompt goes through `generation.run` like every other, so a layout
    choice is as inspectable as the copy was. There is no retrieval: the
    decision is about the copy and the catalogue, both of which are in front of
    it as facts, and searching the brand's knowledge base for "what shape
    should this be" would return pages about parkas.
    """
    if not claude.is_configured(settings):
        return fallback_layout(message, product_count), None

    # The same context the copy was written from, with the products the copy
    # named pinned to the front, so the two agents cannot be looking at
    # different catalogues.
    context = brand_resolver.resolve(
        session,
        tenant_id,
        focus=_focus(message),
        named=named_products(message),
        limit=MAX_PRODUCTS,
    )
    brand_resolver.handed_to(context, AGENT)

    assembled = prompt_assembly.assemble(
        prompts.get("email.layout"),
        brand_context="",
        retrieved=retrieval.RetrievalResult(query=""),
        brief="",
        # The library is global, so it reads on whatever session we have —
        # `email_templates` carries no tenant policy. Failing to read it must
        # not stop a render: a layout chosen without the library is the
        # behaviour this had before the library existed, which is worse but
        # not broken.
        library=_library_block(settings),
        layouts=email_layouts.as_prompt_block(),
        product_context=catalogue_block(context),
        copy=copy_as_prompt_block(copy, message),
        schema=prompts.EMAIL_LAYOUT_SCHEMA,
    )

    try:
        row, text = await generation.run(
            settings,
            session,
            tenant_id,
            agent=AGENT,
            assembled=assembled,
            requested_by=requested_by,
        )
    except generation.GenerationUnavailable as exc:
        # The attempt is logged. Rendering continues, because a merchant whose
        # model is down still needs to see their email.
        log.warning("designer.unavailable", tenant=str(tenant_id), error=str(exc))
        return fallback_layout(message, product_count), None

    try:
        parsed = parse_choice(text)
        layout = email_layouts.get(parsed["layout"])
    except (ValueError, KeyError) as exc:
        log.warning("designer.unusable_choice", tenant=str(tenant_id), error=str(exc))
        choice = fallback_layout(message, product_count)
        return choice, row

    return (
        LayoutChoice(
            layout=layout,
            product_titles=parsed["products"][: layout.product_slots],
            # Carried in the reason rather than a new column: the block
            # system replaces this path shortly, and a migration for a field
            # about to move is churn. It makes the match visible today.
            reason=(
                f"{parsed['reason']} (after {parsed['reference']})"
                if parsed.get("reference")
                else parsed["reason"]
            ),
            confidence=parsed["confidence"],
            chosen_by=LayoutChoiceSource.AGENT,
        ),
        row,
    )


# ------------------------------------------------------------------ plain text


def plain_text(copy: Copy, products: list[ProductBlock], *, brand_name: str) -> str:
    """The text/plain alternative, built from the copy (FE-6).

    Not a de-tagged copy of the HTML. The parts are already separate, so the
    text version can have the structure a text version should have — a subject
    line, paragraphs, the products as a list, and the CTA as a URL on its own
    line, because a text reader cannot click a button.
    """
    lines = [copy.subject, "", *copy.paragraphs]
    if products:
        lines.append("")
        for product in products:
            lines.append(f"* {product.title} — {product.price}")
            if product.url:
                lines.append(f"  {product.url}")
    if copy.cta_label.strip():
        url = email_layouts.safe_url(copy.cta_url)
        lines += ["", copy.cta_label if url is None else f"{copy.cta_label}: {url}"]
    lines += ["", "—", brand_name, f"Unsubscribe: {email_layouts.UNSUBSCRIBE_PLACEHOLDER}"]
    return "\n".join(lines).strip() + "\n"


# ---------------------------------------------------------------- the checking


def check(
    *,
    html: str,
    text: str,
    mjml_errors: list[dict[str, Any]],
    copy: Copy,
    products: list[ProductBlock],
    styling: email_styling.Styling,
    layout: EmailLayout,
    lookup_note: str,
    cta_source: str = "copy",
) -> list[str]:
    """What is wrong with this email, in the terms inboxes care about.

    Every check here corresponds to something that actually goes wrong in Gmail
    or Apple Mail, and none of them is a style opinion. The deliberate omission
    is a spam-word score: that is M12's job, it needs the brand's own voice to
    judge against, and a second half-version of it here would disagree with the
    real one.
    """
    warnings: list[str] = []

    for error in mjml_errors:
        tag = error.get("tagName") or "?"
        warnings.append(
            f"MJML rejected <{tag}> on line {error.get('line')}: {error.get('message')}"
        )

    size = len(html.encode("utf-8"))
    if size > GMAIL_CLIP_BYTES:
        warnings.append(
            f"{size // 1000}KB of HTML; Gmail clips past {GMAIL_CLIP_BYTES // 1000}KB and "
            "would hide the footer, including the unsubscribe link"
        )

    if email_layouts.UNSUBSCRIBE_PLACEHOLDER not in html:
        warnings.append("no unsubscribe link in the HTML; this layout is not sendable")
    if email_layouts.UNSUBSCRIBE_PLACEHOLDER not in text:
        warnings.append("no unsubscribe line in the plain-text version")

    if not copy.preheader.strip():
        warnings.append("no preheader, so the inbox will show the first line of the body instead")

    if copy.cta_label.strip():
        if cta_source == "none":
            warnings.append(
                f"the call to action {copy.cta_label!r} has nowhere to go — no link in the "
                "copy and no connected store — so it is rendered as text, not a button"
            )
        elif cta_source != "copy":
            where = "the first product" if cta_source == "product" else "your storefront"
            warnings.append(
                f"the copy gave no link, so {copy.cta_label!r} points at {where} "
                f"({copy.cta_url}). Check that is where you meant to send people."
            )

    if layout.product_slots and not products:
        warnings.append(
            f"the {layout.id} layout has {layout.product_slots} product block(s) and none "
            "were filled, so it falls back to the announcement shape"
        )
    without_images = [product.title for product in products if not product.image_url]
    if without_images:
        warnings.append("no image on " + ", ".join(without_images[:3]))
    if lookup_note:
        warnings.append(lookup_note)

    warnings.extend(styling.warnings)

    # A token that survived into the markup means the resolution step was
    # skipped for that part — the reader would see the literal braces.
    leaked = personalisation.used_in(html)
    if leaked:
        warnings.append("unresolved personalisation token in the HTML: " + ", ".join(leaked[:3]))

    return warnings


# ------------------------------------------------------------------- rendering


# ----------------------------------------------------- the composed path

# The layout id recorded for an email that was designed rather than chosen.
# It is not a layout and there is no such file; the shape lives in
# `design_plan`, which is the thing worth reading.
COMPOSED = "composed"


def _composed_warnings(result: Any, text: str) -> list[str]:
    """What is wrong with a composed email, in the terms inboxes care about.

    A shorter list than `check()`, because most of that function is about a
    fixed layout honouring its own contract — how many product slots it
    filled, whether the CTA it was given reached the button it owns. A
    composed email has no such contract: the design is the contract, and it
    was validated before anything rendered.
    """
    warnings: list[str] = list(result.errors)
    if result.too_big:
        warnings.append(
            f"{result.bytes // 1000}KB of HTML; Gmail clips past "
            f"{GMAIL_CLIP_BYTES // 1000}KB and would hide the unsubscribe link"
        )
    if email_layouts.UNSUBSCRIBE_PLACEHOLDER not in result.html:
        warnings.append("no unsubscribe link in the HTML; this email is not sendable")
    if email_layouts.UNSUBSCRIBE_PLACEHOLDER not in text:
        warnings.append("no unsubscribe line in the plain-text version")
    return warnings


def _catalogue_for_composer(
    session: Session, tenant_id: uuid.UUID, brief: str = ""
) -> tuple[dict[str, str], dict[str, Any]]:
    """Titles to ids for the design, and ids to products for the render.

    The split is the rule the whole design system rests on: the agent names a
    product by its title and never sees a price, and the price, the URL and
    the photograph are resolved here from what the sync last wrote.

    Pictures are not here. They come from the asset pool, which holds every
    photograph the brand has rather than the one square card image a product
    row carries.

    `brief` is what the merchant asked for. When it states an offer, that is
    the offer the email shows, and the catalogue's own crossed-out prices
    are left off the cards: "30 % på alt" over a card that says 64 % off is
    two offers, and only one of them is the merchant's.
    """
    from sendox_api.services import figure_guard

    own_offer = bool(figure_guard.stated_percents(brief))
    from sendox_api.design import composer, derive

    # A former price is shown only in an email that is about an offer, and
    # then only where the offer is the catalogue's own. A calm newsletter
    # shows what a thing costs today.
    shows_was = composer.about_an_offer(brief) and not own_offer
    from sendox_api.design import renderer as block_renderer

    titles: dict[str, str] = {}
    resolved: dict[str, Any] = {}
    rows = list(session.scalars(select(Product).order_by(Product.title)))
    kit = derive.load(session, tenant_id)
    money = brand_profile.resolve_locale(session, tenant_id).currency
    # Family to its rows, so a card can offer the colours of the thing it
    # shows. Built once over the whole catalogue rather than per product.
    siblings: dict[str, list[Product]] = {}
    for row in rows:
        if row.family_key:
            siblings.setdefault(row.family_key, []).append(row)

    for product in rows:
        key = product.shopify_product_id
        if not key:
            continue
        titles[product.title] = key
        swatches, colour_names = _swatches_for(
            product, siblings.get(product.family_key or "", []), kit
        )
        resolved[key] = block_renderer.Product(
            title=product.title,
            url=product.handle or "",
            image_url=product.image_url,
            price=_price_of(product, money),
            # What it used to cost, as a figure the block strikes through. The
            # slot has existed since the block library was written and nothing
            # has ever filled it, so no sale price this system rendered has
            # ever looked like one.
            compare_at=(
                _amount(product.compare_at_price, product, money)
                if product.on_sale and product.compare_at_price and shows_was
                else ""
            ),
            swatches=swatches,
            colour_names=colour_names,
            family=product.family_key or "",
            own_colour=(product.family_variant or "") if product.family_key else "",
        )
    return titles, resolved


def _swatches_for(
    product: Product, family: list[Product], kit: Any
) -> tuple[list[tuple[str, str]], list[str]]:
    """The colourways of this product: the dots to draw, and all their names.

    A dot is drawn only for a colour somebody is sure of — one the merchant
    stated, or one read off that colourway's own photograph with enough
    confidence. A photograph of a made bed answered "Sky" with brown, and a
    dot in the wrong colour tells a customer something false about what they
    are buying. The names are returned whatever happens, so the strip can say
    what the colours are called instead of rendering empty.

    The brand kit's `swatch_map` still wins where it has an entry: it is the
    one place a merchant could already write a colour down.
    """
    dots: list[tuple[str, str]] = []
    names: list[str] = []
    for row in family or [product]:
        name = (row.family_variant or "").strip()
        if not name or name in names:
            continue
        names.append(name)
        stated = kit.swatch(name) if hasattr(kit, "swatch") else None
        hex_value = stated or (row.swatch_hex if row.swatch_trusted else None)
        if not hex_value:
            continue
        pair = (hex_value, row.handle or product.handle or "")
        if pair not in dots:
            dots.append(pair)
    # Every dot somebody is sure of. The card counts the colourways it has no
    # dot for after them, so three dots beside five names is "three and two
    # more", not five colours of which three exist.
    return dots, names


def available_block(kit: Any, resolved: dict[str, Any], titles: dict[str, str]) -> str:
    """What this brand has that an email can use, said once and plainly.

    A design can only use what it knows is there. Bosant sells its sheets in
    seventeen colours and publishes a rating from thousands of customers, and
    an email for it showed neither, because nothing told the designer either
    existed. Everything here is a fact already held about the brand — the
    list says that it exists and which block shows it, never the figure
    itself where the figure is drawn at render.
    """
    lines = ["# Available for this brand", ""]
    coloured = [
        title
        for title, key in titles.items()
        if len(getattr(resolved.get(key), "colour_names", []) or []) > 1
    ]
    if coloured:
        most = max(len(resolved[titles[title]].colour_names) for title in coloured)
        lines.append(
            f"- **Colours.** {len(coloured)} products come in several colours (up to {most}). "
            "A product card shows them under the product as colour dots by itself; a "
            "`swatch_strip` makes one product's colours a section of their own. Worth "
            "using when colour is part of the choice."
        )
    else:
        lines.append("- **Colours.** No product here comes in more than one colour.")
    rating = getattr(kit, "rating", None)
    if rating is not None:
        whose = f"for {rating.subject}" if rating.subject else "for the shop as a whole"
        lines.append(
            f"- **A published rating** {whose}, with its review count, read from the shop's "
            "own site. The `rating_row` block shows it as proof, drawing both figures "
            "itself: never type a score or a number of reviews anywhere."
        )
    else:
        lines.append(
            "- **No published rating** has been read for this shop: state no score, no "
            "star count and no number of reviews."
        )
    usps = [usp.lead for usp in getattr(kit, "usps", []) if usp.lead]
    if usps:
        lines.append(
            "- **Reassurances the shop states** (delivery, returns, certifications): "
            + "; ".join(usps[:6])
            + ". The `usp_row` and `icon_usp_row` blocks show them."
        )
    lines.append(
        '- **Photographs** by kind are counted under "What there is to show": scenes '
        "for a hero or a lifestyle band, close-ups as supporting pictures."
    )
    return "\n".join(lines)


def even_grids(spec: Any, session: Session, resolved: dict[str, Any]) -> list[str]:
    """No card left on a row of its own. Returns what was done.

    A grid is two across, so it holds an even number; three is one row of
    three. A group one short of even is completed with another product of
    the same kind from the catalogue — same type, or failing that the same
    shop collection — that the email does not already show and that has a
    photograph. Where the catalogue has none, a last card left over from
    the group above it is left out: five is four and a gap, and four is a
    grid. One product under a heading of its own stays: that is a choice.
    """
    from sendox_api.design.spec import ProductRef
    from sendox_api.models.contact import Collection

    notes: list[str] = []
    shown = {ref.product_id for section in spec.sections for ref in _refs(section)}
    rows: dict[str, Product] | None = None
    collections: list[Collection] | None = None

    def another_like(ids: list[str]) -> str | None:
        nonlocal rows, collections
        if rows is None:
            rows = {row.shopify_product_id: row for row in session.scalars(select(Product))}
            collections = list(session.scalars(select(Collection)))
        mine = [rows[i] for i in ids if i in rows]
        types = {row.product_type for row in mine if row.product_type}
        families = {row.family_key for row in mine if row.family_key}
        together = [
            set(group.product_ids or [])
            for group in collections or []
            if any(i in (group.product_ids or []) for i in ids)
        ]

        def of_a_type(row: Product) -> bool:
            return bool(types) and row.product_type in types

        def in_a_collection(row: Product) -> bool:
            return any(row.shopify_product_id in group for group in together)

        # Cards that are the colours of one thing are completed with another
        # of its colours; anything else with another product.
        counted: dict[str, int] = {}
        for row in mine:
            if row.family_key:
                counted[row.family_key] = counted.get(row.family_key, 0) + 1
        colours = {key for key, count in counted.items() if count > 1}
        for key, row in sorted(rows.items(), key=lambda item: item[1].title):
            if key in shown or key not in resolved or not row.image_url:
                continue
            if row.family_key in colours:
                return key

        for same in (of_a_type, in_a_collection):
            for key, row in sorted(rows.items(), key=lambda item: item[1].title):
                if key in shown or key not in resolved or not row.image_url:
                    continue
                # Another colour of something already shown is not another product.
                if row.family_key and row.family_key in families:
                    continue
                if same(row):
                    return key
        return None

    for section in spec.sections:
        if section.block != "grouped_product_grid":
            continue
        sizes = [len(group.products) for group in section.groups if group.products]
        if sizes and all(size % 3 == 0 for size in sizes):
            # Rows of three all the way down: one card size, nothing left over.
            continue
        alone: list[Any] = []
        for index, group in enumerate(section.groups):
            count = len(group.products)
            if count % 2 == 0:
                continue
            found = another_like([ref.product_id for ref in group.products])
            if found is not None:
                group.products.append(ProductRef(product_id=found))
                shown.add(found)
                notes.append("completed a row of products with one more of the same kind")
            elif count > 1:
                # Three or five with nothing to complete them: two or four.
                # Every row of a grid holds cards of one size.
                shown.discard(group.products.pop().product_id)
                notes.append("left out the last product of a group so its rows are even")
            elif index and not group.heading.strip():
                # The fifth of five: the tail of the group above it, with
                # nothing to stand beside. Four is a grid.
                alone.append(group)
                shown.discard(group.products[0].product_id)
                notes.append("left out the last product of a grid so no card stands alone")
        if alone:
            section.groups = [group for group in section.groups if group not in alone]
    return notes


def fine_print_last(spec: Any) -> list[str]:
    """An offer's conditions go at the end: after the last ask, above the footer.

    Under the hero they sit between the offer and the products it is for,
    eleven-point grey type where the email should be gathering pace.
    """
    small = [section for section in spec.sections if section.block == "fine_print"]
    if not small:
        return []
    rest = [section for section in spec.sections if section.block != "fine_print"]
    at = next(
        (index for index in range(len(rest) - 1, -1, -1) if rest[index].block == "footer"),
        len(rest),
    )
    placed = rest[:at] + small + rest[at:]
    if [id(section) for section in placed] == [id(section) for section in spec.sections]:
        return []
    spec.sections = placed
    return ["moved the offer's conditions to the end of the email, above the footer"]


def heroes_know_their_photographs(spec: Any, pool: list[Any]) -> None:
    """Give a hero what was seen in its photograph, so it is cropped around it."""
    from sendox_api.design import framing
    from sendox_api.design.spec import PhotoMarks

    for section in spec.sections:
        if section.block != "hero_overlay":
            continue
        row = _pool_asset(pool, str(section.photo or "")) or _pool_asset(
            pool, str(section.image_url or "")
        )
        marks = framing.marks_from(getattr(row, "meta", None)) if row is not None else None
        width, height = int(getattr(row, "width", 0) or 0), int(getattr(row, "height", 0) or 0)
        if marks is None or not width or not height:
            continue
        section.photo_marks = PhotoMarks(
            ratio=round(height / width, 4),
            focus=list(marks.focus or []),
            heads=list(marks.heads or []),
        )


# How many of a brand's latest emails a hero photograph is remembered for.
RECENT_EMAILS = 6


def led_recently(session: Session, pool: list[Any]) -> list[Any]:
    """The pool's pictures that led one of this brand's recent emails."""
    from sendox_api.models import EmailRender

    led: list[Any] = []
    specs = session.scalars(
        select(EmailRender.spec).order_by(EmailRender.rendered_at.desc()).limit(RECENT_EMAILS)
    )
    for stored in specs:
        sections = (stored or {}).get("sections") or []
        hero = next((one for one in sections[:4] if one.get("block") == "hero_overlay"), None)
        if hero is None:
            continue
        row = _pool_asset(pool, str(hero.get("photo") or "")) or _pool_asset(
            pool, str(hero.get("image_url") or "")
        )
        if row is not None and row not in led:
            led.append(row)
    return led


def _refs(section: Any) -> list[Any]:
    from sendox_api.design import renderer as block_renderer

    return list(block_renderer.refs(section))


# Blocks that set type over a photograph. Anywhere else an image is just an
# image and its brightness is the designer's business.
OVERLAY_BLOCKS = ("hero_overlay",)


def _pool_asset(pool: list[Any], url: str) -> Any:
    """The pool row for this image, matched the way a CDN serves it.

    An exact match on the URL was not enough and this is why the check never
    fired on the email that needed it: the design names a picture, the
    renderer resolves it, and the address that comes back can carry a size or
    a version — `?width=600&v=177…` — while the pool stored the one it
    measured. Same photograph, different string, and the lookup silently
    returned nothing.
    """
    if not url:
        return None
    exact = next((row for row in pool if row.url == url), None)
    if exact is not None:
        return exact
    bare = url.split("?", 1)[0]
    return next((row for row in pool if (row.url or "").split("?", 1)[0] == bare), None)


async def make_heroes_readable(
    settings: Settings, session: Session, spec: Any, pool: list[Any], kit: Any = None
) -> list[str]:
    """Make sure the words on every photograph can actually be read.

    Returns what was done, for the render's warnings. The contrast between
    the type and the third of the picture it sits on is a WCAG ratio, not a
    judgement: it is computed, and if it fails the words are moved, and if
    moving them is not enough the picture is darkened behind them, and if
    that still fails it is reported rather than rendered and hoped over.

    This replaces asking "is this photograph bright?" — which was a question
    about the whole image and the best third of it, and passed a hero whose
    white headline sat on a pale cream wall. The design critic scored that
    email 15 of 16.
    """
    from sendox_api.design import legibility

    origin = settings.tracking_origin.rstrip("/")
    text_colour = getattr(getattr(kit, "colors", None), "on_primary", "#ffffff") or "#ffffff"
    notes: list[str] = []
    unreadable: list[Any] = []

    for section in spec.sections:
        if section.block not in OVERLAY_BLOCKS:
            continue
        current = getattr(section, "image_url", "")
        if current and not getattr(section, "photo", ""):
            section.photo = current
        asset = _pool_asset(pool, current)
        if asset is None:
            # Nothing measured, so nothing can be said about it. Reported,
            # because an unmeasured hero is exactly where this used to pass.
            if current:
                notes.append(
                    f"the {section.block} photograph is not one we have measured, "
                    "so its type could not be checked for contrast"
                )
            continue

        area = str(getattr(section, "align", "bottom") or "bottom")
        here = legibility.read(asset, area, text_colour)
        if here.readable:
            continue

        # 1. Move the words, which costs nothing and changes no pixel.
        elsewhere = legibility.best_place(asset, text_colour)
        if elsewhere.readable and elsewhere.area != area:
            section.align = elsewhere.area
            notes.append(
                f"moved the {section.block} wording to the {elsewhere.area} of the "
                f"photograph, where it reads at {elsewhere.contrast:.1f}:1"
            )
            continue

        # 2. Darken behind them.
        darker = await assets.darkened_url(settings, session, asset, origin, area)
        if not darker:
            unreadable.append(section)
            notes.append(
                f"the type on the {section.block} photograph read at only "
                f"{here.contrast:.1f}:1 and the picture could not be darkened, so the "
                "words were set under the photograph instead of over it"
            )
            continue
        section.image_url = darker

        # 3. Check the copy we just made, rather than assuming it worked.
        shaded = _pool_asset(pool, darker) or await _measure_now(settings, darker)
        after = legibility.read(shaded, area, text_colour) if shaded else None
        if after is not None and not after.readable:
            unreadable.append(section)
            notes.append(
                f"the {section.block} photograph was darkened and its type still "
                f"read at only {after.contrast:.1f}:1, so the words were set under "
                "the photograph instead of over it"
            )
        log.info(
            "designer.hero_darkened",
            block=section.block,
            before=round(here.contrast, 2),
            after=round(after.contrast, 2) if after else None,
            area=area,
        )

    _words_off_the_photograph(spec, unreadable)
    return notes


def _words_off_the_photograph(spec: Any, heroes: list[Any]) -> None:
    """A hero whose words cannot be read becomes a photograph and a headline.

    Moving the words did not help and darkening did not help or could not be
    done. What is left is white type on a pale picture, which was reported in
    a warning and sent anyway — the one outcome nobody wanted. The picture is
    kept whole and the message is set beneath it on the page, where it reads
    whatever the photograph looks like. A brand whose photography is all
    bright rooms gets an email that opens with a bright room and a headline,
    which is what its own emails do.
    """
    if not heroes:
        return
    from sendox_api.design.spec import HeroText, LifestyleImage

    out: list[Any] = []
    for section in spec.sections:
        if not any(section is hero for hero in heroes):
            out.append(section)
            continue
        out.append(LifestyleImage(image_url=section.image_url, alt=section.headline[:160]))
        out.append(
            HeroText(
                eyebrow=section.eyebrow,
                headline=section.headline,
                body=section.body,
                button=section.button,
                surface="page",
            )
        )
    spec.sections = out


def hero_contrast(spec: Any, pool: list[Any], kit: Any = None) -> list[tuple[str, float]]:
    """The computed contrast behind each hero's type, for the critic to read.

    `make_heroes_readable` has already moved or darkened whatever failed, so
    these are the numbers of the email as rendered. A hero whose photograph we
    never measured is left out rather than reported as zero: the rubric needs
    a number it can trust, and "unmeasured" is not a low score.
    """
    from sendox_api.design import legibility

    colour = getattr(getattr(kit, "colors", None), "on_primary", "#ffffff") or "#ffffff"
    found: list[tuple[str, float]] = []
    for section in getattr(spec, "sections", None) or []:
        art = getattr(section, "art", None)
        if art is not None and art.url:
            # A drawn hero was measured when it was drawn, against what is
            # actually behind each line.
            found.append((section.block, float(art.contrast)))
            continue
        if section.block not in OVERLAY_BLOCKS:
            continue
        asset = _pool_asset(pool, getattr(section, "image_url", ""))
        if asset is None:
            continue
        area = str(getattr(section, "align", "bottom") or "bottom")
        found.append((section.block, legibility.read(asset, area, colour).contrast))
    return found


async def _measure_now(settings: Settings, url: str) -> Any:
    """Measure one image we just made, so the re-check is a measurement.

    The darkened copy is ours and seconds old, so it is not in the pool and
    never will be. Without this the second half of "darken, then check" would
    be an assumption.
    """
    import httpx

    from sendox_api.models import BrandAsset

    try:
        async with httpx.AsyncClient(
            timeout=assets.REQUEST_TIMEOUT,
            follow_redirects=True,
            headers={"User-Agent": assets.USER_AGENT},
        ) as client:
            data = await assets.fetch(client, url)
    except (httpx.HTTPError, OSError) as exc:
        log.info("designer.darkened_not_measured", url=url, error=str(exc)[:160])
        return None
    measured = assets.measure(data) if data else None
    if measured is None:
        return None
    return BrandAsset(
        url=url,
        sha256=measured.sha256,
        luminance=measured.luminance,
        luminance_top=measured.luminance_top,
        luminance_middle=measured.luminance_middle,
        luminance_bottom=measured.luminance_bottom,
        text_color=measured.text_color,
        safe_text_area=measured.safe_text_area,
    )


def _shot_bytes(taken: list[Any]) -> list[bytes]:
    """The photographs themselves. Read off a thread: this is a few megabytes
    from disk and the loop is holding an event loop open."""
    return [Path(shot.path).read_bytes() for shot in taken]


HERO_BLOCKS = ("hero_overlay", "hero_text")


async def _draw_heroes(settings: Settings, tenant_id: uuid.UUID, spec: Any, kit: Any) -> list[str]:
    """Draw the email's hero as a composed picture, where a browser is to hand.

    The first hero only: an email has one. Returns what was done. Where there
    is no browser in this process — the worker that builds the first view has
    none — nothing is drawn and the hero stays as markup until the QA worker,
    which has one, draws it.
    """
    from sendox_api.design import hero_art, shots

    origin = settings.tracking_origin.rstrip("/")
    if spec is None:
        return []
    hero = next((s_ for s_ in spec.sections[:4] if s_.block in HERO_BLOCKS), None)
    if hero is None or (hero.art is not None and hero.art.url):
        return []
    cannot = shots.available(settings) or assets.servable(settings, origin)
    if cannot:
        return await _undrawn_hero(spec, hero)
    try:
        drawn = await asyncio.to_thread(hero_art.draw, settings, hero, kit)
    except (RuntimeError, OSError, ValueError) as exc:
        log.info("designer.hero_not_drawn", error=str(exc)[:200])
        return [
            f"the hero could not be drawn as a picture ({str(exc)[:80]}), so it is set in type",
            *await _undrawn_hero(spec, hero),
        ]
    url = assets.store_derived(
        settings,
        tenant_id,
        hero_art.name_for(drawn.data, drawn.content_type),
        drawn.data,
        origin,
        content_type=drawn.content_type,
    )
    hero.art = drawn.art.model_copy(update={"url": url})
    log.info(
        "designer.hero_drawn",
        layout=drawn.art.layout,
        contrast=drawn.art.contrast,
        smallest_on_phone=drawn.art.smallest_on_phone,
        bytes=len(drawn.data),
    )
    return [f"drew the hero as a composed picture ({drawn.art.layout})"]


# How wide a photograph has to be to carry a hero.
HERO_PHOTO_WIDTH = 900


def _hero_takes_a_photograph(spec: Any, pool: list[Any]) -> list[str]:
    """A hero set in type becomes one over a photograph, when the brand has one.

    The first thing in an email should be a picture of the brand's world
    with the message on it. A hero of type on a tinted card is what is left
    when there is no photograph to use — and is not a choice to make when
    there is. The best scene for this email that it is not already showing
    is put behind the words; the drawing step then shades it, tries the
    other end of it, or sets the words beside it, as it would for any hero.
    """
    from sendox_api.design.spec import HeroOverlay

    at = next(
        (i for i, s_ in enumerate(spec.sections[:4]) if s_.block in HERO_BLOCKS),
        None,
    )
    if at is None or spec.sections[at].block != "hero_text":
        return []
    showing = {
        str(getattr(s_, "photo", "") or getattr(s_, "image_url", "") or "") for s_ in spec.sections
    }
    scene = next(
        (
            row
            for row in pool
            if assets.shot_of(row) == "scene"
            and int(getattr(row, "width", 0) or 0) >= HERO_PHOTO_WIDTH
            and getattr(row, "orientation", "") in ("landscape", "square")
            and row.url not in showing
        ),
        None,
    )
    if scene is None:
        return []
    typed = spec.sections[at]
    spec.sections[at] = HeroOverlay(
        image_url=scene.url,
        eyebrow=typed.eyebrow,
        headline=typed.headline,
        body=typed.body,
        button=typed.button,
        badge=typed.badge,
    )
    log.info("designer.hero_given_a_photograph", picture=getattr(scene, "name", "")[:60])
    return [
        "the hero was set in type though the brand has a photograph for it, so it was given one"
    ]


async def _undrawn_hero(spec: Any, hero: Any) -> list[str]:
    """A hero left as markup still may not set its words on a busy photograph.

    A drawn hero is shaded until what is behind every line is calm. One that
    could not be drawn has no shade of its own, so the third of the
    photograph its words sit in is measured directly, and if that is stripes
    or leaves the words are set under the picture instead of over it.
    """
    import httpx

    from sendox_api.design import hero_art

    if hero.block != "hero_overlay":
        return []
    photo = str(getattr(hero, "photo", "") or hero.image_url or "")
    try:
        async with httpx.AsyncClient(
            timeout=assets.REQUEST_TIMEOUT,
            follow_redirects=True,
            headers={"User-Agent": assets.USER_AGENT},
        ) as client:
            data = await assets.fetch(client, photo)
        busy = hero_art.busy_third(data, str(hero.align or "bottom")) if data else 0.0
    except (httpx.HTTPError, OSError, ValueError) as exc:
        log.info("designer.hero_not_measured", error=str(exc)[:160])
        return []
    if busy <= hero_art.MAX_BUSY_BARE:
        return []
    _words_off_the_photograph(spec, [hero])
    log.info("designer.hero_words_moved", busy=busy)
    return [
        "the hero's words would have sat on a busy part of its photograph "
        f"(it varies {busy}:1 there), so they are set under the picture instead"
    ]


def _nearest_reference(settings: Settings, spec: Any) -> tuple[Any, str]:
    """The approved design this email most resembles, as a picture, and its name."""
    from sendox_api.design import composer, inspiration
    from sendox_api.design import plan as plan_module
    from sendox_api.design.references import REFERENCES

    mine = [section.block for section in spec.sections]
    with global_session(settings) as library:
        pictures = {row.slug: row.image_url for row in templates.catalogue(library)}
    ranked = sorted(
        REFERENCES.items(),
        key=lambda item: plan_module.similarity(mine, [s_.block for s_ in item[1].sections]),
        reverse=True,
    )
    for slug, _ in ranked:
        picture = inspiration._thumbnail(pictures.get(slug), composer.thumbnail_dirs(settings))
        if picture is not None:
            return picture, slug
    return None, ""


def _keep_shots(
    settings: Settings, tenant_id: uuid.UUID, row: EmailRender, one: Any
) -> list[dict[str, Any]]:
    """Put this round's photographs where they can be looked at.

    They are written to a temporary directory on whichever worker took them,
    which is nobody's idea of viewable: the reviewing worker is a different
    process on a different machine from the API. Stored like every other
    derived image — tenant-prefixed, so a workspace purge is still a prefix
    delete — and the row keeps the URL instead of a path that will not exist
    in ten minutes.

    A failure to store one loses the picture and keeps the score. The
    measurements and the findings are the review; the photographs are the
    evidence for them, and evidence that could not be filed is not a reason
    to throw away the verdict.
    """
    kept: list[dict[str, Any]] = []
    for shot in one.shots:
        stored = shot.as_dict()
        try:
            data = Path(shot.path).read_bytes()
            # The name has to survive two things the first version did not.
            # Locally only the basename is kept — the serving route matches a
            # filename and a key with slashes in it is a traversal away from
            # being a file server — so `reviews/<render>/round-1-600.png`
            # became `round-1-600.png`, and every render's first desktop shot
            # overwrote the one before it. And the route's pattern did not
            # match that name at all, so what survived was not served either.
            # The workspace is in the *name*, not only in the key. With a
            # bucket the key is tenant-prefixed and that is enough; with no
            # bucket `asset_store` writes the basename into one flat
            # directory, so the prefix disappears and two workspaces' keys
            # resolve to one file. A test asking for another workspace's
            # screenshot got a 200.
            name = f"review-{tenant_id.hex[:12]}-{row.id.hex[:12]}-r{one.number}-{shot.width}.png"
            key = asset_store.asset_key(tenant_id, name)
            asset_store.put(settings, key, data, content_type="image/png")
            # The key is the truth; the URL is a route on this API, which is
            # what serves these. Not a bucket URL: a photograph of an
            # unapproved email, with its prices and an offer that has not run
            # yet, is the workspace's business and nobody else's, and a public
            # object URL is a credential anybody can forward. Not a URL built
            # from `tracking_origin` either — that names whichever host this
            # process calls itself, which on a laptop pointed at the deployed
            # API is a file that host has never seen.
            stored["key"] = key
            stored["url"] = f"/workspaces/{tenant_id}/review-shots/{name}"
            if not asset_store.configured(settings):
                # No bucket here, so `put` wrote it to this machine. Say
                # where: the route reads it back the same way either way, and
                # a tool running outside the API can use the path directly.
                stored["file"] = str(Path(settings.assets_dir) / name)
        except (OSError, ValueError) as exc:
            stored["url"] = ""
            stored["not_stored"] = str(exc)[:120]
        stored.pop("path", None)
        kept.append(stored)
    return kept


def _store_rounds(
    settings: Settings,
    session: Session,
    tenant_id: uuid.UUID,
    row: EmailRender,
    rounds: list[Any],
) -> None:
    """A row per round, because the sequence is the evidence."""
    for one in rounds:
        session.add(
            EmailReview(
                tenant_id=tenant_id,
                render_id=row.id,
                message_id=row.message_id,
                round=one.number,
                scores=one.scores,
                total=one.total,
                passed=one.passed,
                findings=one.stored_findings(),
                shots=_keep_shots(settings, tenant_id, row, one),
                repairs=one.repairs,
                note=one.note,
                prompt_log_id=getattr(one, "prompt_log_id", None),
            )
        )
    session.flush()


async def review_render(
    settings: Settings,
    session: Session,
    tenant_id: uuid.UUID,
    render_id: uuid.UUID,
    *,
    requested_by: uuid.UUID | None = None,
) -> list[Any]:
    """Look at a built email, in two layers, and repair what is found.

    Runs on its own queue because it holds a browser open: on the shared
    queue four of these at once would starve every send and sync behind them.

    **First, by measurement** (`design/checks.py`). The email is photographed
    at 600 and 375 pixels and everything a browser can call a defect is
    found and, where a repair cannot make it worse, repaired in the design:
    a picture that did not show, a button on two lines, faint type, a hole,
    an email too long for a phone. It is then measured again, so "fixed"
    means a second measurement did not find it.

    **Then, one look** (`design/review.py`). The creative model sees the
    repaired email beside the nearest approved design, scores it, and returns
    a list of fixes — drop a band, swap a photograph, recompose the hero,
    change a step of spacing or type, rewrite a line that repeats — which are
    made here, by code. There is no redesign: the pass that designed the
    email is not asked again.

    A second look happens only when the first did not pass and something was
    changed because of it. Nothing passes while an issue either layer
    flagged is neither fixed nor explained.
    """
    from sendox_api.design import checks, derive, review, shots
    from sendox_api.design import renderer as block_renderer
    from sendox_api.design.spec import EmailSpec
    from sendox_api.services import figure_guard

    row = session.get(EmailRender, render_id)
    if row is None:
        raise RuntimeError("the render disappeared before it could be looked at")
    message = session.get(Message, row.message_id)
    if message is None:
        raise RuntimeError("the draft disappeared before its render could be looked at")

    rounds: list[Any] = []
    where = Path(tempfile.mkdtemp(prefix="sendox-review-"))
    text_as_built = row.text

    reason = shots.available(settings)
    stored = EmailSpec.model_validate(row.spec) if row.spec else None
    if reason or stored is None:
        unseen = review.Round(number=1)
        unseen.note = f"not looked at: {reason or 'this email was not designed from blocks'}"
        _store_rounds(settings, session, tenant_id, row, [unseen])
        return [unseen]
    spec: EmailSpec = stored

    # Everything a repair needs, rebuilt from what is stored.
    kit = derive.load(session, tenant_id)
    _, resolved = _catalogue_for_composer(session, tenant_id, message.goal or "")
    context = brand_resolver.resolve(
        session,
        tenant_id,
        focus=_focus(message),
        named=named_products(message),
        limit=MAX_PRODUCTS,
    )
    pool = context.images.rows
    guard = figure_guard.Guard(session, tenant_id, message.goal or "")
    reference, reference_name = _nearest_reference(settings, spec)

    State = tuple[str, str, str, dict[str, Any]]

    def state_now() -> State:
        return (row.html, row.mjml, row.text, spec.model_dump(mode="json"))

    async def rebuilt() -> bool:
        """The email again, from the design as it now stands. False if it will not build."""
        _finish(spec)
        await _pictures_made_ours(settings, tenant_id, spec, kit, pool=pool, resolved=resolved)
        await _draw_heroes(settings, tenant_id, spec, kit)
        _only_what_draws(spec, kit, resolved)
        built = await block_renderer.render(settings, spec, kit, resolved)
        if not built.html:
            return False
        row.html, row.mjml = built.html, built.mjml
        row.text = block_renderer.plain_text(spec, kit)
        return True

    def measure(name: str) -> list[Any]:
        return shots.take(settings, row.html, where / name)

    # The worker that built this had no browser, so the hero is still markup.
    if await _draw_heroes(settings, tenant_id, spec, kit):
        await rebuilt()

    told = ""
    if guard.stated:
        told = (
            "# The offer is the merchant's own\n\n"
            f"They stated it themselves ({' / '.join(f'{n}%' for n in guard.stated)}). The "
            "cards show the shop's current prices with no crossed-out former price, on "
            "purpose: the offer may not be in the catalogue yet. Do not mark `price` down "
            "for a reduction shown without a former price."
        )

    scored: list[tuple[int, int, State]] = []
    for number in range(1, review.MAX_ROUNDS + 1):
        this_round = review.Round(number=number)
        rounds.append(this_round)
        try:
            # ---- layer one: measure, repair, measure again
            taken = await asyncio.to_thread(measure, f"round-{number}")
            issues = checks.find(taken, spec)
            before = state_now()
            mended = checks.repair(spec, issues)
            if mended:
                if await rebuilt():
                    taken = await asyncio.to_thread(measure, f"round-{number}-mended")
                    issues = checks.settle(issues, checks.find(taken, spec))
                else:
                    row.html, row.mjml, row.text, kept_spec = before
                    spec = EmailSpec.model_validate(kept_spec)
                    mended = []
                    for issue in issues:
                        if issue.status == "fixed":
                            issue.status, issue.note = "open", "the repair did not build"
            this_round.shots, this_round.issues, this_round.repairs = taken, issues, list(mended)

            # ---- layer two: the one look
            scores, findings, answered = await review.critique(
                settings,
                session,
                tenant_id,
                shots=taken,
                images=await asyncio.to_thread(_shot_bytes, taken),
                spec=spec,
                brand=brand_context.as_prompt_block(context.brand)[:2000],
                brief=message.goal or "",
                hero=hero_contrast(spec, pool, kit),
                measured="\n\n".join(part for part in (checks.as_block(issues), told) if part),
                reference=reference,
                reference_name=reference_name,
                requested_by=requested_by,
            )
            this_round.scores, this_round.findings = scores, findings
            this_round.prompt_log_id = answered.id
            for issue in issues:
                why = answered.explained.get(issue.key)
                if issue.status == "open" and why and issue.code not in checks.NEVER_EXPLAINED:
                    issue.status, issue.note = "explained", why
            scored.append((this_round.total, number, state_now()))

            # ---- and its fixes, made here
            before = state_now()
            fixes = review.apply(spec, findings, pool, unsourced=guard.unsourced)
            if fixes:
                if await rebuilt():
                    this_round.repairs += fixes
                    # Measured once more, for nothing: a fix that broke
                    # something measurable is a new issue, not a fix.
                    after = checks.find(
                        await asyncio.to_thread(measure, f"round-{number}-fixed"), spec
                    )
                    known = {issue.key for issue in issues}
                    this_round.issues += [issue for issue in after if issue.key not in known]
                else:
                    row.html, row.mjml, row.text, kept_spec = before
                    spec = EmailSpec.model_validate(kept_spec)
                    fixes = []
                    for finding in findings:
                        if finding.status == "fixed":
                            finding.status, finding.why = "open", "the fix did not build"
        except (RuntimeError, ValueError, OSError) as exc:
            this_round.note = f"could not be looked at: {str(exc)[:200]}"
            break

        if this_round.passed or number == review.MAX_ROUNDS:
            break
        if not this_round.repairs:
            this_round.note = "nothing more could be changed: what is open needs a person"
            break

    # What is kept: the email as it now stands, unless a second look scored
    # it lower than the first — then the one the first look saw.
    if len(scored) == 2 and not rounds[-1].passed and scored[1][0] < scored[0][0]:
        row.html, row.mjml, row.text, kept_spec = scored[0][2]
        spec = EmailSpec.model_validate(kept_spec)
    row.html_bytes = len(row.html.encode())
    row.spec = spec.model_dump(mode="json")
    # Whatever was dropped or repaired, the plan beside the email says what
    # the kept email has in it.
    row.design_plan = _plan_as_built(row.design_plan, spec) or {}
    session.flush()

    # The claim check ran on the words as first built. If the look changed
    # them — a line rewritten, a band removed — that check is about an email
    # nobody will receive. A change of picture or spacing changes no claim.
    if row.text != text_as_built:
        from sendox_api.services import validation

        checked = await validation.validate(
            settings, session, tenant_id, message, requested_by=requested_by
        )
        row.validation_id = checked.id
        session.flush()

    _store_rounds(settings, session, tenant_id, row, rounds)
    log.info(
        "designer.reviewed",
        tenant=str(tenant_id),
        render=str(render_id),
        rounds=len(rounds),
        scored=[one.total for one in rounds],
        passed=bool(rounds) and rounds[-1].passed,
        open=[item for one in rounds[-1:] for item in one.open][:6],
        repairs=[note for one in rounds for note in one.repairs][:8],
    )
    return rounds


def _queue_review(
    tenant_id: uuid.UUID, render_id: uuid.UUID, requested_by: uuid.UUID | None
) -> None:
    """Ask for this render to be looked at. Never fails the build.

    A broker that will not take the message leaves the email exactly as it
    is — built, validated, unreviewed — which is the state everything already
    handles. Failing the build because the critic could not be queued would
    trade a finished email for no email.
    """
    from sendox_api.tasks import review_render

    try:
        review_render.delay(
            str(tenant_id), str(render_id), str(requested_by) if requested_by else None
        )
    except Exception as exc:  # noqa: BLE001 - any broker failure is the same here
        log.warning("designer.review_not_queued", render=str(render_id), error=str(exc)[:200])


async def rebuild(
    settings: Settings, session: Session, tenant_id: uuid.UUID, row: EmailRender
) -> bool:
    """Compile a render again from its own saved design. No model is asked.

    For when the design's words were edited — a claim the merchant removed —
    or the renderer itself was fixed. The kit and the catalogue are today's,
    so a price that changed since is the current one. Returns whether it
    compiled; a design that does not is left exactly as it was.
    """
    from sendox_api.design import derive
    from sendox_api.design import renderer as block_renderer
    from sendox_api.design.spec import EmailSpec

    spec = EmailSpec.model_validate(row.spec)
    _finish(spec)
    kit = derive.load(session, tenant_id)
    message = session.get(Message, row.message_id)
    _, resolved = _catalogue_for_composer(
        session, tenant_id, (message.goal if message else "") or ""
    )
    built = await block_renderer.render(settings, spec, kit, resolved)
    if not built.html:
        return False
    row.spec = spec.model_dump(mode="json")
    row.html, row.mjml = built.html, built.mjml
    row.text = block_renderer.plain_text(spec, kit)
    row.html_bytes = built.bytes
    session.flush()
    return True


def _finish(spec: Any) -> list[str]:
    """Take anything unfinished out of a design's words, in place.

    Called at each of the three points where a design becomes an email — the
    first build, a redesign after the review, and a rebuild from a saved
    design — so that none of them is a way round it. Raises if a gap
    survives, which stores nothing: see `copy_guard`.
    """
    from sendox_api.design.spec import EmailSpec

    cleaned, removed = copy_guard.clean_within(spec.model_dump(mode="json"))
    if removed:
        spec.sections = EmailSpec.model_validate(cleaned).sections
        spec.title, spec.preview = cleaned["title"], cleaned.get("preview", "")
        log.info("designer.unfinished_removed", removed=removed[:8])
    copy_guard.insist(spec.model_dump(mode="json"), "the designed email")
    return (
        [f"took out {len(removed)} unfinished piece(s) of copy: {'; '.join(removed[:3])}"]
        if removed
        else []
    )


BRIEF_KEY = "brief"

# A band the plan called one thing and the email shows as another, on
# purpose: a hero whose words could not be read on its photograph is the
# photograph with the words set beneath it.
_BUILT_AS = {
    "hero_overlay": ("hero_text", "lifestyle_image"),
    # Four or more products are assembled as a grid, whatever held them.
    "product_card_stack": ("grouped_product_grid",),
    "product_grid_2": ("grouped_product_grid",),
    "product_grid_3": ("grouped_product_grid",),
}


def _plan_as_built(plan: dict[str, Any] | None, spec: Any) -> dict[str, Any] | None:
    """The design plan, saying only what is in the email.

    The plan is what a merchant reads beside their email: "nine sections,
    this one after that reference". It was written before the email was
    built, and things happen on the way — a band that could not be built is
    left out, one that drew nothing is dropped, the review removes another.
    The studio test that found this listed a product grid and a reassurance
    row that the email did not have.

    Matched in order, by block. A planned band with no counterpart in the
    spec is not listed; one that was built as something else is listed as
    what it became.
    """
    if not plan or spec is None:
        return plan
    blocks = [section.block for section in spec.sections]
    kept: list[dict[str, Any]] = []
    cursor = 0
    for planned in plan.get("sections") or []:
        wanted = (planned.get("block"), *_BUILT_AS.get(str(planned.get("block")), ()))
        found = next((i for i in range(cursor, len(blocks)) if blocks[i] in wanted), None)
        if found is None:
            continue
        kept.append({**planned, "block": blocks[found]})
        cursor = found + 1
    return {**plan, "sections": kept}


def _only_what_draws(spec: Any, kit: Any, resolved: Any) -> list[str]:
    """Take out of the spec any band that would render as nothing.

    The composer already refuses a band the brand kit cannot fill. This is
    for what it cannot see: a product that has left the catalogue since the
    design named it, whose card and whose whole band would be blank.
    """
    from sendox_api.design import renderer as block_renderer

    gone = block_renderer.silent(spec, kit, resolved)
    if not gone:
        return []
    names = [spec.sections[i].block for i in gone]
    spec.sections = [s for i, s in enumerate(spec.sections) if i not in gone]
    log.info("designer.sections_drew_nothing", blocks=names)
    return [f"Left out {name}: there was nothing to show in it." for name in names]


async def _only_reachable(
    images: dict[str, str],
    pool: list[Any],
    context: Any,
    resolved: dict[str, Any],
    titles: dict[str, str],
) -> tuple[dict[str, str], list[Any], str]:
    """The pictures that answer right now, and a count of them for the designer.

    Asked of the pictures the designer would be shown and of the photographs
    of the products this email is about. A product whose photograph does not
    answer keeps its place in the catalogue and loses its picture, so its
    card is drawn without one.
    """
    from sendox_api.design import composer
    from sendox_api.services import image_guard

    facts = {row.name: row for row in pool if getattr(row, "name", "")}
    order = [row.name for row in pool if getattr(row, "name", "")]
    shown = composer._worth_showing(images, facts, order)
    about = [
        resolved[titles[product.title]]
        for product in context.products
        if product.title in titles and titles[product.title] in resolved
    ]
    try:
        answers = await image_guard.reachable(
            [images[name] for name in shown] + [p.image_url or "" for p in about]
        )
    except OSError as exc:  # no network at all: nothing is known, nothing is removed
        log.info("designer.pictures_not_checked", error=str(exc)[:160])
        return images, pool, ""

    alive = {name: images[name] for name in shown if answers.get(images[name], False)}
    gone = [name for name in shown if name not in alive]
    kept_pool = image_guard.without_twins(
        [row for row in pool if getattr(row, "name", "") in alive]
    )
    twins = set(alive) - {getattr(row, "name", "") for row in kept_pool}
    if twins:
        log.info("designer.near_twins_not_offered", count=len(twins))
        alive = {name: url for name, url in alive.items() if name not in twins}
    pictured = 0
    for product in about:
        if product.image_url and answers.get(product.image_url, False):
            pictured += 1
        else:
            product.image_url = None
    if gone:
        log.info("designer.pictures_unreachable", count=len(gone), names=gone[:5])
    counts = image_guard.counts_block(kept_pool, products=len(about), pictured=pictured)
    return alive, kept_pool, counts


async def _pictures_made_ours(
    settings: Settings,
    tenant_id: uuid.UUID,
    spec: Any,
    kit: Any,
    *,
    pool: list[Any],
    resolved: dict[str, Any],
) -> list[str]:
    """Check, crop and store every picture the email shows. See `image_guard`."""
    from sendox_api.services import image_guard

    async with image_guard.Preparer(
        settings, tenant_id, kit, origin=settings.tracking_origin
    ) as preparer:
        return await image_guard.prepare(preparer, spec, pool=pool, products=resolved)


# How many undescribed pictures a build will stop to describe. Several at
# once, so this is a few seconds; the rest are left to the background task.
DESCRIBED_AT_BUILD = 24


def _look_read_when_due(session: Session, tenant_id: uuid.UUID) -> None:
    """Ask a worker to read the shop's button, rating and colours, if nobody has.

    Not waited for: it is a handful of requests a second apart, and this
    email is built from what is known now. The next one has it.
    """
    from sendox_api.models import BrandProfile
    from sendox_api.services import brand_look

    profile = session.scalars(select(BrandProfile)).one_or_none()
    if profile is None or not brand_look.due(profile):
        return
    try:
        from sendox_api.tasks import read_brand_look

        read_brand_look.delay(str(tenant_id))
        log.info("designer.look_read_queued", tenant=str(tenant_id))
    except Exception as exc:  # noqa: BLE001 - a broker that is down must not stop a build
        log.warning("designer.look_read_not_queued", error=str(exc)[:200])


async def _pictures_described(settings: Settings, session: Session, tenant_id: uuid.UUID) -> None:
    """Make sure the designer is not choosing among pictures nobody has looked at.

    A picture's kind — a room, a packshot, a close-up, a graphic — decides
    where an email may use it, and until it has been looked at it is guessed
    from where it was found. A batch is described here, widest first, and if
    there are more the rest are handed to the worker. Never fails a build.
    """
    try:
        counts = await assets.tag(settings, session, tenant_id, limit=DESCRIBED_AT_BUILD)
    except Exception as exc:  # noqa: BLE001 - describing pictures is not worth an email
        log.warning("designer.pictures_not_described", error=str(exc)[:200])
        return
    if counts["tagged"] + counts["skipped"] + counts["failed"] < DESCRIBED_AT_BUILD:
        return
    try:
        from sendox_api.tasks import tag_pictures

        tag_pictures.delay(str(tenant_id))
    except Exception as exc:  # noqa: BLE001 - a broker that is down must not fail a build
        log.info("designer.tagging_not_queued", error=str(exc)[:160])


def _stored_brief(row: EmailRender) -> Any:
    """The brief this render was designed from, if it was kept."""
    from sendox_api.design import composer

    kept = (row.design_plan or {}).get(BRIEF_KEY)
    if not isinstance(kept, dict) or not str(kept.get("goal") or "").strip():
        return None
    known = {f.name for f in dataclasses.fields(composer.Brief)}
    return composer.Brief(**{key: value for key, value in kept.items() if key in known})


def _destinations(context: Any, kit: Any) -> dict[str, str]:
    """The pages this email may send a reader to, by name."""
    return {
        name: url
        for name, url in (
            ("collection", context.collection.url if context.collection else ""),
            ("home", kit.site_url),
        )
        if url
    }


async def render_composed(
    settings: Settings,
    session: Session,
    tenant_id: uuid.UUID,
    message: Message,
    *,
    requested_by: uuid.UUID | None = None,
) -> EmailRender:
    """Design this email from blocks, then render it. Raises if it cannot.

    The caller falls back to the fixed layouts, because a merchant whose
    design agent could not reach a model still needs to see an email.
    """
    from sendox_api.design import composer, derive
    from sendox_api.design import renderer as block_renderer

    await _pictures_described(settings, session, tenant_id)

    context = brand_resolver.resolve(
        session,
        tenant_id,
        focus=_focus(message),
        named=named_products(message),
        limit=MAX_PRODUCTS,
    )
    brand_resolver.handed_to(context, composer.AGENT)

    _look_read_when_due(session, tenant_id)
    kit = derive.load(session, tenant_id)
    titles, resolved = _catalogue_for_composer(session, tenant_id, message.goal or "")

    # The pictures come from the asset pool, not from product rows. A
    # product row holds one square-cropped card image; the pool holds every
    # photograph the brand has, measured, filtered, and knowing whether
    # white type can sit on it.
    #
    # Ranked for this email by the resolver, so the pictures of what the copy
    # is about are at the front rather than the widest photographs the brand
    # happens to own.
    pool = context.images.rows
    images = context.images.by_name()

    # Every picture about to be offered is asked for first. One that does
    # not answer is not offered, and the designer is told what there is.
    images, pool, image_counts = await _only_reachable(images, pool, context, resolved, titles)

    # A photograph that led a recent email goes to the back of the queue, so
    # another scene is offered first where the brand has one.
    led = led_recently(session, pool)
    if led:
        pool = [row for row in pool if row not in led] + led

    with global_session(settings) as library:
        library_rows = list(templates.catalogue(library))

    # The plan names a destination and the address is resolved here, the same
    # discipline as a product: a model asked for a URL invents a plausible one.
    destinations = _destinations(context, kit)

    # One composition here. Looking at it costs a browser and a minute or
    # two, so it runs on its own queue — see `sendox.review_render` — and a
    # merchant gets their email now rather than after the third round.
    composition = await composer.compose(
        settings,
        session,
        tenant_id,
        message.goal or "",
        kit,
        library_rows=library_rows,
        brand_context=brand_context.as_prompt_block(context.brand),
        # Markdowns are not mentioned to a design that is not about an offer.
        product_context=catalogue_block(
            context, offers=composer.about_an_offer(message.goal or "")
        ),
        product_ids=titles,
        images=images,
        asset_pool=pool,
        led_recently=[str(getattr(row, "name", "")) for row in led],
        image_counts=f"{image_counts}\n\n{available_block(kit, resolved, titles)}".strip(),
        destinations=destinations,
        requested_by=requested_by,
        title=(message.subject_variants[0] if message.subject_variants else ""),
        preview=message.preheader,
    )

    # A draft opened without words takes its envelope from the pass that
    # just wrote the email. One with a subject line already is left alone:
    # the email was designed to deliver on it.
    if not message.subject_variants and composition.subjects:
        message.subject_variants = composition.subjects
        message.preheader = composition.preheader
        message.model = settings.anthropic_model
        message.generated_at = datetime.now(UTC)

    legible = _hero_takes_a_photograph(composition.spec, pool)
    legible += even_grids(composition.spec, session, resolved)
    legible += fine_print_last(composition.spec)
    heroes_know_their_photographs(composition.spec, pool)
    legible += await make_heroes_readable(settings, session, composition.spec, pool, kit)
    legible += _finish(composition.spec)
    legible += _only_what_draws(composition.spec, kit, resolved)
    legible += await _pictures_made_ours(
        settings, tenant_id, composition.spec, kit, pool=pool, resolved=resolved
    )
    legible += _only_what_draws(composition.spec, kit, resolved)
    legible += await _draw_heroes(settings, tenant_id, composition.spec, kit)
    result = await block_renderer.render(settings, composition.spec, kit, resolved)
    if not result.html:
        raise composer.CannotCompose(
            f"the design compiled to nothing: {'; '.join(result.errors[:2])}"
        )

    text = block_renderer.plain_text(composition.spec, kit)

    next_version = (
        session.scalar(
            select(func.max(EmailRender.version)).where(EmailRender.message_id == message.id)
        )
        or 0
    ) + 1

    row = EmailRender(
        tenant_id=tenant_id,
        message_id=message.id,
        version=next_version,
        layout_id=COMPOSED,
        layout_version=1,
        chosen_by=LayoutChoiceSource.AGENT,
        reason=composition.plan.idea,
        confidence="",
        mjml=result.mjml,
        html=result.html,
        text=text,
        html_bytes=result.bytes,
        styling=kit.model_dump(),
        products=[
            {"title": title, "product_id": titles[title]}
            for section in composition.plan.sections
            for title in section.products
            if title in titles
        ],
        warnings=_composed_warnings(result, text) + legible,
        # The brief is kept beside the plan it produced, so a redesign after
        # the review starts from it instead of reading the request again.
        design_plan=_plan_as_built(
            {
                **composition.plan.model_dump(by_alias=True),
                BRIEF_KEY: dataclasses.asdict(composition.brief),
            },
            composition.spec,
        )
        or {},
        spec=composition.spec.model_dump(mode="json"),
        inspirations=composition.inspirations,
        rendered_by=requested_by,
        rendered_at=datetime.now(UTC),
    )
    session.add(row)
    session.flush()

    # Hand it to the QA queue. Enqueued rather than awaited: looking at it
    # takes a browser and a minute or two, and the merchant who pressed the
    # button should have their email before that. The rounds appear beside
    # the draft as they land.
    _queue_review(tenant_id, row.id, requested_by)

    log.info(
        "designer.composed",
        tenant=str(tenant_id),
        message=str(message.id),
        sections=len(composition.spec.sections),
        references=composition.plan.references,
        closest=composition.closest,
        similarity=composition.similarity,
        attempts=composition.attempts,
        html_bytes=row.html_bytes,
    )
    return row


async def render(
    settings: Settings,
    session: Session,
    tenant_id: uuid.UUID,
    message: Message,
    *,
    layout_id: str | None = None,
    requested_by: uuid.UUID | None = None,
) -> EmailRender:
    """Render one message to email and store the result. Raises on a dead sidecar.

    `layout_id` is the merchant overriding the choice, which is recorded as
    theirs rather than quietly attributed to the agent.

    Raising when MJML cannot compile is deliberate: unlike a model being
    unavailable, there is no partial answer worth storing. An `EmailRender` row
    with an empty `html` column would be a render that claims to exist.
    """
    # The composer first, unless the merchant asked for a specific layout —
    # which is them overruling the design, and must not be quietly ignored.
    #
    # It falls back rather than failing. A merchant whose model is down, or
    # whose library has no designs to be inspired by, still needs an email,
    # and the three fixed layouts are exactly what this produced before the
    # block system existed.
    if layout_id is None and claude.is_configured(settings):
        from sendox_api.design.composer import CannotCompose

        try:
            return await render_composed(
                settings, session, tenant_id, message, requested_by=requested_by
            )
        except (
            CannotCompose,
            generation.GenerationUnavailable,
            prompt_assembly.ContextTooLarge,
        ) as exc:
            # A prompt that will not fit is the same to a merchant as a model
            # that will not answer: they still need an email.
            log.warning(
                "designer.composer_unavailable",
                tenant=str(tenant_id),
                message=str(message.id),
                error=str(exc)[:300],
            )

    if not message.subject_variants:
        # Opened to be written by the design, and the design could not be
        # made. The fixed layouts lay out copy, so it is written now.
        from sendox_api.models import MessageChannel
        from sendox_api.services import copywriter

        await copywriter.write(
            settings,
            session,
            tenant_id,
            copywriter.Brief(goal=message.goal or "", channel=MessageChannel.EMAIL),
            requested_by=requested_by,
            into=message,
        )

    styling = email_styling.compose(session, tenant_id)
    copy = copy_for(message, brand_name=styling.brand_name)
    product_count = session.scalar(select(func.count()).select_from(Product)) or 0

    prompt_log: PromptLog | None = None
    if layout_id is not None:
        layout = email_layouts.get(layout_id)
        choice = LayoutChoice(
            layout=layout,
            product_titles=named_products(message)[: layout.product_slots],
            reason="chosen by hand",
            confidence="",
            chosen_by=LayoutChoiceSource.MERCHANT,
        )
    else:
        choice, prompt_log = await choose_layout(
            settings,
            session,
            tenant_id,
            message,
            copy,
            product_count=product_count,
            requested_by=requested_by,
        )

    products, lookup_note = blocks_for(session, choice.product_titles, choice.layout.product_slots)

    # The destination is resolved once, here, and both the HTML and the plain
    # text are built from the same `Copy`. Resolving it inside each would be
    # two chances to disagree about where the button goes.
    store_domain = session.scalar(select(ShopifyStore.shop_domain).limit(1))
    destination, cta_source = cta_destination(copy, products, store_domain)
    copy = replace(copy, cta_url=destination)

    source = choice.layout.build(copy, styling, products)
    result = await mjml.render(settings, source)
    text = plain_text(copy, products, brand_name=styling.brand_name)

    warnings = check(
        html=result.html,
        text=text,
        mjml_errors=result.errors,
        copy=copy,
        products=products,
        styling=styling,
        layout=choice.layout,
        lookup_note=lookup_note,
        cta_source=cta_source,
    )

    next_version = (
        session.scalar(
            select(func.max(EmailRender.version)).where(EmailRender.message_id == message.id)
        )
        or 0
    ) + 1

    row = EmailRender(
        tenant_id=tenant_id,
        message_id=message.id,
        version=next_version,
        layout_id=choice.layout.id,
        layout_version=choice.layout.version,
        chosen_by=choice.chosen_by,
        reason=choice.reason,
        confidence=choice.confidence,
        mjml=source,
        html=result.html,
        text=text,
        html_bytes=len(result.html.encode("utf-8")),
        styling=styling.as_log(),
        products=[
            {
                "title": product.title,
                "price": product.price,
                "url": product.url,
                "image_url": product.image_url,
            }
            for product in products
        ],
        warnings=warnings,
        prompt_log_id=prompt_log.id if prompt_log else None,
        rendered_by=requested_by,
        rendered_at=datetime.now(UTC),
    )
    session.add(row)
    session.flush()

    log.info(
        "designer.rendered",
        tenant=str(tenant_id),
        message=str(message.id),
        layout=f"{choice.layout.id}@{choice.layout.version}",
        chosen_by=choice.chosen_by.value,
        products=len(products),
        html_bytes=row.html_bytes,
        warnings=len(warnings),
    )
    return row


def latest(session: Session, message_id: uuid.UUID) -> EmailRender | None:
    return session.scalars(
        select(EmailRender)
        .where(EmailRender.message_id == message_id)
        .order_by(EmailRender.version.desc())
        .limit(1)
    ).first()
