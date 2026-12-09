"""No source means no number: figures are stopped before the email, not after.

The claim checker finds an invented discount once the email exists, and by
then the only answers are "ask the merchant" or "block it". Nine evaluation
emails carried fifteen such questions between them, and every one was a figure
a model supplied because the sentence wanted one.

So the writers are held to the same evidence the checker uses, at the moment
they write. Three layers, each cheaper than the one before:

* **Told.** The prompt carries the rule and the figures that do have a source.
* **Asked again.** What comes back is read by the checker's own shape layer —
  prices, discounts, deadlines, stock, shipping — and anything unsourced goes
  back once, by name, to be written without.
* **Removed.** Whatever is still there has its sentence taken out. A model
  told twice and still inventing is not going to be persuaded a third time,
  and a shorter email is better than a false one.

It is the checker's verdict that decides, not a second opinion: the same
`claims_by_shape` and the same `verify`, so a figure this lets through is one
the checker would pass, and one it removes is one the merchant would have been
asked about.
"""

from __future__ import annotations

import re
from typing import Any

import structlog
from sqlalchemy.orm import Session

from sendox_api.services import claim_check

log = structlog.get_logger(__name__)

RULE = (
    "# Figures\n\n"
    "A price, a discount, a deadline, a stock level or a shipping threshold may be "
    "stated only if it is in the brief, in the catalogue above, or in the brand's own "
    "facts. **No source means no number.** If the sentence you want needs a figure "
    'you were not given, write the sentence without it: "the sale is on", not '
    '"up to 40% off"; "while it lasts", not "only 3 left"; no end date unless '
    "one was given. Do not calculate a percentage yourself. **Never write a "
    'placeholder** — no "[discount]", no "[date to be confirmed]", no brackets '
    "for somebody to fill in later. Nobody fills them in; they are sent as written."
)

# A gap left for somebody else: "[RABATT]", "[Vilkår for salget … fylles inn]".
# Told not to invent a figure, a model reaches for one of these instead, and
# three reached a built email. A personalisation token is `{first_name}`, in
# braces, and is not this.
_PLACEHOLDER = re.compile(r"\[[^\[\]{}]{2,120}\]")


class Guard:
    """One brand's evidence and patterns, ready to read text against."""

    def __init__(self, session: Session, tenant_id: Any, brief: str) -> None:
        from sendox_api.services import brand_profile

        self.evidence = claim_check.gather(session, brief=brief)
        self.patterns = claim_check.patterns_for(brand_profile.resolve_locale(session, tenant_id))

    def rule(self) -> str:
        """The rule, with the discounts the catalogue itself shows."""
        known = sorted(self.evidence.markdown_percents)
        if not known:
            return RULE + "\n\nThe catalogue shows no product as reduced."
        shown = ", ".join(f"{n}%" for n in known[:12])
        return (
            RULE + f"\n\nReductions the catalogue's own prices show: {shown}. The "
            f'largest is {max(known)}%, so "up to {max(known)}%" is the most that can be said.'
        )

    def unsourced(self, text: str) -> list[str]:
        """The figures in this text that nothing backs, as they were written."""
        if not text or not text.strip():
            return []
        claims = claim_check.claims_by_shape(text, patterns=self.patterns)
        return [
            finding.quote
            for finding in claim_check.verify(claim_check.dedupe(claims), self.evidence)
            if finding.quote
        ] + _PLACEHOLDER.findall(text)

    def clean(self, text: str) -> tuple[str, list[str]]:
        """`text` without the sentences that state an unsourced figure.

        If that would leave nothing, the text is returned as it was: an empty
        headline is a broken email, and the checker will put the figure to
        the merchant instead.
        """
        from sendox_api.services.validation import strike

        found = self.unsourced(text)
        if not found:
            return text, []
        out = text
        for quote in found:
            out = strike(out, quote)
        if not out.strip():
            # Unless what would be kept is itself a gap for somebody to fill:
            # "[RABATT]" as a whole eyebrow is better as no eyebrow.
            return ("", found) if _PLACEHOLDER.fullmatch(text.strip()) else (text, [])
        return out, found


def correction(found: list[str]) -> str:
    listed = "\n".join(f"- {quote}" for quote in dict.fromkeys(found))
    return (
        "# Your previous copy was rejected\n\n"
        "It states figures that are in no source — not the brief, not the catalogue, "
        "not the brand's facts:\n\n"
        f"{listed}\n\n"
        "Write it again without them. Do not replace them with other figures; say "
        "the thing without a number."
    )
