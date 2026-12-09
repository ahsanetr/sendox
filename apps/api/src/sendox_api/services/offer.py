"""Does this brief promise a discount it never names?

The December evaluation blocked nine emails of eleven, and twenty-seven of the
thirty-nine blockers were the same sentence: "the email states a discount that
nothing here can back up". The pattern behind it was always the same. The brief
says *an email for the sale on Duvet Covers*; the catalogue has no
`compare_at_price`, because the merchant set the sale up with a discount code;
so there is no figure anywhere — and the copywriter, asked for a sale email,
supplies one. 40% off. A number nobody can honour.

Two honest ways out, and this module exists to take the first:

1. **Ask.** One question, before anything is written: *what's the discount?*
   The answer is appended to the brief, which makes it the merchant's own
   statement — and `claim_check` accepts the brief as a source for exactly the
   claims it cannot otherwise check.
2. **Write it without figures.** A sale email that says the sale is on,
   without inventing a number, is a real email and sometimes the right one.

What this module will not do is let the third way happen quietly.

The detection is deliberately dumb — words and numbers, no model. A model
asked "does this imply a discount" would be right more often and would also
cost a call per draft, and the cases it would catch that this misses are ones
where the copywriter is unlikely to invent a figure anyway.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import structlog
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from sendox_api.models import Product
from sendox_api.services import claim_check, locale

log = structlog.get_logger(__name__)

# Words that promise money off, across the languages the evaluation set
# covers. Norwegian is here because two of the brands are Norwegian and
# "salg" is not a word an English list would catch.
SALE_WORDS = (
    "sale",
    "discount",
    "off",
    "reduced",
    "clearance",
    "deal",
    "offer",
    "promo",
    "save",
    "salg",
    "rabatt",
    "tilbud",
    "spar",
    "avslag",
    "utsalg",
    "kampanje",
)

# A figure that could be the discount. Either a percentage or an amount with
# a currency beside it — a bare number in "the sale on Shadow Palette 2" is
# part of a product name, not an offer.
FIGURE = re.compile(
    r"(\d+(?:[.,]\d+)?\s*%)|(%\s*\d+)|(\d+(?:[.,]\d+)?\s*(?:kr|nok|usd|gbp|eur|\$|£|€))"
    r"|((?:kr|nok|usd|gbp|eur|\$|£|€)\s*\d+)",
    re.IGNORECASE,
)

# "with no offer and no discount" is the evaluation's own newsletter brief,
# and it mentions a discount only to rule one out. Without this it was read as
# a sale and the merchant would have been asked how much their no-discount
# newsletter discounts by.
NOT_A_SALE = re.compile(
    r"\b(?:no|without|never|non[- ]?sale|ingen|uten)\b[^.;]{0,24}?\b"
    r"(?:sale|discount|offer|promo|deal|reduction|salg|rabatt|tilbud|kampanje)\b",
    re.IGNORECASE,
)

QUESTION = "What's the discount?"


@dataclass(frozen=True)
class Question:
    """One thing to ask before writing, and why it is being asked."""

    field: str
    ask: str
    why: str

    def as_dict(self) -> dict[str, str]:
        return {"field": self.field, "ask": self.ask, "why": self.why}


def mentions_a_sale(brief: str, found: locale.Locale | None = None) -> bool:
    """Whether the brief is asking for money off.

    Word-boundary matching, because "off" is in "coffee" and "offer" is in
    "offering", and a newsletter about coffee is not a sale.
    """
    # A brief that rules a discount out is not asking for one, however many
    # of these words it uses to say so. Checked before the words, because the
    # words are what the negation is made of.
    if NOT_A_SALE.search(brief) and not states_a_figure(brief):
        return False

    words = set(re.findall(r"[^\W\d_]+", brief.lower(), re.UNICODE))
    if words & set(SALE_WORDS):
        return True
    # The locale's own shapes for a reduction, where we know the locale. The
    # claim checker already keeps these per language — "40 % rabatt" and
    # "spar 200 kr" are its business, not a second word list's.
    patterns = claim_check.patterns_for(found)
    return bool(
        patterns.percent_off.search(brief)
        or patterns.amount_off.search(brief)
        or patterns.scope.search(brief)
    )


def states_a_figure(brief: str) -> bool:
    """Whether the brief says how much, in a form that could be an offer."""
    return bool(FIGURE.search(brief))


def catalogue_backs_a_discount(session: Session) -> bool:
    """Whether any product is actually marked down.

    `on_sale` is set from the shop's own `compare_at_price`, so this is the
    question "could an email quote a real reduction" rather than "is there a
    sale on" — which are different, and the difference is the whole problem.
    """
    return bool(
        session.execute(
            select(func.count()).select_from(Product).where(Product.on_sale.is_(True))
        ).scalar()
    )


def question_for(
    session: Session, brief: str, found: locale.Locale | None = None
) -> Question | None:
    """The one question worth asking before this brief is written, if any.

    None in three of the four cases: no sale implied, a figure already given,
    or a catalogue that can back one on its own. Only the fourth asks.
    """
    if not brief.strip() or not mentions_a_sale(brief, found):
        return None
    if states_a_figure(brief):
        return None
    if catalogue_backs_a_discount(session):
        return None

    log.info("offer.unstated", brief=brief[:120])
    return Question(
        field="discount",
        ask=QUESTION,
        why=(
            "This brief asks for a sale, and nothing here says how much: no figure in "
            "the brief, and no product in your catalogue has a former price to compare "
            "against. Tell us the discount and the email can state it. Leave it blank "
            "and the email will be written without figures rather than inventing one."
        ),
    )


# Said in the brief rather than left to the prompt. The copy prompt has
# always carried "do not invent a discount", and twenty-seven of the
# December evaluation's thirty-nine blockers were invented discounts: asked
# for a sale email and told not to invent, the model reconciles the two by
# inventing. The brief is the task, and this is where a constraint on the
# task is actually read.
NO_FIGURE_NOTE = (
    "No discount figure has been confirmed for this sale, so do not state any "
    "percentage, any amount off, any former price or any discount code. Say that "
    "the sale is on and let the products carry it."
)


def without_figures(brief: str) -> str:
    """The brief, with the merchant's "write it without a number" in it.

    Suppressing the question is not the same as answering it: the brief still
    asks for a sale email, and a sale email with nothing to quote is exactly
    the case where a figure gets invented.
    """
    return f"{brief.rstrip().rstrip('.')}. {NO_FIGURE_NOTE}"


def with_answer(brief: str, answer: str) -> str:
    """The brief, with what the merchant answered folded into it.

    Appended as their own sentence rather than stored in a field of its own,
    because that is what makes it evidence: `claim_check` treats the brief as
    a source for the claims it cannot otherwise check, and an answer kept
    somewhere else would have to be taught to it separately.
    """
    said = answer.strip()
    if not said:
        return brief
    return f"{brief.rstrip().rstrip('.')}. The discount is {said}."
