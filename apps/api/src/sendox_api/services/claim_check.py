"""Does the email say anything that is not true? (scope M12 FE-1, FR23.22)

This is the check the module exists for. Everything else here improves an
email; this one decides whether it may be sent at all.

**Two layers, and the cheap one is not the fallback.** A regex pass finds the
claims whose *shape* gives them away — money, percentages off, stock counts,
deadlines — and it runs always. A model pass extracts the claims that have no
shape: a specification, a statement about how the brand operates, a comparison.
Both feed the same verifier. The regex layer is not a degraded mode: it catches
exactly the category of claim that costs a merchant money, and it catches it
without a network call, which means it cannot be unavailable at the moment it
matters.

**The model extracts; code decides.** The same split as the Design Agent, for a
stronger reason here. Asking a model "is this email truthful?" asks it to
grade its own homework with no data to grade against. Asking it "what factual
claims does this text make?" is a reading-comprehension task it is good at, and
leaves the verdict to a comparison against the Shopify tables, which is the
only place the truth lives.

**The merchant's word wins, a contradiction blocks, and the rest is a question.**
Three outcomes for a claim, decided by who could have known.

If the merchant said it — in the brief, in an answer, or by confirming it —
it passes, even where the catalogue does not show it yet: a sale that starts
on Friday is in nobody's price list on Tuesday. A `compare_at_price` above the
price is the shop saying the same thing in data, and backs a discount too.

If the data we hold says otherwise — a price that is not a catalogue price, a
"from" that is not the lowest, a count that does not add up — that is a
blocker. It is not unverified, it is wrong.

Everything else is a claim nobody gave us: a discount, a deadline, a stock
level, a promise. It used to be a blocker too, on the reasoning that the cost
of a wrong one is unbounded. But "we cannot tell" is not "this is false", and
treating it so stopped nine emails of eleven. It is now put to the one person
who knows, as `Please confirm`, with two answers: it is true, or take it out.

**Validation that could not run is not validation.** If the extractor cannot
reach the model, that is a blocker in its own right. FR23.21 says unvalidated
content is never sent, and an email that passed only half its checks is
unvalidated. Reporting it as clean would be the single most dangerous thing
this module could do.
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

import structlog
from sqlalchemy import select
from sqlalchemy.orm import Session

from sendox_api.clients import claude
from sendox_api.config import Settings
from sendox_api.models import BrandPage, BrandProfile, Collection, Product, PromptLog
from sendox_api.services import generation, locale, prompt_assembly, prompts, retrieval
from sendox_api.services.findings import Finding, Severity

log = structlog.get_logger(__name__)

AGENT = "claim-checker"

# Claim kinds whose truth this system holds no data about at all. Not "we
# looked and did not find it" — there is no table to look in.
#
# One source can still back them, and only one: the brief. A merchant who
# writes "30% off everything this weekend" is the authority on their own
# offer, and the catalogue frequently cannot corroborate it — a Shopify sale
# run through a discount code leaves `compare_at_price` untouched on every
# product. The December evaluation blocked nine emails of eleven and
# twenty-seven of the thirty-nine blockers were this one sentence, with the
# figure sitting in the brief the whole time.
#
# The figure still has to be *theirs*. `supports` requires every number in
# the claim to appear in the source sentence, so a brief saying "run a sale"
# backs "our sale is on" and refuses "40% off" — which is the line between
# quoting the merchant and inventing on their behalf.
UNHOLDABLE = {"discount", "deadline", "stock"}

# The label `gather` files the brief under.
BRIEF = "what you asked for"
# And the one a claim is filed under once the merchant has pressed Confirm on
# it. Both are the merchant speaking, and the merchant's word wins over the
# catalogue: a sale that starts on Friday is in nobody's price list on Tuesday.
CONFIRMED = "what you confirmed"
MERCHANT = (BRIEF, CONFIRMED)

# How "up to" is said. A discount claim with one of these in front of it is
# true when *something* is reduced by at least that much.
UP_TO = ("up to", "opptil", "inntil", "opp til", "bis zu", "jusqu", "hasta", "tot ")

# Kinds where an unsupported claim is a promise to a customer, so a blocker
# even though a page we have not crawled might have backed it up.
COMMERCIAL = {"price", "shipping", "guarantee", "count", "from_price", "scope"} | UNHOLDABLE

# A number with optional thousands separators, which must sit *between*
# digits. Written as its own fragment because `\d[\d,]*` — the obvious
# spelling — swallows the comma in "£199, ends Sunday" and quotes the claim
# back to the merchant with punctuation that is not part of it.
#
# Which character groups the thousands is a market's habit, not a fact about
# numbers: `1,299.00` in Britain, `1 299,00` in Norway — including the
# non-breaking spaces a storefront actually emits. Only `,` and `.` were
# accepted before, so "1 299 kr" was read as the price `299`, which is worse
# than reading nothing: the checker compares a number it invented against the
# catalogue and blocks a price the merchant does hold.
_GROUP = r"[ \u00a0\u202f.,]"
# Space within a line. `\s` would let a pattern run from one band of an email
# into the next.
_GAP = r"[^\S\n]+"
# A percentage standing alone. One hundred is what a thing is made of, never
# what is taken off it.
_BARE_PERCENT = r"(?<![\d.,])(?!100\s?%)\d+\s?%"
AMOUNT = rf"\d{{1,3}}(?:{_GROUP}\d{{3}})+(?:[.,]\d{{1,2}})?|\d+(?:[.,]\d{{1,2}})?"


@dataclass(frozen=True)
class Patterns:
    """The shapes a claim takes, for one brand's money and language.

    Built from the brand's locale rather than written out. The literals used
    to be `£$€` and GBP/USD/EUR, so a Norwegian shop's "499 kr" was not a
    money claim at all — the one check that exists to be right about money
    could not see any of it. The same held for every word: "40 % rabatt" and
    "gratis frakt" passed a checker that only knew "off" and "free shipping".
    """

    money: re.Pattern[str]
    percent_off: re.Pattern[str]
    amount_off: re.Pattern[str]
    stock: re.Pattern[str]
    deadline: re.Pattern[str]
    free_shipping: re.Pattern[str]
    # A number of things — "17 farger", "37 produkter". Arithmetic over the
    # catalogue, which the catalogue can answer and nothing was asking.
    count: re.Pattern[str]
    # "from 280 kr", which asserts a minimum. An exact price match passes it
    # whenever 280 is *a* price, even if something costs 199.
    from_price: re.Pattern[str]
    # "alle laken er redusert" — a claim about every one of them.
    scope: re.Pattern[str]


def _any(words: Iterable[str]) -> str:
    """An alternation over words, longest first so `kroner` beats `kr`."""
    ordered = sorted({word for word in words if word}, key=len, reverse=True)
    return "|".join(re.escape(word) for word in ordered)


def patterns_for(found: locale.Locale | None = None) -> Patterns:
    """The claim shapes for one brand.

    With no locale, every known currency and every language's words at once.
    Missing a claim is the dangerous failure — an unchecked discount reaches a
    customer — so not knowing the language matches *more*, never less.
    """
    money = found.money if found else None
    if money is not None:
        units = _any([*money.symbols, money.code, *money.words])
    else:
        units = _any([*locale.ALL_SYMBOLS, *locale.ALL_CODES])

    vocab = (
        locale.vocabulary_for(found.language)
        if found is not None and found.language
        else locale.every_vocabulary()
    )

    # A unit may lead ("$10") or trail ("499 kr"), and which it does is a
    # property of the market rather than of the email. Both are read: a false
    # positive costs a sentence of review, a miss costs a wrong price in
    # somebody's inbox.
    amount = rf"(?:{AMOUNT})"
    priced = rf"(?:(?:{units})\s?{amount}|{amount}\s?(?:{units})(?!\w))"
    discount = _any(vocab.discount)

    return Patterns(
        money=re.compile(priced, re.IGNORECASE),
        # Either order: "20% off" and "Spar 40 %" are the same claim.
        percent_off=re.compile(
            rf"(?:\d+\s?%\s*(?:{discount})|(?:{discount})\s+\d+\s?%)", re.IGNORECASE
        ),
        amount_off=re.compile(
            rf"(?:{priced}\s*(?:{discount})\b|(?:{discount})\s+{priced})", re.IGNORECASE
        ),
        # A count next to a counted word, or a state that stands alone.
        stock=re.compile(
            rf"(?:\d+\s+(?:{_any(vocab.stock_counted)})\b"
            rf"|\b(?:{_any(vocab.stock_counted)})\s+\d+"
            rf"|\b(?:{_any(vocab.stock_state)})\b)",
            re.IGNORECASE,
        ),
        # A lead and the moment it points at, with room for the word or two
        # between them ("ends this Friday"); or a time still to run; or a
        # phrase that is a deadline by itself.
        deadline=re.compile(
            rf"(?:\b(?:{_any(vocab.deadline_lead)})(?:\s+\w+){{0,2}}?"
            rf"\s+(?:{_any(vocab.deadline_point)})\b"
            rf"|\b(?:{_any(vocab.deadline_lead)})\s+\d{{1,2}}\b"
            rf"|\b\d+\s+(?:{_any(vocab.duration)})\s+(?:{_any(vocab.remaining)})\b"
            rf"|\b(?:{_any(vocab.deadline_phrase)})\b)",
            re.IGNORECASE,
        ),
        free_shipping=re.compile(
            rf"\b(?:{_any(vocab.free)})\s+(?:{_any(vocab.shipping)})\b", re.IGNORECASE
        ),
        count=re.compile(
            rf"\b\d+\s+(?:{_any([*vocab.colour_words, *vocab.product_words])})\b",
            re.IGNORECASE,
        ),
        from_price=re.compile(rf"\b(?:{_any(vocab.from_price)})\s+{priced}", re.IGNORECASE),
        # A scope word and a reduction within a few words of each other, in
        # either order: "alle laken er redusert", "50% på alle laken". The
        # window is bounded and cannot cross a full stop, because "alle" is a
        # common word: a sentence away from a discount it claims nothing
        # about one, and "alle våre produkter er laget i Norge. Vi har salg
        # på sovemasker." is two true sentences and no scope claim.
        #
        # Nor a line break, and the scope word must be a whole word. A built
        # email is read as its bands one under another, and three sale
        # emails were blocked for sentences nobody wrote: a heading ending
        # "…on sale" above a paragraph beginning "Alle fire gavesettene", and
        # "sale is on" above "From 9-pan everyday neutrals" — "every", found
        # inside "everyday", two bands away from the word it was paired with.
        # "20% off everything" is still one: the ending is allowed for, by
        # name, rather than by letting any word that starts "every" count.
        #
        # Nor a comma, and a bare "100 %" is never a reduction: "100 %
        # bambusviskose, strikk rundt hele" is what a sheet is made of and
        # where its elastic runs, and it blocked a launch email as a sale on
        # everything.
        scope=re.compile(
            rf"\b(?:(?:{_any(vocab.scope)})\b(?:{_GAP}[^\s.!?,;:]+){{0,5}}?{_GAP}(?:{discount}|{_any(vocab.sale)}|{_BARE_PERCENT})"
            rf"|(?:{discount}|{_any(vocab.sale)}|{_BARE_PERCENT})(?:{_GAP}[^\s.!?,;:]+){{0,5}}?{_GAP}(?:{_any(vocab.scope)})(?:thing|one)?\b)",
            re.IGNORECASE,
        ),
    )


def _timing() -> re.Pattern[str]:
    """Any language's word for when an offer runs, on its own.

    Wider than `deadline`, which wants a lead before the moment: a brief says
    "30% off this weekend", not "ends this weekend", and it has still said
    when.
    """
    vocab = locale.every_vocabulary()
    return re.compile(
        rf"\b(?:{_any([*vocab.deadline_point, *vocab.deadline_phrase, *vocab.deadline_lead])})\b",
        re.IGNORECASE,
    )


_TIMING = _timing()

# The locale-unknown patterns, kept as module constants because that is what
# this module has always exposed. They match a superset of the English-only
# versions they replace, so nothing caught before is missed now.
_DEFAULT = patterns_for(None)
MONEY = _DEFAULT.money
PERCENT_OFF = _DEFAULT.percent_off
AMOUNT_OFF = _DEFAULT.amount_off
STOCK = _DEFAULT.stock
DEADLINE = _DEFAULT.deadline
FREE_SHIPPING = _DEFAULT.free_shipping

# Money that follows one of these is a condition, not a product's price:
# "free delivery over 50 GBP" names a threshold, and checking 50 against the
# product catalogue blocks an email for a price nobody claimed. Found by the
# first run against a seeded store, which did exactly that.
THRESHOLD_BEFORE = re.compile(
    r"\b(?:over|above|under|below|spend|spending|from|minimum|min|up\s+to|worth)\s*$",
    re.IGNORECASE,
)
# How far back to look. Long enough for "orders over ", short enough that a
# nearby unrelated "from" cannot reach the next sentence's price.
THRESHOLD_WINDOW = 24

# Numbers written with thousands separators have to compare equal to the same
# number without them, or "20,000mm" never matches a description saying
# "20000mm" and every specification looks invented.
# `\b` after the three digits is wrong: in "20,000mm" there is no boundary
# between the last 0 and the m, so the comma survived, `normalise` turned it
# into a space, and the claim's own number became the two tokens "20" and
# "000mm". A negative lookahead for a fourth digit is what was meant.
THOUSANDS = re.compile(r"(?<=\d),(?=\d{3}(?!\d))")
NON_WORD = re.compile(r"[^a-z0-9%£$€.\s]")
SPACES = re.compile(r"\s+")
# Sentences, and the clause boundaries inside them that carry their own
# polarity. "We print the head of every shell, because most brands will not"
# is one sentence containing one positive claim and one negative one, and
# treating it as a single negated unit means the positive half supports
# nothing. Commas are deliberately not boundaries: they shred lists.
SENTENCE = re.compile(r"(?<=[.!?;])\s+|\s+(?:because|whereas|although)\s+", re.IGNORECASE)
NUMBER = re.compile(r"\d+(?:\.\d+)?")

# Words that carry no evidence. Dropped before comparing a claim to a source,
# because "the" appearing in both proves nothing and inflates every overlap.
STOPWORDS: frozenset[str] = frozenset(
    {
        "about",
        "after",
        "also",
        "another",
        "because",
        "been",
        "before",
        "being",
        "beyond",
        "both",
        "each",
        "else",
        "even",
        "ever",
        "every",
        "from",
        "have",
        "here",
        "into",
        "just",
        "like",
        "more",
        "most",
        "much",
        "must",
        "once",
        "only",
        "other",
        "over",
        "same",
        "some",
        "such",
        "than",
        "that",
        "their",
        "them",
        "then",
        "there",
        "these",
        "they",
        "this",
        "those",
        "through",
        "very",
        "what",
        "when",
        "where",
        "which",
        "while",
        "will",
        "with",
        "your",
        "yours",
        "ours",
        "it's",
        "its",
        "and",
        "but",
        "for",
        "are",
        "was",
        "were",
        "you",
        "our",
        "can",
        "all",
        "any",
        "has",
        "had",
        "not",
    }
)

# A word has to be at least this long to count as evidence. Short words match
# each other by accident once stems are allowed.
MIN_WORD = 4

# How much of a claim's substance a source sentence has to carry before it
# counts as supporting it. Not 1.0: a brand restating its own About page in an
# email is paraphrasing it, and demanding the exact string back is how every
# true sentence in a good email gets flagged. Not 0.5 either: half a sentence
# in common is two sentences about the same topic.
SUPPORT_RATIO = 0.7
# When the claim carries a number and the sentence carries the same one.
NUMBERED_SUPPORT_RATIO = 0.5

# Negation words, checked for parity between claim and sentence. Crude, and
# deliberately so — see `Evidence.supports`.
# Written without apostrophes as well as with: `normalise` strips the
# apostrophe, so "won't" arrives as the two tokens "won" and "t", and a list
# that only knows the apostrophised spelling never matches anything a person
# actually wrote.
NEGATIONS: frozenset[str] = frozenset(
    {
        "not",
        "never",
        "no",
        "none",
        "nothing",
        "without",
        "cannot",
        "dont",
        "doesnt",
        "wont",
        "cant",
        "isnt",
        "arent",
        "havent",
        "wouldnt",
    }
)


def normalise(text: str) -> str:
    """Lowercase, separators removed, punctuation to spaces — except the
    apostrophe, which is deleted.

    Deleted rather than spaced because "don't" has to survive as one token.
    Replacing it with a space gives "don" and "t", and the negation list then
    never matches a contraction, which is how most people write a negation.
    """
    lowered = THOUSANDS.sub("", text.lower()).replace("'", "").replace("\u2019", "")
    return SPACES.sub(" ", NON_WORD.sub(" ", lowered)).strip()


def _stem(word: str) -> str:
    """Crudest possible English stemming: drop a common inflection.

    Not a linguistics exercise. "printed" has to find "print" and "makes" has
    to find "make", and a real stemmer would be a dependency and a vocabulary
    argument for a gain this does not need.
    """
    for suffix in ("ing", "ed", "es", "s"):
        if len(word) > len(suffix) + 2 and word.endswith(suffix):
            return word[: -len(suffix)]
    return word


def content_words(text: str) -> set[str]:
    """Substantive words, with sentence punctuation taken off them.

    `normalise` keeps full stops so decimals survive, which means a word at
    the end of a sentence arrives as "head." and matches nothing.
    """
    words: set[str] = set()
    for raw in normalise(text).split():
        word = raw.strip(".")
        # Negations are excluded here and handled by the parity gate instead.
        # Counting them as substance made a claim's own "dont" an unmatched
        # content word, so "We dont run sales" failed to match "We do not run
        # sales" — penalised by the very word the two sentences agree on.
        if len(word) >= MIN_WORD and word not in STOPWORDS and word not in NEGATIONS:
            words.add(word)
    return words


def numbers_in(text: str) -> set[str]:
    """Every number in the text, separators removed and `420.00` read as `420`.

    Only *fractional* zeros are trimmed. Trimming them from an integer was the
    first version and it read 20000 as 2, which made "20,000mm hydrostatic
    head" and "2,000mm hydrostatic head" the same number — exactly the
    collapse the whole check exists to prevent, introduced by the code meant
    to prevent it.
    """
    return {
        (raw.rstrip("0").rstrip(".") or "0") if "." in raw else raw
        for raw in (match.group(0) for match in NUMBER.finditer(THOUSANDS.sub("", text)))
    }


def _negated(text: str) -> bool:
    return bool(NEGATIONS & set(normalise(text).split()))


@dataclass(frozen=True, slots=True)
class Sentence:
    """One sentence of the brand's own material, prepared for comparison.

    `flat` is the normalised form, and it is what a claim's words are matched
    against. Matching against the raw text was the first version: a claim word
    arrives already normalised, so "20000mm" was being looked for in a
    sentence that still said "20,000mm" and never found.
    """

    label: str
    text: str
    flat: str
    words: set[str]
    numbers: set[str]
    negated: bool

    @classmethod
    def build(cls, label: str, text: str) -> Sentence:
        return cls(
            label=label,
            text=text,
            flat=normalise(text),
            words=content_words(text),
            numbers=numbers_in(text),
            negated=_negated(text),
        )


@dataclass(frozen=True, slots=True)
class Claim:
    """One assertion the email makes, before anybody has checked it."""

    text: str
    kind: str
    where: str = "body"
    # What the extractor thought the claim was about, when it could say.
    subject: str = ""

    def as_log(self) -> dict[str, Any]:
        return {"text": self.text, "kind": self.kind, "where": self.where, "subject": self.subject}


@dataclass
class Evidence:
    """Everything this system can check a claim against.

    Built once per validation. The corpus is normalised on the way in, because
    every lookup normalises its needle and doing the haystack each time would
    be the same work repeated per claim.
    """

    prices: set[str] = field(default_factory=set)
    product_titles: set[str] = field(default_factory=set)
    # What the catalogue *adds up to*, for the claims an email calculates
    # rather than quotes. "17 farger" and "fra 280 kr" are both arithmetic
    # over these, and both used to pass unexamined — the first because no
    # pattern saw it, the second because 280 is a real price even when
    # something costs less.
    #
    # Counts are kept as sets of plausible answers rather than one number,
    # because a brand with 11 colours of one sheet and 6 of another can
    # truthfully say 11, 6 or 17.
    colour_counts: set[int] = field(default_factory=set)
    product_counts: set[int] = field(default_factory=set)
    cheapest: float | None = None
    # Each product's own lowest price. "Gavesett, fra 1.244 kr" is a claim
    # about the gift set, and it is true when the gift set starts there —
    # whatever a towel costs.
    product_lowest: set[str] = field(default_factory=set)
    # How many products are reduced, and how many there are. A claim that
    # *all* of something is on sale is true only when these agree.
    on_sale: int = 0
    stocked: int = 0
    # What the catalogue itself shows as reduced: each marked-down product's
    # reduction as a whole percentage, and as an amount. A `compare_at_price`
    # above the price is the shop saying "this is on sale" in the one place it
    # cannot be a figure of speech, so a discount claim that matches one is
    # sourced, not invented.
    markdown_percents: set[int] = field(default_factory=set)
    # The discount percentages the merchant's own brief names. Their offer is
    # theirs to state, and may be one the catalogue will not show until it
    # starts — or ever, when it runs through a discount code.
    stated_percents: set[str] = field(default_factory=set)
    # Whether the merchant's brief says when: "this weekend", "until Friday",
    # "siste sjanse". The email will say it again in its own language and its
    # own words — "kun denne helgen", "før helgen er omme" — and none of those
    # share a word with the brief.
    stated_timing: bool = False
    markdown_amounts: set[str] = field(default_factory=set)
    # Claims the merchant has confirmed, normalised, for the exact match: a
    # confirmed "40%" has no words in it for `supports` to count.
    confirmed: set[str] = field(default_factory=set)
    # The brand's own material, one sentence at a time. Sentences rather than
    # pages: a whole page's vocabulary will loosely support almost any claim
    # about the business, which is how a check like this quietly becomes a
    # rubber stamp.
    sentences: list[Sentence] = field(default_factory=list)

    def add(self, label: str, text: str) -> None:
        for raw in SENTENCE.split(text or ""):
            if raw.strip():
                self.sentences.append(Sentence.build(label, raw.strip()))

    def merchant_says(self, text: str) -> bool:
        """Did the merchant state this — in the brief, an answer, or by confirming it?

        A figure is theirs if it appears in their words: "40 % rabatt" is
        backed by a brief that says "40% off", though the two share no word.
        A claim with no figure — "ends Sunday", "nearly gone" — has to share
        its words instead.
        """
        if not text.strip():
            return False
        if normalise(text) in self.confirmed:
            return True
        wanted = numbers_in(text)
        if wanted:
            said: set[str] = set()
            for sentence in self.sentences:
                if sentence.label in MERCHANT:
                    said |= sentence.numbers
            return wanted <= said
        return self.supports(text, only=MERCHANT) is not None

    def marked_down_by(self, text: str) -> bool:
        """Is this discount one the catalogue's own prices show?"""
        if not self.markdown_percents and not self.markdown_amounts:
            return False
        lowered = text.lower()
        if "%" in text or "prosent" in lowered or "percent" in lowered:
            value = _figure(text)
            if value is None:
                return False
            wanted = round(value)
            # A point either way: 1 199 reduced to 839 is 30.03 % and nobody
            # is being misled by "30 %".
            if any(abs(wanted - real) <= 1 for real in self.markdown_percents):
                return True
            return any(word in lowered for word in UP_TO) and wanted <= max(
                self.markdown_percents, default=0
            )
        value = _figure(text)
        return value is not None and f"{value:.2f}" in self.markdown_amounts

    def supports(self, needle: str, *, only: str | tuple[str, ...] = "") -> str | None:
        """The source sentence that backs this claim, or nothing.

        Three gates, in increasing order of how often they fire.

        **Every number must match exactly.** This is the one that does the
        work. "20,000mm hydrostatic head" and "2,000mm hydrostatic head" share
        every word, and treating them as the same claim is precisely the
        mistake this module exists to prevent. A claim carrying a number the
        sentence does not carry is not supported by that sentence, whatever
        else they have in common.

        **Most of the claim's content words must be present**, stems allowed,
        at `SUPPORT_RATIO`. Exact string containment was the first version and
        it flagged every true sentence in a well-written email: an email
        restating the About page paraphrases it, and demanding the string back
        verbatim means only copy-paste passes.

        **Negation has to agree.** "We run sales" and "We do not run sales"
        share every content word. The check is word-level and therefore crude,
        which is why it is done per sentence rather than per page — at page
        scale some sentence always contains "not" and the gate stops meaning
        anything.

        What this does **not** do is entailment. It confirms the brand's own
        material is about the same thing, with the same numbers, in the same
        polarity. A claim that misstates a relationship between things the
        brand does say can still pass, which is one of the reasons a person
        reads the email afterwards and the verdict is `review` rather than
        `send`.
        """
        words = content_words(needle)
        if not words:
            return None
        numbers = numbers_in(needle)
        negated = _negated(needle)

        for sentence in self.sentences:
            # `only` restricts the search to one source. The discount, deadline
            # and stock kinds use it to ask a narrower question than "is this
            # anywhere in the brand's material": is it in what the merchant
            # actually asked for.
            if only and sentence.label not in ((only,) if isinstance(only, str) else only):
                continue
            if numbers and not numbers <= sentence.numbers:
                continue
            if negated != sentence.negated:
                continue
            hits = sum(1 for word in words if word in sentence.flat or _stem(word) in sentence.flat)
            # A figure is the strong half of a match. "Du har 30 dagers
            # returrett" and the shop's own "Vi har 30 dagers
            # returbetingelser" share the number and half the words, and the
            # other half is one compound noun inflected differently — a
            # paraphrase, in a language this has no stemmer for.
            needed = NUMBERED_SUPPORT_RATIO if numbers else SUPPORT_RATIO
            if hits / len(words) >= needed:
                return sentence.label
        return None

    def sells(self, subject: str) -> bool:
        """Is this a way of naming something in the catalogue?

        "Bademattene" is the shop's "BØLGESTEN™ badematte" in the plural, and
        "den runde matten" is its round one. A product claim is about whether
        the thing exists, and each of its words being most of a word in some
        title is enough to say it does.
        """
        words = content_words(subject)
        if not words:
            return False
        for title in self.product_titles:
            flat = normalise(title)
            if all(word[: max(4, len(word) - 2)] in flat for word in words):
                return True
        return False

    def counts(self, kind: str) -> set[int]:
        return self.colour_counts if kind == "colour" else self.product_counts

    def is_cheapest(self, amount: str) -> bool:
        """Is this where something starts? "From" says it is.

        The lowest price in the catalogue, or the lowest price of one
        product. The second reading was missing, so "the gift set, from
        1 244 kr" was blocked for a shop whose towels cost 798 — a true
        sentence about one product, refused for not being about all of them.
        """
        value = _figure(amount)
        if value is None:
            return False
        if self.cheapest is not None and abs(value - self.cheapest) < 0.005:
            return True
        return f"{value:.2f}" in self.product_lowest

    def everything_reduced(self) -> bool:
        return self.stocked > 0 and self.on_sale == self.stocked

    def has_price(self, amount: str) -> bool:
        # Read the way every other figure here is read, so that a market's
        # thousands separator — a comma, a point, a space — is one habit
        # understood in one place.
        value = _figure(amount)
        if value is None:
            return False
        return any(abs(value - known) < 0.005 for known in self._numeric_prices())

    def _numeric_prices(self) -> list[float]:
        values: list[float] = []
        for price in self.prices:
            try:
                values.append(float(price))
            except ValueError:
                continue
        return values


