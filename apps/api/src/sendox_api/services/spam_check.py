"""Deliverability and compliance checks on the finished copy (M12 FE-3, FE-4).

Two checks live together here because they ask the same question in different
registers: is there language in this email that will get it filtered, or that
we must not send at all.

**A spam word in the brand's own voice is not a spam word.** This is the part
every naive implementation gets wrong. A list that flags "free shipping" is
useless to a store that offers free shipping, and worse than useless — the
merchant learns the checker is wrong about their business and stops reading it.
So every lexicon hit is cross-referenced against the brand's own crawled copy,
and a phrase the brand itself uses is downgraded to a note that says so. The
cost of that lookup is one substring search over text we already hold.

**Structure matters more than vocabulary.** Filters in 2026 weigh shouting,
punctuation and link density far above any individual word, and those are
things we can measure exactly rather than guess at. A single `FREE!!!` does
more damage than three careful uses of "offer".

**The compliance half is small and absolute.** Profanity and regulated claims
— medical, financial, claims aimed at children — are blockers regardless of
score, because the question is not deliverability, it is whether sending this
is allowed. The list is deliberately short: a long list of sensitive topics
assembled by guesswork produces false positives on a brand that sells, say,
first-aid kits, and a compliance check nobody trusts is a compliance check
nobody keeps.

Scope note: FE-8's SMS and WhatsApp compliance is R3 and deliberately absent.
Those rules are channel-specific (segment counts, mandatory opt-out wording,
Meta's template categories) and writing half of them now would mean writing
them twice.
"""

from __future__ import annotations

import re

from sendox_api.services.findings import Finding, Severity

# Phrases that cost deliverability, with what each one costs. The weights are
# relative to each other, not absolute: what matters is that "risk-free" is
# worse than "offer", and the total is turned into a score by `score`.
#
# Kept short and specific. A 400-word lexicon scraped from a blog post fires on
# ordinary English and teaches people to ignore it.
LEXICON: dict[str, int] = {
    "act now": 3,
    "apply now": 2,
    "be your own boss": 3,
    "buy direct": 2,
    "cash bonus": 3,
    "cheap": 2,
    "click here": 3,
    "congratulations": 2,
    "credit card offers": 3,
    "double your": 3,
    "earn extra cash": 3,
    "eliminate debt": 3,
    "exclusive deal": 1,
    "extra income": 3,
    "fast cash": 3,
    "financial freedom": 3,
    "for free": 1,
    "free access": 2,
    "free gift": 2,
    "free money": 3,
    "free trial": 1,
    "get paid": 2,
    "guaranteed": 2,
    "increase sales": 2,
    "limited time": 1,
    "lowest price": 2,
    "make money": 3,
    "no catch": 2,
    "no credit check": 3,
    "no obligation": 2,
    "no strings attached": 2,
    "once in a lifetime": 2,
    "order now": 2,
    "risk-free": 3,
    "satisfaction guaranteed": 2,
    "special promotion": 1,
    "this won't last": 2,
    "urgent": 2,
    "what are you waiting for": 2,
    "while supplies last": 1,
    "winner": 2,
    "you have been selected": 3,
}

# Absolute. Not a deliverability question.
PROFANITY: frozenset[str] = frozenset(
    {"fuck", "fucking", "shit", "bastard", "bitch", "cunt", "wanker", "arsehole"}
)

# Claims a marketing email for an e-commerce brand may not make without
# evidence this system does not hold and cannot check. Each is a regex because
# the shape matters — "cures" alone is fine in "cures leather".
REGULATED: tuple[tuple[str, str, str], ...] = (
    (
        r"\b(cure[sd]?|treats?|prevents?|heals?)\s+(your\s+)?(\w+\s+)?"
        r"(cancer|disease|illness|depression|anxiety|diabetes|arthritis|covid)",
        "medical",
        "a health claim. Claiming a product treats or prevents a condition is "
        "regulated advertising in every market this would send to.",
    ),
    (
        r"\b(clinically|medically|doctor|dermatologist)[\s-]?(proven|recommended|approved)\b",
        "medical",
        "a clinical endorsement. It needs evidence on file, and none is held here.",
    ),
    (
        r"\b(guaranteed|risk[\s-]free)\s+(returns?|profits?|income|investment)\b",
        "financial",
        "a financial-return promise, which is regulated and cannot be substantiated here.",
    ),
    (
        r"\b(lose|burn)\s+\d+\s*(kg|lbs?|pounds|stone)\b",
        "health",
        "a quantified weight-loss claim, which needs evidence this system does not hold.",
    ),
)

# A word is shouting if it is all caps and longer than an acronym — and not
# half of a hyphenated name. "OEKO-TEX" is a certificate, written the way its
# owner writes it, and it was flagged as shouting on every email that
# mentioned the one thing a bedding brand most wants to mention.
SHOUTING = re.compile(r"(?<![\w-])[A-Z]{4,}(?![\w-])")

# Names that are capitals because that is their name. Standards and
# certificates a shop states as fact; none of them is emphasis.
PROPER_CAPITALS = frozenset(
    {"OEKO", "GOTS", "REACH", "HEPA", "BSCI", "LEED", "OCS", "GRS", "FSC", "ISO"}
)
EXCLAMATIONS = re.compile(r"!")
MONEY_PILE = re.compile(r"[$£€]{2,}")

