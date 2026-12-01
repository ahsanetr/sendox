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

import structlog
from sqlalchemy import select
from sqlalchemy.orm import Session

from sendox_api.models import EmailTemplate

log = structlog.get_logger(__name__)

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


def sync(session: Session) -> tuple[int, int]:
    """Insert what is missing, update what changed. Returns (added, updated).

    **Must be given an owner session, not an application one.** The app role
    holds SELECT on this table and nothing else, so a `global_session` here
    fails with a permission error — which is the protection working, not a
    bug. Seeding is an administrative act; `make seed-templates` runs it.

    Runs on demand rather than once in a migration: these are editorial rows
    that get rewritten as the writing improves, and a migration is the wrong
    home for anything meant to be edited twice.
    """
    existing = {row.slug: row for row in session.scalars(select(EmailTemplate))}
    added = updated = 0

    for spec in ARCHETYPES:
        slug = str(spec["slug"])
        row = existing.get(slug)
        if row is None:
            session.add(EmailTemplate(**spec))
            added += 1
            continue
        if any(getattr(row, key) != value for key, value in spec.items()):
            for key, value in spec.items():
                setattr(row, key, value)
            updated += 1

    session.flush()
    log.info("templates.synced", added=added, updated=updated, total=len(ARCHETYPES))
    return added, updated


def catalogue(session: Session) -> list[EmailTemplate]:
    """Every archetype, in library order."""
    return list(
        session.scalars(select(EmailTemplate).order_by(EmailTemplate.position, EmailTemplate.name))
    )