# How long a promotion read off a storefront is believed. Most run for a
# weekend or a week; past this, the site has to be read again.
PROMOTION_FRESH_DAYS = 5


def _counts_colours(text: str) -> bool:
    """Is this counting colours rather than products?

    Every language's colour words at once: the claim was found by whichever
    vocabulary matched it, and asking again which language that was would
    only be a second chance to get it wrong.
    """
    lowered = text.lower()
    return any(word in lowered for word in locale.every_vocabulary().colour_words)


def _figure(text: str) -> float | None:
    """The first number in a claim, as a number.

    Thousands separators are a market's habit — "1 299,50" and "1,299.50" are
    the same amount — so they are stripped before reading rather than parsed
    per locale.
    """
    cleaned = re.sub(r"[ \u00a0\u202f]", "", text)
    match = re.search(r"\d+(?:[.,]\d{3})*(?:[.,]\d{1,2})?", cleaned)
    if not match:
        return None
    raw = match.group(0)
    # "1.244 kr" is one thousand two hundred and forty-four: a point followed
    # by exactly three digits, every time, groups thousands. No price has
    # three decimal places, and reading this as 1.244 blocked five true
    # Norwegian prices as figures the catalogue had never heard of.
    if re.fullmatch(r"\d{1,3}(?:\.\d{3})+", raw):
        raw = raw.replace(".", "")
    # Whichever separator comes last is the decimal one, if either does.
    if "," in raw and "." in raw:
        raw = raw.replace(",", "") if raw.rindex(".") > raw.rindex(",") else raw.replace(".", "")
    raw = raw.replace(",", ".") if raw.count(",") == 1 and len(raw.split(",")[-1]) <= 2 else raw
    raw = raw.replace(",", "")
    try:
        return float(raw)
    except ValueError:
        return None


