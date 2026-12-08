"""Tag the fourteen references by hand, once.

    uv run python scripts/backfill_reference_tags.py --check   # what would change
    uv run python scripts/backfill_reference_tags.py           # write it

`industry`, `email_type`, `layout_pattern` and `why_it_works` became columns
in a1c4e7b90d31. Everything already in the library predates them, and these
fourteen rows are the ground truth every later generated tag gets judged
against — so they are written out here by a person reading each email, not
derived by a model from a slug.

The tags come from each row's own `name`, `goal` and `notes`, which were
written while looking at the design. Where a judgement was needed it is
recorded in a comment beside the row rather than left for the next reader to
re-derive:

* **Flomel's candle promo is `sale`, not `gift`.** It has a seasonal gifting
  angle, but what it is *doing* is pushing a limited-time discount on a line.
* **`bosant-colour-story` is `product-story`, not `sale`.** It carries an
  offer line, but the email's work is making two colourways feel different.
* **`louvera-mix-match` is `bundle-offer`.** The mechanic is the content: the
  email exists to explain how two products combine.

`consent` is left **false** on all fourteen, which is deliberate and is not a
thing to quietly flip. These are other brands' marketing emails, collected as
design research; whether that is the same footing as a merchant permitting
their own email to be shown to other merchants is a question for a person,
and until it is answered nothing may read `consent` as a filter — if
selection started honouring it today the library would go dark.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass

from sqlalchemy import select

from sendox_api.config import Settings
from sendox_api.db import get_sessionmaker
from sendox_api.models import EmailTemplate


@dataclass(frozen=True)
class Tags:
    industry: str
    email_type: str
    layout_pattern: str
    source_brand: str
    why_it_works: str


# Bosant and Louvera both sell bedding, bath and home textiles; Flomel sells
# candles. Three brands, two industries, which is the finding rather than a
# gap in this file — see docs/reference-library-plan.md.
HOME_TEXTILES = "home-textiles"
HOME_FRAGRANCE = "home-fragrance"

BY_SLUG: dict[str, Tags] = {
    "bosant-archive-sale-colorways": Tags(
        HOME_TEXTILES,
        "sale",
        "grid-led",
        "Bosant",
        "A closing-out sale made navigable: one section per colourway, each with its own "
        "grid and its own button, so breadth reads as choice instead of as a wall.",
    ),
    "bosant-arkivsalg": Tags(
        HOME_TEXTILES,
        "sale",
        "grid-led",
        "Bosant",
        "A large range grouped by colour, with the disclaimer placed directly under the "
        "call to action where it cannot be mistaken for body copy.",
    ),
    "bosant-browse-reminder": Tags(
        HOME_TEXTILES,
        "browse-reminder",
        "single-product",
        "Bosant",
        "Answers hesitation with other customers rather than with a discount: the viewed "
        "product once, then alternating tinted bands of quotes.",
    ),
    "bosant-clearance-sale-color-grid": Tags(
        HOME_TEXTILES,
        "sale",
        "grid-led",
        "Bosant",
        "Urgency carried by breadth — what is still available before the deadline — with "
        "one button at the top and the variants repeating under it.",
    ),
    "bosant-colour-story": Tags(
        HOME_TEXTILES,
        # Not `sale`: there is an offer line, but the email's work is making a
        # choice between two colourways feel like a choice between two moods.
        "product-story",
        "editorial",
        "Bosant",
        "Sells a choice rather than a discount: one hero showing both colourways "
        "together, then a mood per colour in a photo-beside-panel band.",
    ),
    "bosant-multi-category-sale": Tags(
        HOME_TEXTILES,
        "sale",
        "grid-led",
        "Bosant",
        "Two collections under one discount, each given its own heading, photograph and "
        "variant grid so the sitewide offer still lands as specific things.",
    ),
    "bosant-multi-collection-sale": Tags(
        HOME_TEXTILES,
        "sale",
        "grid-led",
        "Bosant",
        "A thin incentive banner above the logo, the discount and code in the headline "
        "block, and the soft sell held back until after the hero.",
    ),
    "flomel-candle-collection-promo": Tags(
        HOME_FRAGRANCE,
        # Gifting is the angle; the discount is the mechanism.
        "sale",
        "grid-led",
        "Flomel",
        "The whole range lined up in one hero photograph, which does the work a list of "
        "scents would have done badly.",
    ),
    "louvera-black-month": Tags(
        HOME_TEXTILES,
        "sale",
        "stacked-cards",
        "Louvera",
        "A long sale email that stays readable by giving each product its own full-width "
        "row, with the badge, the swatches and both prices in the same place every time.",
    ),
    "louvera-early-access": Tags(
        HOME_TEXTILES,
        "early-access",
        "letter",
        "Louvera",
        "A letter rather than a layout: greeting, one paragraph, a bulleted list and a "
        "sign-off, with a single pill button and no product grid at all.",
    ),
    "louvera-farsdag": Tags(
        HOME_TEXTILES,
        "gift-occasion",
        "hero-led",
        "Louvera",
        "One strong photograph with the text set over it and the code in the button, then "
        "a two-product grid — the occasion carried by the picture, not by copy.",
    ),
    "louvera-mix-match": Tags(
        HOME_TEXTILES,
        # The mechanic is the content: the email exists to explain it.
        "bundle-offer",
        "explainer",
        "Louvera",
        "Explains a mechanic before selling it: two products joined by a '+', then three "
        "numbered steps in a dark band, then the products it applies to.",
    ),
    "louvera-sale-lifestyle": Tags(
        HOME_TEXTILES,
        "sale",
        "editorial",
        "Louvera",
        "A flat discount carried entirely by photography: lifestyle images alternating "
        "with two-up product rows, and a 'made to last' band before the close.",
    ),
    "louvera-vip-password": Tags(
        HOME_TEXTILES,
        "early-access",
        "code-box",
        "Louvera",
        "The code is the content: a white box holding it letter-spaced, an outlined button "
        "on the photograph, and numbered steps for using it.",
    ),
}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="report, write nothing")
    args = parser.parse_args()

    settings = Settings()
    written = skipped = missing = 0
    # An owner session, not `global_session`: the app role holds SELECT only on
    # `email_templates`, deliberately — the shared library is read-only to the
    # running application and is written by migrations and the operator path.
    # This is the same way `routers/admin.py` upserts a template.
    with get_sessionmaker(settings)() as session:
        rows = {
            row.slug: row
            for row in session.scalars(
                select(EmailTemplate).where(EmailTemplate.kind == "reference")
            )
        }

        for slug, tags in BY_SLUG.items():
            row = rows.get(slug)
            if row is None:
                print(f"  missing: {slug}")
                missing += 1
                continue
            already = (row.industry, row.email_type, row.layout_pattern) == (
                tags.industry,
                tags.email_type,
                tags.layout_pattern,
            )
            if already and row.why_it_works and row.source_brand:
                skipped += 1
                continue
            print(f"  {slug:34} {tags.industry:15} {tags.email_type:16} {tags.layout_pattern}")
            if not args.check:
                row.industry = tags.industry
                row.email_type = tags.email_type
                row.layout_pattern = tags.layout_pattern
                row.source_brand = tags.source_brand
                row.why_it_works = tags.why_it_works
                # `provenance` stays "curated" (its default) and `consent`
                # stays false. See this file's docstring: consent is a
                # decision, not a backfill.
            written += 1

        if not args.check:
            session.commit()

    untagged = [slug for slug in rows if slug not in BY_SLUG]
    print(
        f"\n{'would write' if args.check else 'written'}: {written} · "
        f"already tagged: {skipped} · named but absent: {missing}"
    )
    if untagged:
        print(f"references in the table with no entry here: {', '.join(sorted(untagged))}")


if __name__ == "__main__":
    main()
