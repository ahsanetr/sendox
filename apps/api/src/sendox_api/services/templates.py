"""The shared library of campaign archetypes.

Written rather than collected. Every row here is our own description of a
kind of email, which is why it can be shown to every workspace without
anybody's permission — and why each one names its failure mode, since that is
the part a merchant cannot get from looking at a nice-looking example.

Seeded by `sync`, which is idempotent: it inserts what is missing and updates
what has changed, keyed on `slug`. Templates are editorial content, so they
belong in code and in version control where a change is reviewable, not in a
migration that can only run once.
"""

import json
import re
import uuid

import structlog
from sqlalchemy import select
from sqlalchemy.orm import Session

from sendox_api.clients import claude
from sendox_api.config import Settings
from sendox_api.models import EmailTemplate

log = structlog.get_logger(__name__)

# The layouts the Design Agent can actually build. A template pointing at
# anything else is a dead end for whoever follows it.
KNOWN_LAYOUTS = {"announcement", "single-product", "product-showcase"}


class CannotAnalyse(RuntimeError):
    """The model could not read the design, or did not answer usefully."""


class NotEditable(ValueError):
    """A caller tried to write a field the library does not accept."""


# `layout_id` points at the Design Agent's real layouts, so an archetype a
# merchant likes can be built rather than only read about.
ARCHETYPES: list[dict[str, object]] = [
    {
        "slug": "launch",
        "name": "Launch",
        "position": 10,
        "layout_id": "single-product",
        "goal": "Tell people a new product exists, and make it easy to look at it.",
        "when_to_use": (
            "The product is genuinely new to this audience and you can say what it is "
            "for in one sentence. Send it on its own, not folded into a round-up — a "
            "launch competing with four other products is not a launch."
        ),
        "pitfall": (
            "Writing about the launch rather than the product. Nobody outside the "
            "company is excited that you are excited; they want to know what it does "
            "and what it costs."
        ),
        "subject_examples": [
            "The parka we have been quiet about",
            "New: a shell that packs into its own pocket",
            "It is here",
        ],
        "structure": [
            "One line on why this exists",
            "The product, large, with its price visible",
            "Two or three sentences on what it is made of and who it suits",
            "A single link to the product page",
        ],
    },
    {
        "slug": "restock",
        "name": "Back in stock",
        "position": 20,
        "layout_id": "single-product",
        "goal": "Tell the people who wanted it that it exists again.",
        "when_to_use": (
            "Something sold out and is back. Best sent to the narrowest audience you "
            "can define — people who viewed or waitlisted it — because to everyone "
            "else it is an ordinary product email pretending to be urgent."
        ),
        "pitfall": (
            "Manufacturing scarcity. If it is not actually limited, saying so costs "
            "you the one email your audience would have trusted."
        ),
        "subject_examples": [
            "The Cadair is back, in every size",
            "Back in stock: the one you asked about",
        ],
        "structure": [
            "What came back, in the first line",
            "The product with its price",
            "One honest sentence on availability",
            "A link straight to it",
        ],
    },
    {
        "slug": "seasonal-edit",
        "name": "Seasonal edit",
        "position": 30,
        "layout_id": "product-showcase",
        "goal": "Put two or three products in front of someone with a reason they belong together.",
        "when_to_use": (
            "There is a real occasion — a change in the weather, a season starting, a "
            "use case. The reader's question is which one, not whether."
        ),
        "pitfall": (
            "A grid with no argument. Three products and the word 'edit' is a catalogue "
            "page sent by email; the reason they are together is the entire content."
        ),
        "subject_examples": [
            "The first cold snap is here",
            "Three layers for a wet week",
        ],
        "structure": [
            "The occasion, in two or three sentences",
            "Two or three products, each with a line on where it fits",
            "One link to the collection",
        ],
    },
    {
        "slug": "welcome",
        "name": "First order welcome",
        "position": 40,
        "layout_id": "announcement",
        "goal": "Say thank you, set expectations, and ask for nothing.",
        "when_to_use": (
            "Right after a first order. It is the highest-attention email the brand "
            "will ever send to that person, which is exactly why it should not sell."
        ),
        "pitfall": (
            "Using the attention immediately. A discount code in a welcome email "
            "teaches people to wait for the next one before buying."
        ),
        "subject_examples": [
            "Thank you — here is what happens next",
            "Your order, and what we are about",
        ],
        "structure": [
            "Thank you, specifically, for the thing they bought",
            "What happens next and when",
            "Two sentences on how the brand thinks",
            "No offer",
        ],
    },
    {
        "slug": "story",
        "name": "How it is made",
        "position": 50,
        "layout_id": "announcement",
        "goal": "Earn attention by being worth reading, with nothing to buy.",
        "when_to_use": (
            "Between selling emails, when there is a real detail to tell — a material, "
            "a test, a decision that cost something. It is what makes the next selling "
            "email welcome."
        ),
        "pitfall": (
            "A story with a product bolted on at the end. If it needed the product, it "
            "was an advertisement; send it as one and keep the trust."
        ),
        "subject_examples": [
            "Why the seams are taped and not glued",
            "We tested it on the worst week of the year",
        ],
        "structure": [
            "The detail, stated plainly",
            "Why it mattered enough to do",
            "What it cost or changed",
            "A link to read more, not to buy",
        ],
    },
    {
        "slug": "win-back",
        "name": "Win-back",
        "position": 60,
        "layout_id": "announcement",
        "goal": "Give someone who has drifted a reason to look again — or to leave cleanly.",
        "when_to_use": (
            "Six to twelve months of silence. Send it once. A list that never forgets "
            "anybody is a list that eventually lands in spam."
        ),
        "pitfall": (
            "Escalating. Three win-backs in a fortnight is not persistence, it is the "
            "behaviour mailbox providers are built to detect."
        ),
        "subject_examples": [
            "Still want to hear from us?",
            "It has been a while — here is what changed",
        ],
        "structure": [
            "Acknowledge the gap honestly",
            "What is genuinely different now",
            "One link",
            "An easy, visible way to unsubscribe",
        ],
    },
    {
        "slug": "sale",
        "name": "Sale",
        "position": 70,
        "layout_id": "product-showcase",
        "goal": "Say what is reduced, by how much, and until when.",
        "when_to_use": (
            "There is a real discount with a real end date. The whole job is clarity; "
            "a sale email that has to be decoded does not get opened twice."
        ),
        "pitfall": (
            "Hiding the terms. Exclusions in small grey text at the bottom produce more "
            "support email than the sale produces orders."
        ),
        "subject_examples": [
            "20% off the winter range until Sunday",
            "The sale, and exactly what is in it",
        ],
        "structure": [
            "The offer in the first line, with the number",
            "What is included and what is not",
            "Two or three examples with prices",
            "The end date, stated twice",
        ],
    },
    {
        "slug": "abandoned-cart",
        "name": "Left in the basket",
        "position": 80,
        "layout_id": "single-product",
        "goal": "Remind someone of a decision they had already nearly made.",
        "when_to_use": (
            "A few hours after the basket was abandoned. One email. The second one is "
            "where this pattern stops being a service and starts being a nuisance."
        ),
        "pitfall": (
            "Adding a discount straight away. It trains people to abandon baskets, and "
            "it is a discount on a sale you were probably going to make."
        ),
        "subject_examples": [
            "You left the Tryfan behind",
            "Still thinking about it?",
        ],
        "structure": [
            "The exact item, pictured",
            "One line on why it suits them",
            "A direct link back to the basket",
            "No urgency that is not real",
        ],
    },
    {
        "slug": "post-purchase-care",
        "name": "Care and use",
        "position": 90,
        "layout_id": "announcement",
        "goal": "Make the thing they bought last longer, and be remembered for it.",
        "when_to_use": (
            "Two to four weeks after delivery, once they have used it. Costs nothing, "
            "sells nothing, and is the email most likely to be replied to."
        ),
        "pitfall": (
            "Turning care advice into an accessories pitch. The goodwill is the point; "
            "spending it immediately is the one way to waste it."
        ),
        "subject_examples": [
            "How to wash it without ruining it",
            "Three things that double its life",
        ],
        "structure": [
            "The single most useful instruction first",
            "Two or three more, short",
            "What not to do",
            "An invitation to reply with questions",
        ],
    },
    {
        "slug": "social-proof",
        "name": "What people said",
        "position": 100,
        "layout_id": "product-showcase",
        "goal": "Let customers answer the objection the brand cannot answer itself.",
        "when_to_use": (
            "When a product is good but unfamiliar, and the hesitation is 'does it "
            "actually work'. Only with reviews you can point at."
        ),
        "pitfall": (
            "Quoting only five-star reviews. A page of superlatives reads as selected, "
            "because it is; one specific qualified review is worth ten raves."
        ),
        "subject_examples": [
            "What 200 people said about the Cadair",
            "The review that changed the design",
        ],
        "structure": [
            "One specific quote, in full",
            "The product it is about",
            "A number that can be checked",
            "A link to all the reviews, good and bad",
        ],
    },
    {
        "slug": "pre-order",
        "name": "Pre-order",
        "position": 110,
        "layout_id": "single-product",
        "goal": "Sell something that does not exist yet, without misleading anybody.",
        "when_to_use": (
            "Production is committed and the date is one you will hit. Pre-orders are a "
            "promise, and the email is the contract."
        ),
        "pitfall": (
            "Burying the ship date. Every day of vagueness here is a refund request in six weeks."
        ),
        "subject_examples": [
            "Pre-order opens today, ships 4 March",
            "The next run, and when it arrives",
        ],
        "structure": [
            "What it is and when it ships, in the first two lines",
            "The product and its price",
            "What a pre-order means, plainly",
            "One link",
        ],
    },
    {
        "slug": "sunset",
        "name": "Last chance",
        "position": 120,
        "layout_id": "single-product",
        "goal": "Clear remaining stock of something that is not coming back.",
        "when_to_use": (
            "The line is genuinely discontinued. This is the one email where urgency is "
            "honest, which is why it should not be spent on anything else."
        ),
        "pitfall": (
            "Using 'last chance' for something that returns next season. It works once, "
            "and then it never works again."
        ),
        "subject_examples": [
            "The last of the Tryfan midlayers",
            "Not coming back: what is left",
        ],
        "structure": [
            "That it is ending, and that this is final",
            "What is left, with sizes",
            "Why it is going",
            "One link",
        ],
    },
]