def _recently(read_at: object) -> bool:
    """Whether a crawl is recent enough for its promotions to still count."""
    from datetime import UTC, datetime, timedelta

    if not isinstance(read_at, str):
        return False
    try:
        when = datetime.fromisoformat(read_at)
    except ValueError:
        return False
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return datetime.now(UTC) - when <= timedelta(days=PROMOTION_FRESH_DAYS)


def gather(session: Session, brief: str = "", confirmed: Iterable[str] = ()) -> Evidence:
    """Everything the workspace holds that a claim could be true against.

    `brief` is what the merchant asked for, and it is a source like any other.
    A merchant who writes "30% off everything this weekend" has stated a fact
    about their own shop — they are the authority on their own offer, and the
    catalogue often cannot back it: a Shopify sale set up through a discount
    code leaves `compare_at_price` untouched on every product.

    Without this the December evaluation blocked nine emails of eleven, and
    twenty-seven of the thirty-nine blockers were one sentence: "the email
    states a discount that nothing here can back up". The discount was in the
    brief in most of those. Refusing to send what the merchant asked for,
    because we could not find their own words in their own catalogue, is the
    wrong kind of strict.

    What it does not do is let the *model* invent a figure. Only the brief's
    own words are evidence, so "30%" is backed when the brief says 30% and
    refused when the brief says "a sale".
    """
    evidence = Evidence()
    if brief.strip():
        evidence.add(BRIEF, brief)
        from sendox_api.services import figure_guard

        evidence.stated_percents = set(figure_guard.stated_percents(brief))
        evidence.stated_timing = bool(_TIMING.search(brief))
    for claim in confirmed:
        if claim and claim.strip():
            evidence.add(CONFIRMED, claim)
            evidence.confirmed.add(normalise(claim))

    families: dict[str, set[str]] = {}
    for product in session.scalars(select(Product)):
        evidence.product_titles.add(product.title)
        evidence.stocked += 1
        if product.on_sale:
            evidence.on_sale += 1
        if product.family_key and product.family_variant:
            families.setdefault(product.family_key, set()).add(product.family_variant.lower())
        variant_prices = [
            float(v["price"])
            for v in (product.variants or [])
            if isinstance(v, dict) and isinstance(v.get("price"), (int, float))
        ]
        for value in variant_prices:
            # A size or a colour that costs more is still a price of theirs.
            evidence.prices.add(f"{value:.2f}")
        lowest = min(
            [*variant_prices, *([product.price] if product.price is not None else [])], default=None
        )
        if lowest is not None:
            evidence.product_lowest.add(f"{lowest:.2f}")
        was = product.compare_at_price
        if product.price is not None and was and was > product.price:
            # What it used to cost is a price the email may quote (struck
            # through), and the gap is a discount the shop itself is showing.
            evidence.prices.add(f"{was:.2f}")
            evidence.markdown_percents.add(round((was - product.price) / was * 100))
            evidence.markdown_amounts.add(f"{was - product.price:.2f}")
        if product.price is not None:
            evidence.prices.add(f"{product.price:.2f}")
            evidence.cheapest = (
                product.price
                if evidence.cheapest is None
                else min(evidence.cheapest, product.price)
            )
        label = f"the {product.title} product record"
        # The title is its own sentence so that a claim naming the product
        # does not have to share vocabulary with the description as well.
        evidence.add(label, product.title)
        evidence.add(label, product.description or "")
        evidence.add(label, product.product_type or "")

    # What a count claim could truthfully be. A brand with eleven colours of
    # one sheet and six of another can say eleven, six, or seventeen, and all
    # three are true — so the answer is a set of sums rather than one number.
    for colours in families.values():
        evidence.colour_counts.add(len(colours))
    if families:
        evidence.colour_counts.add(len({c for group in families.values() for c in group}))
        evidence.colour_counts.add(sum(len(group) for group in families.values()))
    evidence.product_counts.add(evidence.stocked)
    for group in session.scalars(select(Collection)):
        # Both what the shop says the collection holds and what we read of
        # it: the agent is shown the first, so it must be allowed to say it.
        evidence.product_counts.add(group.product_count)
        evidence.product_counts.add(len(group.product_ids))

    for page in session.scalars(select(BrandPage)):
        if page.excluded_at is not None:
            continue
        evidence.add(f"your page “{page.title or page.url}”", page.text or "")

    profile = session.scalars(select(BrandProfile)).one_or_none()
    if profile:
        for answer in (profile.what_you_sell, profile.audience, profile.voice_notes):
            if answer and answer.strip():
                evidence.add("your own brand answers", answer)
        # The bar above the header is deleted from every page's text as site
        # furniture, so without this an email repeating the shop's own
        # free-shipping offer would be blocked as a claim nothing supports.
        facts = profile.site_facts or {}
        for line in facts.get("announcements") or []:
            if isinstance(line, str) and line.strip():
                evidence.add("the announcement bar on your site", line)
        # A promotion backs a claim only while it is plausibly still running.
        # After that, an email repeating it is promising a discount nobody
        # can see on the site any more, and that has to be stopped here.
        if _recently(facts.get("read_at")):
            for line in facts.get("promotions") or []:
                if isinstance(line, str) and line.strip():
                    evidence.add("a promotion on your site in the last few days", line)

    return evidence


