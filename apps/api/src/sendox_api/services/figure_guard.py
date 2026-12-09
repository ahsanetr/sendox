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

# A percentage, as a merchant types one: "30%", "30 %", "30,5%".
_PERCENT = re.compile(r"(\d+(?:[.,]\d+)?)\s*%")

_HEDGED = re.compile(
    r"\b(?:" + "|".join(re.escape(word.strip()) for word in claim_check.UP_TO) + r")\s+"
    r"(\d+(?:[.,]\d+)?\s?%)",
    re.IGNORECASE,
)

# What is said instead of the catalogue's reductions when the merchant has
# named the offer. The studio test that found this: the brief said "30% off
# all putetrekk this weekend", the catalogue happened to show markdowns of up
# to 64%, the prompt told the writer that 64% was "the most that can be
# said" — and every subject line said "opptil 64%", with a note explaining
# that the brief's figure had been corrected.
STATED = (
    "# The offer\n\n"
    "The merchant has stated the offer: **{offer}**. That is the offer, exactly as "
    "stated, and it is the source of truth even where the catalogue shows other "
    "prices or reductions — it may start later than today, or not be in the "
    "catalogue at all. Use that figure in the subject lines, the preheader and the "
    'body. Do not replace it, do not correct it, do not put "up to" in front of it '
    "unless the merchant did, and do not mention any other discount percentage."
)


class Guard:
    """One brand's evidence and patterns, ready to read text against."""

    def __init__(self, session: Session, tenant_id: Any, brief: str) -> None:
        from sendox_api.services import brand_profile

        self.evidence = claim_check.gather(session, brief=brief)
        self.patterns = claim_check.patterns_for(brand_profile.resolve_locale(session, tenant_id))
        self.stated = stated_percents(brief)

    def rule(self) -> str:
        """The rule, with the discounts the catalogue itself shows."""
        if self.stated:
            return RULE + "\n\n" + STATED.format(offer=" / ".join(f"{n}%" for n in self.stated))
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
        return (
            [
                finding.quote
                for finding in claim_check.verify(claim_check.dedupe(claims), self.evidence)
                if finding.quote
            ]
            + self._other_offers(text)
            + _PLACEHOLDER.findall(text)
        )

    def _discounts(self, text: str) -> list[str]:
        """Every discount in the text, in the shop's language or any other.

        A Norwegian shop's email says "64% av" in one line and "64% off" in
        the next often enough that reading only for the first would leave
        the second standing.
        """
        found: list[str] = []
        for patterns in (self.patterns, claim_check.patterns_for(None)):
            for claim in claim_check.claims_by_shape(text, patterns=patterns):
                if claim.kind == "discount" and claim.text not in found:
                    found.append(claim.text)
        # And a hedged percentage, whatever follows it. "Opptil 64% av" is
        # how the studio's subject lines said it, and "av" is not in the
        # checker's discount words because it is also the word for "of".
        # With "up to" in front, a percentage is not a composition.
        for match in _HEDGED.finditer(text):
            if not any(match.group(1) in quote for quote in found):
                found.append(match.group(1))
        return found

    def _other_offers(self, text: str) -> list[str]:
        """Discount percentages that are not the one the merchant stated.

        The checker would pass "up to 64% off" when the catalogue's prices
        show it. But a merchant who said 30% is running a 30% sale, and an
        email advertising 64% beside it is advertising a different one.
        """
        if not self.stated:
            return []
        return [
            quote
            for quote in self._discounts(text)
            if (said := _PERCENT.findall(quote))
            and not any(_number(n) in self.stated for n in said)
        ]

    def restate(self, text: str) -> str:
        """`text`, with any other discount percentage put back to the merchant's.

        Only when the merchant named exactly one: with two there is no
        knowing which was meant, and the sentence is taken out instead.
        "opptil 64% av" becomes "30% av" — the "up to" goes with the figure
        it was hedging.
        """
        if len(self.stated) != 1 or not text:
            return text
        offer = f"{self.stated[0]}%"
        out = text
        for quote in self._discounts(text):
            said = _PERCENT.findall(quote)
            if not said or any(_number(n) in self.stated for n in said):
                continue
            out = out.replace(quote, _PERCENT.sub(offer, quote))
        if out == text:
            return text
        # The hedge goes with the figure it was hedging, wherever it sat:
        # before the claim ("opptil 64% av") or inside it ("up to 64% off").
        hedges = "|".join(re.escape(word.strip()) for word in claim_check.UP_TO)
        out = re.sub(rf"\b(?:{hedges})\s+(?={re.escape(offer)})", "", out, flags=re.IGNORECASE)
        if text[:1].isupper():
            out = out[:1].upper() + out[1:]
        return out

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


def _number(text: str) -> str:
    """ "30", "30.0" and "30,0" are the same percentage."""
    value = float(text.replace(",", "."))
    return str(int(value)) if value == int(value) else str(value)


def stated_percents(brief: str) -> list[str]:
    """The discount percentages the merchant's own words name, in order."""
    return list(dict.fromkeys(_number(n) for n in _PERCENT.findall(brief or "")))


def restate_within(value: Any, guard: Guard) -> Any:
    """`restate`, through whatever shape the copy is held in."""
    if isinstance(value, str):
        return guard.restate(value)
    if isinstance(value, list):
        return [restate_within(item, guard) for item in value]
    if isinstance(value, dict):
        return {key: restate_within(item, guard) for key, item in value.items()}
    return value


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