# Real designs, exported from Figma, that set the quality bar. The Design
# Agent is shown these as inspiration, not as layouts to pick from: the
# archetypes above say
# what an email is *for*, these say what good looks like.
#
# Descriptions are of the structure, not the copy. What is reusable in a
# Louvera email is "photo hero with overlaid text and a code button", not the
# Norwegian for "the perfect gift".
REFERENCES: list[dict[str, object]] = [
    {
        "slug": "louvera-farsdag",
        "name": "Louvera — Father's Day",
        "kind": "reference",
        "position": 200,
        "layout_id": "product-showcase",
        "image_url": "/library/louvera-farsdag.webp",
        "goal": "A gift occasion, carried by one strong photograph and a discount code.",
        "when_to_use": (
            "A dated occasion where the product is the gift. The hero does the "
            "selling and the grid answers 'which one'."
        ),
        "pitfall": (
            "The code appears twice, at the top and the bottom. Leave it out of "
            "the close and the reader has to scroll back up to find it."
        ),
        "notes": (
            "Photo hero with overlaid text and a code button · two-product grid "
            "with colour swatches · image-left product feature · lifestyle image · "
            "closing CTA with a code box and a pill button."
        ),
        "subject_examples": ["The perfect gift for the man who has everything"],
        "structure": [
            "Photo hero, text overlaid, code button",
            "Two-product grid with swatches and prices",
            "Image-left feature for a companion product",
            "Full-width lifestyle photograph",
            "Closing CTA repeating the code",
        ],
    },
    {
        "slug": "louvera-black-month",
        "name": "Louvera — Black Month",
        "kind": "reference",
        "position": 210,
        "layout_id": "product-showcase",
        "image_url": "/library/louvera-black-month.webp",
        "goal": "A long sale email that stays readable by stacking one product per row.",
        "when_to_use": (
            "A sale across a range, where each product needs its own price line "
            "and the reader is scanning rather than reading."
        ),
        "pitfall": (
            "Discount badges on everything flattens the hierarchy. The badge "
            "only means something while some products lack one."
        ),
        "notes": (
            "Light hero with headline and a dark CTA bar · single-product cards "
            "stacked vertically with a -40% badge · swatches · struck-through "
            "sale price · 'Shop →' text links · closing offer card."
        ),
        "subject_examples": ["The biggest sale of the year is underway"],
        "structure": [
            "Light hero, headline, dark CTA bar",
            "Stacked product cards: badge, swatches, old and new price",
            "Text links rather than buttons between cards",
            "Closing offer card restating the terms",
        ],
    },
    {
        "slug": "louvera-vip-password",
        "name": "Louvera — VIP password",
        "kind": "reference",
        "position": 220,
        "layout_id": "announcement",
        "image_url": "/library/louvera-vip-password.webp",
        "goal": "Early access, where the content is a code and the steps to use it.",
        "when_to_use": (
            "A members-first opening. No products: the offer is the access, and "
            "showing the range here spends the exclusivity."
        ),
        "pitfall": (
            "Numbered steps that restate the obvious. Three steps earn their "
            "place only when the mechanism is genuinely unfamiliar."
        ),
        "notes": (
            "Full-bleed photo hero · password box with a large letter-spaced "
            "code on white · outlined CTA · black section with numbered steps "
            "①②③ · white CTA on black."
        ),
        "subject_examples": ["The shop is open for you"],
        "structure": [
            "Full-bleed photo hero with overlaid headline",
            "White box holding the code, letter-spaced",
            "Outlined button on the photograph",
            "Black band with numbered steps",
            "White button on black",
        ],
    },
    {
        "slug": "louvera-early-access",
        "name": "Louvera — Early access",
        "kind": "reference",
        "position": 230,
        "layout_id": "announcement",
        "image_url": "/library/louvera-early-access.webp",
        "goal": "A letter rather than a layout: plain text doing the work.",
        "when_to_use": (
            "When the relationship is the message. A bulleted letter from the "
            "brand reads as written by a person, which a product grid never does."
        ),
        "pitfall": (
            "Styling the letter. The moment it gets a background colour and a "
            "card border it stops reading as a letter and becomes a panel."
        ),
        "notes": (
            "Hero with an italic headline over a product photo · plain "
            "letter-style text block with greeting, bullet list and sign-off · "
            "pill CTA · dark-green footer."
        ),
        "subject_examples": ["You get early access"],
        "structure": [
            "Photo hero with an italic headline",
            "Greeting, short paragraph, bulleted list, sign-off",
            "Single pill button",
            "Dark footer",
        ],
    },
    {
        "slug": "louvera-mix-match",
        "name": "Louvera — Mix & Match",
        "kind": "reference",
        "position": 240,
        "layout_id": "product-showcase",
        "image_url": "/library/louvera-mix-match.webp",
        "goal": "A mechanic that needs explaining, then the products it applies to.",
        "when_to_use": (
            "Bundle or multi-buy offers, where the reader has to understand the "
            "rule before any product matters."
        ),
        "pitfall": (
            "Explaining the mechanic after the grid. By then the reader has "
            "priced one item and decided."
        ),
        "notes": (
            "Promo top bar · hero with an italic offer headline · bundle block "
            "showing product + product with a '+' · dark-green band with three "
            "numbered circles · three-product grid with badges · colour-swatch "
            "strip · dark closing banner with a pill button."
        ),
        "subject_examples": ["Buy 2+, save 40%"],
        "structure": [
            "Thin promo bar above the logo",
            "Italic offer headline",
            "Bundle block: two products joined by a '+'",
            "Dark band explaining the rule in three numbered circles",
            "Three-product grid with badges",
            "Swatch strip, then a dark closing banner",
        ],
    },
    {
        "slug": "bosant-arkivsalg",
        "name": "Bosant — Archive sale",
        "kind": "reference",
        "position": 250,
        "layout_id": "product-showcase",
        "image_url": "/library/bosant-arkivsalg.webp",
        "goal": "A large range made navigable by grouping it into colours.",
        "when_to_use": (
            "Clearance across many SKUs that differ mainly by colour. Grouping "
            "turns a wall of products into four short decisions."
        ),
        "pitfall": (
            "Fine print as an afterthought. An archive sale has conditions, and "
            "burying them produces support email rather than orders."
        ),
        "notes": (
            "Serif brand voice throughout · hero with serif headline, subtitle, "
            "dark CTA bar and fine-print disclaimer · colour-grouped sections, "
            "each a serif colour heading over a 2x2 grid of small cards · icon "
            "USP row · dark footer with social icons and contact details. The "
            "serif comes from the brand kit, not from a forked layout."
        ),
        "subject_examples": ["Archive sale: up to 60% off"],
        "structure": [
            "Serif hero with headline, subtitle, dark CTA bar",
            "Disclaimer in fine print, directly under the CTA",
            "One section per colour: heading over a 2x2 card grid",
            "Icon row of three or four USPs",
            "Dark footer with social and contact details",
        ],
    },
    {
        "slug": "bosant-browse-reminder",
        "name": "Bosant — Did you see something you liked?",
        "kind": "reference",
        "position": 260,
        "layout_id": "single-product",
        "image_url": "/library/bosant-browse-reminder.webp",
        "goal": "Answer a browser's hesitation with other customers rather than with a discount.",
        "when_to_use": (
            "Somebody looked and did not buy. The objection is usually 'is it "
            "actually good', which the brand cannot answer about itself — so "
            "the body of the email is reviews, not persuasion."
        ),
        "pitfall": (
            "Leading with a discount. It answers a question about price that "
            "the reader did not ask, and teaches them to hesitate next time."
        ),
        "notes": (
            "Serif headline over a soft textile photograph · delivery promise "
            "in the subhead · the viewed product with its price and one dark "
            "button · then alternating tinted bands, each a customer quote in "
            "italic with a name and a lifestyle photograph."
        ),
        "subject_examples": ["Did you see something you liked?"],
        "structure": [
            "Photo hero, serif headline, delivery promise",
            "The product they looked at, with price and one button",
            "Quote band: italic review, attributed name, photograph",
            "Repeat the band in a different tint for each review",
        ],
    },
    {
        "slug": "bosant-colour-story",
        "name": "Bosant — Two colours, two moods",
        "kind": "reference",
        "position": 270,
        "layout_id": "product-showcase",
        "image_url": "/library/bosant-colour-story.webp",
        "goal": "Sell a choice between two colourways by giving each one a mood.",
        "when_to_use": (
            "One product in two or three finishes, where the decision is "
            "aesthetic rather than functional. A spec table cannot settle it; "
            "a room can."
        ),
        "pitfall": (
            "Describing the colours. 'Deep grey' tells nobody anything — the "
            "photograph does the describing, and the words should say what the "
            "room feels like."
        ),
        "notes": (
            "Serif headline split across two lines · offer line and dark CTA "
            "bar · one hero photograph showing both colourways in a single "
            "bed · then a section per colour: lifestyle photo beside a tinted "
            "panel with a serif name, two lines of mood copy and its own "
            "first-person button ('I am deep grey') · photo pair below each."
        ),
        "subject_examples": ["Two colours. Two moods."],
        "structure": [
            "Serif headline over two lines, offer, dark CTA bar",
            "Hero showing both colourways together",
            "Per colour: photo, tinted panel, name, mood copy, own button",
            "Supporting photo pair in that colour",
        ],
    },
    {
        "slug": "louvera-sale-lifestyle",
        "name": "Louvera — 40% off, lifestyle-led",
        "kind": "reference",
        "position": 280,
        "layout_id": "product-showcase",
        "image_url": "/library/louvera-sale-lifestyle.webp",
        "goal": "A flat discount across one category, carried by photography.",
        "when_to_use": (
            "One rule, one category, no exclusions worth explaining. The "
            "photographs do the selling and the offer is a single line."
        ),
        "pitfall": (
            "Repeating the percentage in every block. Said once at the top and "
            "once at the close it reads as an offer; said six times it reads "
            "as a banner ad."
        ),
        "notes": (
            "Dark hero with the offer in white over a product photograph · "
            "lifestyle images alternating with two-up product cards carrying "
            "struck-through prices · a 'made to last' editorial band · dark "
            "closing banner restating the discount and the code."
        ),
        "subject_examples": ["40% off every bath mat"],
        "structure": [
            "Dark photo hero with the offer in white",
            "Lifestyle image, then a two-up product row with old and new price",
            "Short editorial band on why it lasts",
            "Dark closing banner with the offer restated once",
        ],
    },
]