# ------------------------------------------------------------ the regex layer


def claims_by_shape(
    text: str, where: str = "body", patterns: Patterns | None = None
) -> list[Claim]:
    """Claims whose form gives them away, found without a model.

    This layer exists so that the category of claim that costs real money — a
    price, a discount, a deadline, a stock count — is caught by something that
    cannot be unavailable. It is first, not second.
    """
    shapes = patterns or _DEFAULT
    found: list[Claim] = []
    seen: set[str] = set()

    def add(match: str, kind: str) -> None:
        key = f"{kind}:{match.lower().strip()}"
        if key in seen:
            return
        seen.add(key)
        found.append(Claim(text=match.strip(), kind=kind, where=where))

    # Discounts first: "£10 off" is money-shaped too, and the discount reading
    # is the dangerous one, so it must claim the string before MONEY sees it.
    for pattern, kind in ((shapes.percent_off, "discount"), (shapes.amount_off, "discount")):
        for match in pattern.finditer(text):
            add(match.group(0), kind)

    # A figure inside a stronger reading belongs to that reading. "£10 off"
    # is a discount, not a price; "from 280 kr" is a claim about the lowest
    # price, not a quote of one, and checking it as a quote is what let it
    # pass while something cost less.
    stronger = [
        match.group(0).lower()
        for pattern in (shapes.amount_off, shapes.from_price)
        for match in pattern.finditer(text)
    ]
    for match in shapes.money.finditer(text):
        if any(match.group(0).lower() in span for span in stronger):
            continue
        before = text[max(0, match.start() - THRESHOLD_WINDOW) : match.start()]
        if THRESHOLD_BEFORE.search(before):
            # A condition on an offer, not a price. The model layer reads the
            # whole sentence and classifies it — usually as shipping — and
            # second-guessing that with a catalogue lookup is how "free
            # delivery over 50 GBP" gets blocked as an invented price.
            continue
        add(match.group(0), "price")

    for pattern, kind in (
        (shapes.stock, "stock"),
        (shapes.deadline, "deadline"),
        (shapes.free_shipping, "shipping"),
        # Derived claims: not quoted from the catalogue but calculated from
        # it, which makes them checkable arithmetic rather than prose.
        (shapes.count, "count"),
        (shapes.from_price, "from_price"),
        (shapes.scope, "scope"),
    ):
        for match in pattern.finditer(text):
            add(match.group(0), kind)

    return found