MAX_EXCLAMATIONS = 1
MAX_SHOUTED_WORDS = 0

# Above this the email is likely to be filtered rather than merely clumsy.
HIGH_SPAM_WEIGHT = 8


def _mentions(haystack: str, phrase: str) -> bool:
    """Word-boundary match, so "cheap" does not fire inside "cheaply"."""
    return re.search(rf"\b{re.escape(phrase)}\b", haystack, re.IGNORECASE) is not None


def check(text: str, *, brand_copy: str = "", where: str = "body") -> list[Finding]:
    """Everything wrong with this text, in deliverability and compliance terms.

    `brand_copy` is the brand's own crawled writing, joined. It is what makes
    the lexicon usable: a phrase the brand already uses about itself is their
    voice, and reporting it as spam is the checker being wrong about their
    business.
    """
    findings: list[Finding] = []
    findings.extend(_compliance(text, where))
    findings.extend(_lexicon(text, brand_copy, where))
    findings.extend(_structure(text, where, brand_copy))
    return findings


def _compliance(text: str, where: str) -> list[Finding]:
    findings: list[Finding] = []

    for word in sorted(PROFANITY):
        if _mentions(text, word):
            findings.append(
                Finding(
                    check="compliance",
                    severity=Severity.BLOCKER,
                    summary="The copy contains profanity.",
                    detail="Nothing with this in it should reach a subscriber list.",
                    quote=word,
                    where=where,
                )
            )

    for pattern, kind, explanation in REGULATED:
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            findings.append(
                Finding(
                    check="compliance",
                    severity=Severity.BLOCKER,
                    summary=f"The copy makes a {kind} claim it cannot support.",
                    detail=explanation,
                    quote=match.group(0),
                    where=where,
                )
            )
    return findings


def _lexicon(text: str, brand_copy: str, where: str) -> list[Finding]:
    findings: list[Finding] = []
    for phrase, weight in LEXICON.items():
        if not _mentions(text, phrase):
            continue
        if brand_copy and _mentions(brand_copy, phrase):
            findings.append(
                Finding(
                    check="spam",
                    severity=Severity.NOTE,
                    summary=f"{phrase!r} is a phrase spam filters weigh, but it is yours.",
                    detail=(
                        "Your own storefront copy uses it, so this is the brand's "
                        "voice rather than the agent reaching for a cliché. Left as "
                        "a note."
                    ),
                    quote=phrase,
                    where=where,
                )
            )
            continue
        findings.append(
            Finding(
                check="spam",
                severity=Severity.WARNING if weight >= 3 else Severity.NOTE,
                summary=f"{phrase!r} is language spam filters weigh against you.",
                detail=(
                    "It does not appear anywhere in your own storefront copy, so "
                    "removing it costs nothing in voice."
                ),
                quote=phrase,
                where=where,
            )
        )
    return findings


def _structure(text: str, where: str, brand_copy: str = "") -> list[Finding]:
    findings: list[Finding] = []

    # Not shouting: a known standard, or a word the brand's own pages write
    # in capitals. A brand called NORRØNA or a range called AURA is not
    # raising its voice by being named.
    own = set(SHOUTING.findall(brand_copy))
    shouted = [
        word for word in SHOUTING.findall(text) if word not in PROPER_CAPITALS and word not in own
    ]
    if len(shouted) > MAX_SHOUTED_WORDS:
        findings.append(
            Finding(
                check="spam",
                severity=Severity.WARNING,
                summary="There are words in capitals.",
                detail=(
                    "Filters weigh shouting heavily, and far above any single word. "
                    "Emphasis in email is done with the layout, not the caps lock."
                ),
                quote=", ".join(sorted(set(shouted))[:5]),
                where=where,
            )
        )

    exclamations = len(EXCLAMATIONS.findall(text))
    if exclamations > MAX_EXCLAMATIONS:
        findings.append(
            Finding(
                check="spam",
                severity=Severity.WARNING if exclamations > 2 else Severity.NOTE,
                summary=f"{exclamations} exclamation marks.",
                detail="More than one in an email reads as a sales pitch to a filter.",
                where=where,
            )
        )

    pile = MONEY_PILE.search(text)
    if pile:
        findings.append(
            Finding(
                check="spam",
                severity=Severity.WARNING,
                summary="Repeated currency symbols.",
                detail="`$$$` is one of the oldest signals a filter looks for.",
                quote=pile.group(0),
                where=where,
            )
        )
    return findings


def weight_of(findings: list[Finding]) -> int:
    """The lexicon cost of what was found, ignoring the exempted phrases.

    Structural findings carry the weight of the worst lexicon entry, because
    shouting is at least as costly as any single word and giving it a number of
    its own would be inventing precision.
    """
    total = 0
    for finding in findings:
        if finding.check != "spam":
            continue
        if finding.severity is Severity.NOTE and "it is yours" in finding.summary:
            continue
        total += LEXICON.get(finding.quote.lower(), 3)
    return total


def score(findings: list[Finding]) -> float:
    """0 to 1, where 1 is nothing a filter would weigh.

    Linear in the accumulated weight up to the point where the email is likely
    to be filtered rather than merely clumsy, then flat at zero. A curve would
    look more considered and would not be more true.
    """
    return max(0.0, 1.0 - weight_of(findings) / HIGH_SPAM_WEIGHT)