def sync(session: Session) -> tuple[int, int]:
    """Insert the archetypes that are missing. Returns (added, 0).

    **Insert-only, never update.** The library is editable from the operator
    dashboard, so the database is the source of truth once seeded; a sync that
    rewrote existing rows would silently undo somebody's edits on the next
    deploy. The constants below are the starting set, not the live copy.

    To take a rewritten archetype from code, delete the row and sync again —
    an explicit act, which is the right shape for something that discards an
    edit.

    **Must be given an owner session, not an application one.** The app role
    holds SELECT on this table and nothing else, so a `global_session` here
    fails with a permission error — which is the protection working, not a
    bug. Seeding is an administrative act; `make seed-templates` runs it.
    """
    existing = {row.slug for row in session.scalars(select(EmailTemplate))}
    added = 0

    for spec in [*ARCHETYPES, *REFERENCES]:
        if str(spec["slug"]) in existing:
            continue
        session.add(EmailTemplate(**spec))
        added += 1

    session.flush()
    total = len(ARCHETYPES) + len(REFERENCES)
    log.info("templates.synced", added=added, skipped=total - added)
    return added, 0


def catalogue(session: Session) -> list[EmailTemplate]:
    """Every archetype, in library order."""
    return list(
        session.scalars(select(EmailTemplate).order_by(EmailTemplate.position, EmailTemplate.name))
    )