# ------------------------------------------------------------ the model layer


async def extract(
    settings: Settings,
    session: Session,
    tenant_id: uuid.UUID,
    *,
    copy: str,
    requested_by: uuid.UUID | None = None,
) -> tuple[list[Claim], PromptLog | None, str | None]:
    """Ask the model what this text asserts. Returns (claims, log, error).

    The error is returned rather than raised because the caller needs to turn
    it into a blocker and carry on: a validation that cannot complete must say
    so loudly, not vanish.
    """
    if not claude.is_configured(settings):
        return [], None, "no model is configured, so only shape-based claims were checked"

    assembled = prompt_assembly.assemble(
        prompts.get("email.claims"),
        brand_context="",
        retrieved=retrieval.RetrievalResult(query=""),
        brief="",
        copy=copy,
        schema=prompts.EMAIL_CLAIMS_SCHEMA,
    )
    try:
        row, text = await generation.run(
            settings,
            session,
            tenant_id,
            agent=AGENT,
            assembled=assembled,
            requested_by=requested_by,
            readable=parse_claims,
        )
    except generation.GenerationUnavailable as exc:
        return (
            [],
            None,
            f"the model was unavailable, so only shape-based claims were checked: {exc}",
        )

    try:
        return parse_claims(text), row, None
    except ValueError as exc:
        log.warning("claim_check.unparseable", tenant=str(tenant_id), error=str(exc))
        return [], row, f"the model's claim list could not be read: {exc}"


