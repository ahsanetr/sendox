"""The words a reference may be tagged with, and why they are a closed list.

Tags exist for two jobs and neither of them is instructing the design agent.
They let a moodboard be **varied** — six references that are not six sale
emails from one industry — and they let gaps be **counted**, so "we have no
launch emails" is a query rather than an opinion.

Both jobs need the vocabulary to be closed. `sale` and `sales` and `discount`
and `promotion` as four separate values make the counts meaningless and the
diversity selection blind, and a model asked for a free-text label will
produce all four across thirty files. So the model chooses from these, and an
operator can correct it in review.

The lists come from the fourteen references tagged by hand plus the types the
collection brief is aiming at — see `docs/reference-library-plan.md` §8.
"""

from __future__ import annotations

# What the email is *for*. Ordered roughly by how often a shop sends one.
EMAIL_TYPES = (
    "sale",
    "launch",
    "newsletter",
    "collection",
    "gift-occasion",
    "early-access",
    "bundle-offer",
    "product-story",
    "browse-reminder",
    "cart-abandonment",
    "back-in-stock",
    "welcome",
    "post-purchase",
    "review-request",
    "transactional",
)

# What the brand sells. Coarse on purpose: the point is that a beauty brand's
# moodboard is not six bedding emails, not a taxonomy anybody could defend.
INDUSTRIES = (
    "home-textiles",
    "home-fragrance",
    "home-decor",
    "beauty",
    "apparel",
    "activewear",
    "accessories",
    "jewellery",
    "food",
    "supplements",
    "outdoor",
    "electronics",
    "pets",
    "kids",
    "other",
)

# The shape of the thing, coarser than `layout_id` and about composition
# rather than implementation.
LAYOUT_PATTERNS = (
    "hero-led",
    "grid-led",
    "stacked-cards",
    "editorial",
    "letter",
    "single-product",
    "code-box",
    "explainer",
    "collage",
)


# What a model is likely to call these things instead. Not an attempt at
# completeness — just the words that came back in testing and the obvious
# near-misses, so a correct answer in different words is not thrown away.
SYNONYMS = {
    "cosmetics": "beauty",
    "makeup": "beauty",
    "skincare": "beauty",
    "fragrance": "home-fragrance",
    "candles": "home-fragrance",
    "bedding": "home-textiles",
    "bath": "home-textiles",
    "linens": "home-textiles",
    "homeware": "home-decor",
    "furniture": "home-decor",
    "interiors": "home-decor",
    "clothing": "apparel",
    "fashion": "apparel",
    "fitness": "activewear",
    "sportswear": "activewear",
    "sports": "activewear",
    "beverage": "food",
    "drinks": "food",
    "snacks": "food",
    "grocery": "food",
    "vitamins": "supplements",
    "wellness": "supplements",
    "bags": "accessories",
    "watches": "jewellery",
    "promotion": "sale",
    "discount": "sale",
    "promo": "sale",
    "clearance": "sale",
    "new-arrival": "launch",
    "new-product": "launch",
    "product-launch": "launch",
    "announcement": "launch",
    "digest": "newsletter",
    "editorial": "newsletter",
    "story": "product-story",
    "gift": "gift-occasion",
    "seasonal": "gift-occasion",
    "holiday": "gift-occasion",
    "vip": "early-access",
    "presale": "early-access",
    "pre-sale": "early-access",
    "bundle": "bundle-offer",
    "mix-match": "bundle-offer",
    "abandoned-cart": "cart-abandonment",
    "restock": "back-in-stock",
    "onboarding": "welcome",
    "thank-you": "post-purchase",
    "receipt": "transactional",
    "grid": "grid-led",
    "hero": "hero-led",
    "cards": "stacked-cards",
    "text": "letter",
    "plain": "letter",
    "code": "code-box",
    "steps": "explainer",
    "mosaic": "collage",
}


def describe() -> str:
    """The vocabularies, for a prompt."""
    return "\n".join(
        [
            "# The tags",
            "",
            "Choose exactly one value from each list. If nothing fits, choose the",
            "closest and say why in `tag_note` — do not invent a new value.",
            "",
            f"**email_type**: {', '.join(EMAIL_TYPES)}",
            "",
            f"**industry**: {', '.join(INDUSTRIES)}",
            "",
            f"**layout_pattern**: {', '.join(LAYOUT_PATTERNS)}",
        ]
    )


def nearest(value: str, allowed: tuple[str, ...]) -> str:
    """Pull a returned tag onto the vocabulary, or empty if it is nowhere near.

    Empty is better than wrong: an untagged reference shows up in the review
    queue as something for a person to set, while a plausible-looking wrong
    tag is one nobody looks at twice.
    """
    cleaned = value.strip().lower().replace(" ", "-").replace("_", "-").removesuffix("s")
    # Two or fewer characters is not a tag. Without this, "" matched the first
    # value in the list by prefix — every untagged reference would have come
    # back as `home-textiles`, which is both wrong and the hardest kind of
    # wrong to notice, since it is also the commonest right answer today.
    if len(cleaned) < 3:
        return ""
    if cleaned in allowed:
        return cleaned
    if f"{cleaned}s" in allowed:
        return f"{cleaned}s"
    mapped = SYNONYMS.get(cleaned) or SYNONYMS.get(f"{cleaned}s")
    if mapped in allowed:
        return str(mapped)
    for candidate in allowed:
        if cleaned.startswith(candidate) or candidate.startswith(cleaned):
            return candidate
    return ""