# Every column an operator or an upload may write. `slug` is absent on
# purpose: it is what a URL carries and what `sync` matches on, so renaming
# one would both break a link and resurrect the original on the next seed.
#
# Three of these were missing once, and `upsert` dropped them without a word:
# every upload stored its file, wrote its row, and left the design invisible
# and uncategorised with no error anywhere to explain it. A whitelist that
# silently discards what it does not recognise turns a typo into a feature
# that quietly does nothing, which is the most expensive kind of bug to own.
#
# So anything outside this list is now refused rather than ignored, and the
# test below compares the list against the model so a new column cannot be
# forgotten the way those three were.
EDITABLE = (
    "name",
    "goal",
    "when_to_use",
    "pitfall",
    "notes",
    "kind",
    "image_url",
    "layout_id",
    "subject_examples",
    "structure",
    "position",
    # What a reference is, added with a1c4e7b90d31. Writable through the
    # operator path because the import flow writes them and a person corrects
    # them — a tag nobody can fix is a tag nobody should trust.
    "industry",
    "email_type",
    "layout_pattern",
    "why_it_works",
    "provenance",
    "source_brand",
    "consent",
    "spec",
)


def upsert(session: Session, slug: str, fields: dict[str, object]) -> EmailTemplate:
    """Create or edit one archetype. Owner session required, as for `sync`.

    Refuses anything it cannot write rather than ignoring it. A caller that
    passes a field this does not recognise has either made a typo or is
    expecting a column that does not exist, and both are worth hearing about
    at the moment they happen — silence here already cost one round of
    "the upload does nothing".

    `slug` gets its own message because it is the field somebody will
    actually try: it is on every template object the API hands out, so
    spreading one back into an edit is the obvious thing to do. It is
    immutable on purpose — it is what a URL carries and what `sync` matches
    on, so renaming one would both break a link and resurrect the original
    on the next seed.
    """
    unknown = set(fields) - set(EDITABLE)
    if "slug" in unknown:
        raise NotEditable(
            "a template's slug cannot be changed: it is the identifier in its "
            "URL and the key `sync` matches on. Delete it and add it again "
            "under the name you want."
        )
    if unknown:
        raise NotEditable(
            f"no such template field(s): {', '.join(sorted(unknown))}. "
            f"Writable fields are: {', '.join(EDITABLE)}."
        )

    row = session.scalars(select(EmailTemplate).where(EmailTemplate.slug == slug)).one_or_none()
    if row is None:
        row = EmailTemplate(slug=slug, name=str(fields.get("name") or slug))
        session.add(row)

    # A None means "leave this alone", not "clear it". An edit form that
    # submits only the fields it showed must not blank the ones it did not.
    for key in EDITABLE:
        if fields.get(key) is not None:
            setattr(row, key, fields[key])

    session.flush()
    log.info("templates.upserted", slug=slug)
    return row