def parse_claims(text: str) -> list[Claim]:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.split("```")[1]
        if cleaned.startswith("json"):
            cleaned = cleaned[4:]
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start == -1 or end == -1:
        raise ValueError(f"no JSON object in the reply: {text[:200]}")
    raw: dict[str, Any] = json.loads(cleaned[start : end + 1])

    claims: list[Claim] = []
    for entry in raw.get("claims") or []:
        if not isinstance(entry, dict):
            continue
        body = str(entry.get("text") or "").strip()
        if not body:
            continue
        claims.append(
            Claim(
                text=body,
                kind=str(entry.get("kind") or "other").strip().lower(),
                where=str(entry.get("where") or "body").strip(),
                subject=str(entry.get("subject") or "").strip(),
            )
        )
    return claims


# ------------------------------------------------------------- the verdict


def dedupe(claims: list[Claim]) -> list[Claim]:
    """Collapse claims that are the same assertion read twice.

    Both layers look at the same text, so they overlap by design — "30% off"
    from the shape pass sits inside "Take 30% off the Ridgeline Parka this
    week" from the model. Reporting both means a reviewer counts eleven
    problems where there are six, and a findings list that inflates itself is
    a findings list that gets skimmed.

    Nesting is resolved by kind, and the rule is not arbitrary:

    - **Same kind, one inside the other → keep the shorter.** Both readings
      agree on what the claim is, and the shorter text is the tighter quote to
      put in front of a person.
    - **Different kinds → keep the longer.** The longer claim is the one that
      saw the context. "50 GBP" is money-shaped and the shape pass calls it a
      price, but inside "free delivery over 50 GBP in the UK" it is a shipping
      threshold, and checking it against the product catalogue would block an
      email for a price that was never claimed.
    """
    ranked = sorted(claims, key=lambda claim: len(claim.text), reverse=True)
    kept: list[Claim] = []
    for claim in ranked:
        body = normalise(claim.text)
        if not body:
            continue
        replaced = False
        drop = False
        for index, existing in enumerate(kept):
            other = normalise(existing.text)
            if body == other:
                drop = True
                break
            if body in other:
                # `existing` is the longer one, already kept.
                if existing.kind == claim.kind:
                    kept[index] = claim  # same reading, tighter quote
                    replaced = True
                else:
                    drop = True
                break
        if not drop and not replaced:
            kept.append(claim)
    return kept