def remove(session: Session, slug: str) -> bool:
    """Delete one archetype. `sync` will put it back if it came from code."""
    row = session.scalars(select(EmailTemplate).where(EmailTemplate.slug == slug)).one_or_none()
    if row is None:
        return False
    session.delete(row)
    session.flush()
    log.info("templates.removed", slug=slug)
    return True


def as_prompt_block(session: Session, limit: int = 14) -> str:
    """The library, written for the agent choosing a shape.

    Archetypes first, then the reference designs, because the question "what
    kind of email is this" comes before "what should it look like" — and an
    agent that reads the references first starts matching photographs to copy
    that may not want a photograph.

    Images are named but not sent. The model is choosing between three MJML
    layouts, not reproducing a Figma export, and a megabyte of PNG per call
    would buy nothing the written structure does not already carry. What the
    reference contributes is its anatomy: "dark band explaining the rule in
    three numbered circles" is the reusable part, not the pixels.
    """
    rows = catalogue(session)[:limit]
    if not rows:
        return ""

    archetypes = [r for r in rows if r.kind != "reference"]
    references = [r for r in rows if r.kind == "reference"]
    lines = ["# The campaign library", ""]

    if archetypes:
        lines += ["## Kinds of email", ""]
        for row in archetypes:
            lines += [
                f"**{row.slug}** — {row.name}. {row.goal}",
                f"  Works when: {row.when_to_use}",
                "",
            ]

    if references:
        lines += ["## Reference designs (the quality bar)", ""]
        for row in references:
            lines += [
                f"**{row.slug}** — {row.name}. Suits the `{row.layout_id}` layout.",
                f"  Anatomy: {row.notes}" if row.notes else "",
                f"  Watch for: {row.pitfall}" if row.pitfall else "",
                "",
            ]

    return "\n".join(line for line in lines if line is not None).strip()


# What the model is asked to produce from a design it is shown. Deliberately
# the same fields an operator edits by hand: the AI's job is a first draft of
# the entry, not a different kind of record that then needs reconciling.
ANALYSIS_SCHEMA = """Return a single JSON object, no prose around it:

{
  "name": "a short name for this design, 2-5 words, naming the brand if its
           logo is legible",
  "goal": "one sentence on what this email is trying to achieve",
  "when_to_use": "two sentences on the situation where this shape works, and
                  the situation where it does not",
  "pitfall": "the way this kind of email is most often got wrong — the thing a
              designer copying it would not think of",
  "notes": "the anatomy, as a single line of blocks separated by ' · '. This is
            the field the Design Agent actually reuses, so describe structure
            and never copy",
  "layout_id": "announcement | single-product | product-showcase",
  "subject_examples": ["one plausible subject line in this shape, in English"],
  "structure": ["each block in reading order, 3-7 entries, short"]
}"""

ANALYSIS_SYSTEM = (
    "You are cataloguing a marketing email design for a reference library.\n"
    "\n"
    "You are shown a full-length screenshot of one email. Describe its "
    "*anatomy* — the blocks it is built from, in order — because that is the "
    "part another email can reuse. Never reproduce its words, its offer, its "
    "prices or its product names: a library entry that carries somebody "
    "else's copy is a trap for whoever reads it next.\n"
    "\n"
    "Name the failure mode honestly. Every design pattern has one, and it is "
    "the most useful thing in the entry — anyone can see what the design looks "
    "like, nobody can see what goes wrong when it is copied badly.\n"
    "\n"
    "If the screenshot is not a marketing email, say so in `goal` and keep "
    "everything else minimal rather than inventing a description.\n"
    "\n"
    "`layout_id` is which of three renderers could build this: "
    "`announcement` for no product blocks, `single-product` for one, "
    "`product-showcase` for two or three.\n"
    "\n"
    "Return JSON only."
)