def verify(claims: list[Claim], evidence: Evidence) -> list[Finding]:
    """Check each claim against the data, and say what happened to it.

    A supported claim produces no finding. Silence is the right output for
    "this is true" — a list where most entries are confirmations is a list
    nobody scans for the one that is not.
    """
    findings: list[Finding] = []
    for claim in claims:
        finding = _verify_one(claim, evidence)
        if finding is not None:
            findings.append(finding)
    return findings


def _verify_one(claim: Claim, evidence: Evidence) -> Finding | None:
    """Check one claim against the evidence, by the kind the extractor gave it.

    A `price` claim carrying no number is not a price claim this can check —
    "what you see is what it costs" is a statement about pricing *policy*, and
    running it through the catalogue comparison reports that a price which was
    never quoted is not in the price list. Found on a live run, where it
    blocked an email whose only sin was a turn of phrase. Those fall through
    to the ordinary evidence check, where they belong.
    """
    # The merchant's word comes first, for every kind. If they said it — in
    # the brief, in an answer, or by confirming it on an earlier pass — it is
    # theirs to say, even where the catalogue does not show it yet.
    if evidence.merchant_says(claim.text) or evidence.merchant_says(claim.subject):
        return None

    # The merchant's own offer, restated with other numbers beside it: "30 %
    # på alle putetrekk, to i hver pakke" names a figure the brief does not —
    # the two — and used to fall through to "a discount you did not give us"
    # for a discount they had given us. What matters for an offer is the
    # percentage, and that is theirs.
    if claim.kind in ("discount", "scope") and evidence.stated_percents:
        from sendox_api.services import figure_guard

        named = set(figure_guard.stated_percents(claim.text))
        if named and named <= evidence.stated_percents:
            return None

    # The merchant's own timing, restated. A brief that says "this weekend"
    # has given the deadline, and "Kun denne helgen" is that deadline in the
    # brand's language: three of these on one email locked its approval for
    # words the merchant had typed themselves. Only where the email adds no
    # figure of its own — a date or an hour the brief does not name is still
    # the email's claim, and is still asked about.
    if claim.kind == "deadline" and evidence.stated_timing:
        theirs: set[str] = set()
        for sentence in evidence.sentences:
            if sentence.label in MERCHANT:
                theirs |= sentence.numbers
        if numbers_in(claim.text) <= theirs:
            return None

    if claim.kind in UNHOLDABLE:
        if claim.kind == "discount" and evidence.marked_down_by(claim.text):
            return None
        # A sale stated without a figure — "the gift sets are reduced" — is
        # true when the catalogue shows things reduced, and says no more
        # than that.
        if claim.kind == "discount" and not numbers_in(claim.text) and evidence.on_sale > 0:
            return None
        # The brand's own pages are a source too: its returns deadline, its
        # "limited edition", its "we do not run sales". These kinds were held
        # to the brief alone, so a sentence copied from the shop's own policy
        # page was put to the merchant as if a model had made it up. A
        # promotion read off the site is still only believed while fresh —
        # `gather` leaves a stale one out.
        if evidence.supports(claim.text) or (claim.subject and evidence.supports(claim.subject)):
            return None
        return Finding(
            check="claim",
            severity=Severity.CONFIRM,
            kind=claim.kind,
            summary=f"Please confirm: the email states a {claim.kind} you did not give us.",
            detail=(
                f"Nothing here states this {claim.kind} — not your brief, not your "
                "catalogue's prices. If it is right, confirm it and it becomes your "
                "statement; if it is not, remove it."
            ),
            quote=claim.text,
            where=claim.where,
        )

    if claim.kind == "count":
        # Which kind of thing is being counted decides what to count it
        # against. The words come from the locale, so a Norwegian "17 farger"
        # is read the same way as "17 colours".
        kind = "colour" if _counts_colours(claim.text) else "product"
        wanted = _figure(claim.text)
        known = evidence.counts(kind)
        if wanted is not None and int(wanted) in known:
            return None
        return Finding(
            check="claim",
            severity=Severity.BLOCKER,
            kind=claim.kind,
            summary="The email states a number that the catalogue does not add up to.",
            detail=(
                f"Counted the {kind}s in your catalogue and got "
                + (", ".join(str(n) for n in sorted(known)) if known else "nothing")
                + ". A number a customer can check is a number that has to be right."
            ),
            quote=claim.text,
            where=claim.where,
        )

    if claim.kind == "from_price":
        if evidence.is_cheapest(claim.text):
            return None
        cheapest = evidence.cheapest
        return Finding(
            check="claim",
            severity=Severity.BLOCKER,
            kind=claim.kind,
            summary='"From" promises the lowest price, and this is not it.',
            detail=(
                (f"The cheapest product in your catalogue is {cheapest:.2f}. " if cheapest else "")
                + "An exact price match would have passed this: the figure is a real price, "
                "it is just not the lowest one, which is what the word claims."
            ),
            quote=claim.text,
            where=claim.where,
        )

    if claim.kind == "scope":
        if evidence.everything_reduced():
            return None
        return Finding(
            check="claim",
            severity=Severity.BLOCKER,
            kind=claim.kind,
            summary="The email says everything is reduced, and not everything is.",
            detail=(
                f"{evidence.on_sale} of {evidence.stocked} products in your catalogue are "
                "reduced. Either narrow the sentence to what is actually on offer, or "
                "say which range it applies to."
            ),
            quote=claim.text,
            where=claim.where,
        )

    if claim.kind == "price" and numbers_in(claim.text):
        if evidence.has_price(claim.text):
            return None
        # The model layer hands over whole sentences: "Luxe Sateen: 107.40
        # USD (was 259.00, 59% off)." Read as one amount that is every digit
        # in the sentence run together, which is a price nobody has — so six
        # true prices were blocked. A sentence is judged by the figures in
        # it, each by its own kind.
        parts = [part for part in claims_by_shape(claim.text) if part.text != claim.text]
        if parts:
            for part in parts:
                finding = _verify_one(part, evidence)
                if finding is not None:
                    return finding
            return None
        return Finding(
            check="claim",
            severity=Severity.BLOCKER,
            kind=claim.kind,
            summary="A price in the email is not a price in your catalogue.",
            detail=(
                "Checked against every product price imported from the store. "
                + (
                    "The catalogue has: " + ", ".join(sorted(evidence.prices)[:6])
                    if evidence.prices
                    else "No product prices have been imported."
                )
            ),
            quote=claim.text,
            where=claim.where,
        )

    if claim.kind == "product":
        subject = claim.subject or claim.text
        if subject in evidence.product_titles or evidence.supports(subject):
            return None
        if evidence.sells(subject):
            return None
        return Finding(
            check="claim",
            severity=Severity.CONFIRM,
            kind=claim.kind,
            summary="Please confirm: the email names a product that is not in your catalogue.",
            detail=(
                "Checked against every product title imported from the store. If it "
                "is a product of yours that has not been imported yet, confirm it; "
                "otherwise remove it."
            ),
            quote=subject,
            where=claim.where,
        )

    source = evidence.supports(claim.text) or (
        evidence.supports(claim.subject) if claim.subject else None
    )
    if source is not None:
        return None

    # A commercial promise is a blocker because acting on it costs a customer
    # or a merchant money. A *price* claim with no figure in it — "what you
    # see is what it costs" — promises nothing specific, so there is nothing
    # for a reader to be misled by and nothing for us to check. It is a
    # judgement call, which is what a warning is for.
    commercial = claim.kind in COMMERCIAL and not (
        claim.kind == "price" and not numbers_in(claim.text)
    )
    return Finding(
        check="claim",
        severity=Severity.CONFIRM if commercial else Severity.WARNING,
        kind=claim.kind,
        summary=(
            f"Please confirm: a {claim.kind} claim is not in anything you have given us."
            if commercial
            else "A statement in the email is not sourced to anything we hold."
        ),
        detail=(
            "Checked against your product records, your crawled pages and your own "
            "brand answers. "
            + (
                "A promise like this reaching a customer is the merchant's to make, not "
                "the agent's — confirm it or remove it."
                if commercial
                else "It may well be true — it is simply not something we can confirm, "
                "so a person should."
            )
        ),
        quote=claim.text,
        where=claim.where,
    )


def offer_note(evidence: Evidence) -> Finding | None:
    """A line of information when the merchant's offer is not the catalogue's.

    Not a question and not a problem. The merchant said thirty percent and
    the catalogue shows products marked down by twenty-nine and sixty-four:
    the offer may not have started, may run through a code, or may be on
    top. They are told what the catalogue shows, once, in case it is news,
    and nothing waits on an answer.
    """
    stated, shown = evidence.stated_percents, sorted(evidence.markdown_percents)
    if not stated or not shown or {str(n) for n in shown} == stated:
        return None
    span = f"{shown[0]}%" if shown[0] == shown[-1] else f"{shown[0]}\u2013{shown[-1]}%"
    yours = " / ".join(f"{n}%" for n in sorted(stated, key=float))
    return Finding(
        check="claim",
        severity=Severity.NOTE,
        kind="offer",
        summary=f"Your offer is {yours}; the catalogue shows {span} off.",
        detail=(
            "The email states your offer as you gave it and shows current prices "
            "without crossed-out ones beside them. Nothing to do unless that is a surprise."
        ),
        quote="",
        where="body",
    )


def score(findings: list[Finding]) -> float:
    """0 to 1, how much of what the email asserts can be stood behind.

    A blocker costs half, a claim waiting on the merchant a quarter, and a
    warning a tenth. The scale is coarse deliberately: a factual score of 0.73 would
    imply a precision this cannot have, and the number that matters — can this
    be sent — is carried by the severities, not by this.
    """
    cost = {Severity.BLOCKER: 0.5, Severity.CONFIRM: 0.25, Severity.NOTE: 0.0}
    penalty = sum(
        cost.get(finding.severity, 0.1) for finding in findings if finding.check == "claim"
    )
    return max(0.0, 1.0 - penalty)