async def analyse(settings: Settings, image: bytes, media_type: str) -> dict[str, object]:
    """Ask the model what a design is, and get back a library entry.

    A first draft, explicitly. The operator edits it afterwards, which is why
    the fields are the ones they already edit rather than a separate
    AI-shaped record that would then need reconciling with the human one.

    Raises `CannotAnalyse` rather than returning a half-filled entry: a
    template whose description is a guess is worse than one an operator has
    to write, because nobody can tell which is which later.
    """
    if not claude.is_configured(settings):
        raise CannotAnalyse("ANTHROPIC_API_KEY is not set, so designs cannot be read")

    try:
        completion = await claude.complete(
            settings,
            ANALYSIS_SCHEMA,
            system=ANALYSIS_SYSTEM,
            image=claude.Image(data=image, media_type=media_type),
        )
    except claude.ClaudeCallFailed as exc:
        raise CannotAnalyse(str(exc)) from exc

    try:
        parsed = json.loads(_only_json(completion.text))
    except (ValueError, TypeError) as exc:
        raise CannotAnalyse("the model did not return readable JSON") from exc

    if not isinstance(parsed, dict):
        raise CannotAnalyse("the model returned something that was not an object")

    layout = str(parsed.get("layout_id") or "")
    return {
        "name": str(parsed.get("name") or "Untitled design")[:120],
        "goal": str(parsed.get("goal") or ""),
        "when_to_use": str(parsed.get("when_to_use") or ""),
        "pitfall": str(parsed.get("pitfall") or ""),
        "notes": str(parsed.get("notes") or ""),
        # A layout the renderer does not have is a dead pointer, so an
        # unrecognised one falls back rather than being stored.
        "layout_id": layout if layout in KNOWN_LAYOUTS else "announcement",
        "subject_examples": [str(x) for x in parsed.get("subject_examples") or []][:3],
        "structure": [str(x) for x in parsed.get("structure") or []][:8],
        "kind": "reference",
    }


def _only_json(text: str) -> str:
    """The object, with any fence or preamble stripped."""
    start, end = text.find("{"), text.rfind("}")
    return text[start : end + 1] if start >= 0 and end > start else text


def slug_for(session: Session, name: str) -> str:
    """A readable, unique slug. Collisions get a numeric suffix."""
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:60] or "design"
    taken = set(session.scalars(select(EmailTemplate.slug)))
    if base not in taken:
        return base
    for n in range(2, 200):
        candidate = f"{base}-{n}"
        if candidate not in taken:
            return candidate
    return f"{base}-{uuid.uuid4().hex[:6]}"
