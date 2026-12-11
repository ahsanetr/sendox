"""What language a brand writes in, and what currency it sells in.

Nothing knew either. The claim checker matched `£$€` and GBP/USD/EUR, so a
Norwegian shop's "499 kr" was not a money claim at all — and the one component
whose job is factual truth was blind to the currency of the brand we test with
most. The product scorer stripped English function words, so a Norwegian brief
had "og" and "på" counted as content. Both were English assumptions standing in
for a fact nobody had read.

So the fact is read, from the shop's own pages, and the merchant can correct
it. Four independent signals, in the order they deserve to be trusted:

**Shopify says so outright.** Every storefront defines `Shopify.locale` and
`Shopify.currency.active` in a script on the page. That is the platform's own
answer, not an inference, so it wins.

**Structured data says so.** A product's JSON-LD offer carries
`priceCurrency`, and `og:locale` carries the language. Both are written for
machines to read, which is what makes them worth reading.

**The document says so.** `<html lang="nb-NO">` is what the theme was built
with, and it is right far more often than it is wrong.

**The catalogue says so.** Every product row already carries a currency from
`/products.json`. It cannot give a language, but for currency it is the one
signal that comes from the shop's own commerce rather than its markup — so it
is the tie-breaker rather than a guess.

Where the signals disagree, the stronger one wins and the weaker is kept in
`sources` so the Guidelines screen can show what was seen and where. Where
nothing is found the field stays empty: a wrong locale silently becoming a
brand's identity is worse than an empty field a merchant fills in, which is
the same rule `brand_identity` follows.

**Nothing here is per-brand.** The currency table maps ISO codes to the
symbols and words a shop writes them with, which is a property of the
currency, not of any shop. Adding a market is adding a row.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass, field, fields
from typing import Any

import structlog

log = structlog.get_logger(__name__)

# Where each answer came from, strongest first. Used for `sources` and to
# decide which signal wins.
PLATFORM = "platform"  # Shopify's own JS globals
STRUCTURED = "structured"  # JSON-LD, og: meta
DOCUMENT = "document"  # <html lang>
CATALOGUE = "catalogue"  # the currency on our own product rows
MERCHANT = "merchant"  # the merchant corrected it

_STRENGTH = {MERCHANT: 5, PLATFORM: 4, STRUCTURED: 3, DOCUMENT: 2, CATALOGUE: 1}


# How each currency is written, so a claim checker can find an amount and a
# renderer can format one. A property of the currency rather than of any shop:
# `kr` is how Norwegians write NOK whoever is selling.
#
# `symbols` are what appears next to a number. `words` are what a shop writes
# instead of a symbol. `decimals` is how many a price carries.
@dataclass(frozen=True)
class Currency:
    code: str
    symbols: tuple[str, ...]
    words: tuple[str, ...] = ()
    decimals: int = 2
    # Where the symbol goes. "£49.99" and "499 kr" are the same fact written
    # the way each market writes it, and a price written the other way round
    # reads as a foreign shop: the design critic flagged "280.00" against
    # copy that said "280 kr" three rounds running.
    symbol_first: bool = True
    # Whether a whole amount is written without its decimals. Norwegian bed
    # linen is "499 kr", never "499,00 kr"; a British shop writes "£49.99"
    # and "£50.00" alike.
    drop_whole_decimals: bool = False


CURRENCIES: dict[str, Currency] = {
    # The Nordic markets write the amount first and drop the decimals on a
    # whole price: "499 kr", not "kr 499,00".
    "NOK": Currency(
        "NOK",
        ("kr",),
        ("kroner", "kr.", "NOK"),
        symbol_first=False,
        drop_whole_decimals=True,
    ),
    "SEK": Currency(
        "SEK",
        ("kr",),
        ("kronor", "kr.", "SEK"),
        symbol_first=False,
        drop_whole_decimals=True,
    ),
    "DKK": Currency(
        "DKK",
        ("kr",),
        ("kroner", "kr.", "DKK"),
        symbol_first=False,
        drop_whole_decimals=True,
    ),
    "ISK": Currency("ISK", ("kr",), ("krónur", "ISK"), decimals=0, symbol_first=False),
    "EUR": Currency("EUR", ("€",), ("euro", "EUR")),
    "GBP": Currency("GBP", ("£",), ("pounds", "GBP")),
    "USD": Currency("USD", ("$", "US$"), ("dollars", "USD")),
    "CAD": Currency("CAD", ("$", "C$"), ("CAD",)),
    "AUD": Currency("AUD", ("$", "A$"), ("AUD",)),
    "CHF": Currency("CHF", ("CHF",), ("franken", "francs")),
    "PLN": Currency("PLN", ("zł",), ("złoty", "PLN"), symbol_first=False, drop_whole_decimals=True),
    "JPY": Currency("JPY", ("¥",), ("yen", "JPY"), decimals=0),
    "INR": Currency("INR", ("₹",), ("rupees", "INR")),
    "SAR": Currency("SAR", ("SAR",), ("riyal",)),
    "AED": Currency("AED", ("AED",), ("dirham",)),
}

# Every symbol and word any known currency is written with. What the claim
# checker needs when the brand's own currency is not known.
ALL_SYMBOLS: tuple[str, ...] = tuple(
    sorted({s for c in CURRENCIES.values() for s in c.symbols}, key=len, reverse=True)
)
ALL_CODES: tuple[str, ...] = tuple(sorted(CURRENCIES))


# The words a claim is written with, per language.
#
# A property of the language, not of any shop: "rabatt" is how Norwegian says
# discount whoever is selling. Adding a market is adding an entry, and nothing
# here names a brand.
#
# `stopwords` are the function words a relevance score must not count as
# subject matter — a brief reading "lag en e-post for salget på laken" is
# about laken, and "lag", "en", "for" and "på" say nothing about which
# product. Without them every Norwegian brief scored every product equally.
@dataclass(frozen=True)
class Vocabulary:
    """The words a claim is made of, split by what each word needs around it.

    The split is the useful part. "Left" is only a stock claim next to a
    number — "left" alone is a direction — while "sold out" is a claim by
    itself, and "until" means nothing without the moment it points at. A
    single bag of words would force the checker either to demand a number
    everywhere (missing "utsolgt") or to demand nothing (flagging the word
    "last" in "last year").
    """

    # Words that sit beside a number or an amount: "20% off", "spar 200 kr".
    discount: tuple[str, ...]
    # A stock claim only with a count: "3 left", "siste 5".
    stock_counted: tuple[str, ...]
    # A stock claim on its own: "sold out", "utsolgt".
    stock_state: tuple[str, ...]
    # Opens a deadline, and needs the moment it points at: "ends", "gjelder til".
    deadline_lead: tuple[str, ...]
    # The moment itself, which is not a claim without a lead: "today", "fredag".
    deadline_point: tuple[str, ...]
    # A deadline entire in itself: "last chance".
    deadline_phrase: tuple[str, ...]
    # Units of elapsing time, for "48 hours left".
    duration: tuple[str, ...]
    # What is left of it: "left", "igjen", "kvar".
    remaining: tuple[str, ...]
    free: tuple[str, ...]
    shipping: tuple[str, ...]
    # Generic sale words, used to notice that a brief is about a promotion.
    sale: tuple[str, ...]
    # Words that claim to cover everything: "all our sheets", "alle laken".
    # A claim of scope is checkable — either every one of them is reduced or
    # the sentence is false — and was not being checked at all.
    scope: tuple[str, ...]
    # "from 280 kr" asserts a *minimum*, which an exact price match does not
    # check: 280 can be a real price while something costs 199.
    from_price: tuple[str, ...]
    # Countable nouns an email makes claims about. "17 farger" is arithmetic
    # over the catalogue, and the catalogue can answer it.
    colour_words: tuple[str, ...]
    product_words: tuple[str, ...]
    stopwords: frozenset[str]


_EN_STOP = frozenset(
    [
        "a",
        "an",
        "and",
        "are",
        "about",
        "all",
        "any",
        "at",
        "be",
        "brief",
        "by",
        "campaign",
        "can",
        "create",
        "current",
        "customer",
        "customers",
        "do",
        "draft",
        "email",
        "emails",
        "get",
        "for",
        "from",
        "has",
        "have",
        "in",
        "into",
        "is",
        "it",
        "its",
        "launch",
        "let",
        "make",
        "message",
        "my",
        "me",
        "new",
        "newsletter",
        "now",
        "of",
        "on",
        "one",
        "or",
        "our",
        "out",
        "over",
        "please",
        "promote",
        "promoting",
        "promotion",
        "send",
        "so",
        "some",
        "subscribers",
        "that",
        "the",
        "their",
        "them",
        "then",
        "there",
        "these",
        "they",
        "this",
        "to",
        "today",
        "up",
        "us",
        "use",
        "want",
        "was",
        "we",
        "week",
        "weekend",
        "what",
        "when",
        "which",
        "who",
        "will",
        "with",
        "write",
        "you",
        "your",
    ]
)
# Norwegian bokmål, which Bosant and Louvera both write in.
_NB_STOP = frozenset(
    [
        "å",
        "av",
        "da",
        "de",
        "deg",
        "den",
        "denne",
        "der",
        "dere",
        "deres",
        "det",
        "dette",
        "din",
        "disse",
        "du",
        "eg",
        "en",
        "et",
        "ett",
        "eller",
        "en",
        "er",
        "for",
        "fra",
        "ha",
        "har",
        "hos",
        "hva",
        "hvor",
        "i",
        "ikke",
        "inn",
        "jeg",
        "kan",
        "kunde",
        "kunder",
        "kundene",
        "lag",
        "lage",
        "lanser",
        "med",
        "meg",
        "men",
        "melding",
        "mye",
        "må",
        "nyhetsbrev",
        "nå",
        "og",
        "også",
        "om",
        "e-post",
        "epost",
        "post",
        "uke",
        "uken",
        "uka",
        "helg",
        "helgen",
        "abonnenter",
        "opp",
        "oss",
        "over",
        "på",
        "samme",
        "seg",
        "send",
        "sende",
        "selv",
        "som",
        "til",
        "vi",
        "vår",
        "være",
        "vært",
    ]
)
_SV_STOP = frozenset(
    [
        "att",
        "av",
        "de",
        "den",
        "denna",
        "det",
        "dessa",
        "du",
        "en",
        "ett",
        "för",
        "från",
        "har",
        "hos",
        "i",
        "inte",
        "jag",
        "kan",
        "med",
        "men",
        "och",
        "om",
        "oss",
        "på",
        "e-post",
        "epost",
        "post",
        "kund",
        "kunder",
        "kunderna",
        "meddelande",
        "nyhetsbrev",
        "nu",
        "prenumeranter",
        "prenumeranterna",
        "skapa",
        "skicka",
        "som",
        "vecka",
        "veckan",
        "helg",
        "helgen",
        "till",
        "vi",
        "vår",
        "är",
        "över",
    ]
)
_DA_STOP = frozenset(
    [
        "af",
        "at",
        "de",
        "den",
        "denne",
        "der",
        "det",
        "dette",
        "du",
        "en",
        "et",
        "for",
        "fra",
        "har",
        "hos",
        "i",
        "ikke",
        "jeg",
        "kan",
        "e-mail",
        "email",
        "kunde",
        "kunder",
        "kunderne",
        "lav",
        "med",
        "nyhedsbrev",
        "nu",
        "abonnenter",
        "abonnenterne",
        "send",
        "sende",
        "uge",
        "ugen",
        "weekend",
        "weekenden",
        "men",
        "og",
        "om",
        "os",
        "over",
        "på",
        "som",
        "til",
        "vi",
        "vores",
        "er",
    ]
)

VOCABULARY: dict[str, Vocabulary] = {
    "en": Vocabulary(
        discount=("off", "discount", "reduction", "save", "saving", "savings", "less", "reduced"),
        stock_counted=("left", "remaining", "available", "in stock", "last"),
        stock_state=("in stock", "sold out", "selling out", "out of stock", "back in stock"),
        deadline_lead=("ends", "end", "ending", "until", "through", "expires", "closes"),
        deadline_point=(
            "today",
            "tonight",
            "tomorrow",
            "midnight",
            "noon",
            "monday",
            "tuesday",
            "wednesday",
            "thursday",
            "friday",
            "saturday",
            "sunday",
            "week",
            "weekend",
            "month",
        ),
        deadline_phrase=("last chance", "final hours", "final day", "ends soon"),
        duration=("hour", "hours", "day", "days"),
        remaining=("left", "remaining", "to go"),
        free=("free",),
        shipping=("shipping", "delivery", "returns", "return", "postage"),
        sale=("sale", "discount", "deal", "offer", "clearance", "save"),
        scope=("all", "every", "entire", "whole", "any"),
        from_price=("from", "starting at", "as low as"),
        colour_words=("colour", "colours", "color", "colors", "shade", "shades"),
        product_words=(
            "product",
            "products",
            "style",
            "styles",
            "item",
            "items",
            "design",
            "designs",
        ),
        stopwords=_EN_STOP,
    ),
    "nb": Vocabulary(
        discount=("rabatt", "avslag", "spar", "spare", "redusert"),
        stock_counted=("igjen", "tilgjengelig", "på lager", "siste"),
        stock_state=("på lager", "utsolgt", "snart utsolgt", "tilbake på lager"),
        deadline_lead=("slutter", "varer til", "gjelder til", "utløper", "frem til", "fram til"),
        deadline_point=(
            "i dag",
            "i kveld",
            "i morgen",
            "midnatt",
            "mandag",
            "tirsdag",
            "onsdag",
            "torsdag",
            "fredag",
            "lørdag",
            "søndag",
            "uken",
            "uka",
            "helgen",
            "måneden",
        ),
        deadline_phrase=("siste sjanse", "siste dag", "siste timer"),
        duration=("time", "timer", "dag", "dager", "døgn"),
        remaining=("igjen", "gjenstår"),
        free=("gratis", "fri"),
        shipping=("frakt", "levering", "retur", "returer", "porto"),
        sale=(
            "salg",
            "salget",
            "tilbud",
            "tilbudet",
            "rabatt",
            "rabatten",
            "kampanje",
            "kampanjen",
            "spar",
        ),
        scope=("alle", "alt", "hele", "samtlige"),
        from_price=("fra", "fra bare", "fra kun"),
        colour_words=("farge", "farger", "fargevalg", "nyanser"),
        product_words=("produkt", "produkter", "varer", "modeller", "artikler", "design"),
        stopwords=_NB_STOP,
    ),
    "sv": Vocabulary(
        discount=("rabatt", "avdrag", "spara", "nedsatt"),
        stock_counted=("kvar", "tillgänglig", "i lager", "sista"),
        stock_state=("i lager", "slutsåld", "snart slutsåld", "åter i lager"),
        deadline_lead=("slutar", "gäller till", "löper ut", "fram till"),
        deadline_point=(
            "idag",
            "i dag",
            "ikväll",
            "i kväll",
            "imorgon",
            "i morgon",
            "midnatt",
            "måndag",
            "tisdag",
            "onsdag",
            "torsdag",
            "fredag",
            "lördag",
            "söndag",
            "veckan",
            "helgen",
            "månaden",
        ),
        deadline_phrase=("sista chansen", "sista dagen", "sista timmarna"),
        duration=("timme", "timmar", "dag", "dagar", "dygn"),
        remaining=("kvar", "återstår"),
        free=("gratis", "fri"),
        shipping=("frakt", "leverans", "retur", "returer"),
        sale=(
            "rea",
            "rean",
            "erbjudande",
            "erbjudandet",
            "rabatt",
            "rabatten",
            "kampanj",
            "kampanjen",
            "spara",
        ),
        scope=("alla", "allt", "hela", "samtliga"),
        from_price=("från", "från bara", "från endast"),
        colour_words=("färg", "färger", "nyanser"),
        product_words=("produkt", "produkter", "varor", "modeller", "artiklar"),
        stopwords=_SV_STOP,
    ),
    "da": Vocabulary(
        discount=("rabat", "nedsat", "spar"),
        stock_counted=("tilbage", "tilgængelig", "på lager", "sidste"),
        stock_state=("på lager", "udsolgt", "snart udsolgt", "tilbage på lager"),
        deadline_lead=("slutter", "gælder til", "udløber", "frem til"),
        deadline_point=(
            "i dag",
            "i aften",
            "i morgen",
            "midnat",
            "mandag",
            "tirsdag",
            "onsdag",
            "torsdag",
            "fredag",
            "lørdag",
            "søndag",
            "ugen",
            "weekenden",
            "måneden",
        ),
        deadline_phrase=("sidste chance", "sidste dag", "sidste timer"),
        duration=("time", "timer", "dag", "dage", "døgn"),
        remaining=("tilbage", "resterer"),
        free=("gratis", "fri"),
        shipping=("fragt", "levering", "retur", "returnering", "porto"),
        sale=(
            "tilbud",
            "tilbuddet",
            "udsalg",
            "udsalget",
            "rabat",
            "rabatten",
            "kampagne",
            "kampagnen",
            "spar",
        ),
        scope=("alle", "alt", "hele", "samtlige"),
        from_price=("fra", "fra kun"),
        colour_words=("farve", "farver", "nuancer"),
        product_words=("produkt", "produkter", "varer", "modeller", "artikler"),
        stopwords=_DA_STOP,
    ),
}

VOCABULARY["no"] = VOCABULARY["nb"]
VOCABULARY["nn"] = VOCABULARY["nb"]

# What a shop calls its colour option. Shopify lets the merchant name their
# own options, so the only way to know which option is the colour is to know
# the word for it — and the word is a property of the language, like every
# other entry in this file. Nothing here names a brand, and a shop that calls
# it something else simply has no colour option as far as we are concerned,
# which is better than guessing that its first option is one.
COLOUR_OPTIONS: dict[str, tuple[str, ...]] = {
    "en": ("color", "colour", "shade", "finish"),
    "nb": ("farge", "fargevalg", "color", "colour"),
    "sv": ("färg", "fargval", "color", "colour"),
    "da": ("farve", "color", "colour"),
}
COLOUR_OPTIONS["no"] = COLOUR_OPTIONS["nb"]
COLOUR_OPTIONS["nn"] = COLOUR_OPTIONS["nb"]

ALL_COLOUR_OPTIONS: tuple[str, ...] = tuple(
    sorted({word for words in COLOUR_OPTIONS.values() for word in words})
)


def colour_option_names(language: str | None = None) -> tuple[str, ...]:
    """The words that mean "colour" as an option name, for one language.

    Every language's at once where it is unknown: reading a Norwegian shop's
    "Farge" as the colour option is right whatever language we think it is in,
    and the cost of being wrong is a swatch strip we do not offer.
    """
    tag = (language or "").split("-")[0].lower()
    if tag in COLOUR_OPTIONS:
        return COLOUR_OPTIONS[tag]
    return ALL_COLOUR_OPTIONS


# One person speaking for themselves: "I", "my", "jeg", "min". A shop writes
# as "we"; a line in the first person singular is a customer's voice whether
# or not it has quotation marks round it, and a customer nobody can name is
# an invented one. A property of the language, like everything else here —
# and matched as written, because the English "I" is a capital letter and
# the Norwegian "i" is the word for "in".
FIRST_PERSON: dict[str, tuple[str, ...]] = {
    "en": ("I", "I'm", "I've", "I'd", "I'll", "my", "My", "me", "myself", "Myself"),
    "nb": ("jeg", "Jeg", "meg", "min", "Min", "mitt", "Mitt", "mine", "Mine"),
    "sv": ("jag", "Jag", "mig", "min", "Min", "mitt", "Mitt", "mina", "Mina"),
    "da": ("jeg", "Jeg", "mig", "min", "Min", "mit", "Mit", "mine", "Mine"),
}
FIRST_PERSON["no"] = FIRST_PERSON["nb"]
FIRST_PERSON["nn"] = (*FIRST_PERSON["nb"], "eg", "Eg")


def first_person(language: str | None = None) -> tuple[str, ...]:
    """The words one person uses for themselves, in one language.

    English where the language is unknown, and not every language at once:
    "min" is a Norwegian "my" and an English minute.
    """
    tag = (language or "").split("-")[0].lower()
    return FIRST_PERSON.get(tag, FIRST_PERSON["en"])


# How a shop writes its own rating in words: "4.7 out of 5", "4,7 av 5", and
# what it calls the things it counts. A property of the language. Read in
# every language at once, because a Norwegian shop's reviews widget is as
# often in English as not.
OUT_OF: tuple[str, ...] = ("out of", "of", "av", "af", "von", "/")
REVIEW_WORDS: tuple[str, ...] = (
    "reviews",
    "ratings",
    "anmeldelser",
    "vurderinger",
    "omtaler",
    "omdömen",
    "recensioner",
    "betyg",
    "anmeldelse",
    "bewertungen",
)


DEFAULT_LANGUAGE = "en"


def vocabulary_for(language: str | None) -> Vocabulary:
    """The claim vocabulary for a language, English where it is unknown."""
    tag = (language or "").split("-")[0].lower()
    return VOCABULARY.get(tag, VOCABULARY[DEFAULT_LANGUAGE])


def every_vocabulary() -> Vocabulary:
    """Every language's words at once.

    What a fact checker uses when the brand's language is not known. Missing a
    claim is the dangerous failure — an unchecked discount reaches a customer —
    so an unknown language matches more rather than less.

    Built by walking the fields rather than listing them, so adding a field
    above cannot leave a hole here that only shows up as a missed claim.
    """
    unique = list({id(v): v for v in VOCABULARY.values()}.values())
    words: dict[str, tuple[str, ...]] = {}
    for spec in fields(Vocabulary):
        if spec.name == "stopwords":
            continue
        joined: list[str] = []
        for vocab in unique:
            joined.extend(getattr(vocab, spec.name))
        # Longest first, so `in stock` is matched before `stock`.
        words[spec.name] = tuple(sorted(set(joined), key=len, reverse=True))
    return Vocabulary(**words, stopwords=frozenset().union(*(v.stopwords for v in unique)))


@dataclass
class Locale:
    """How a brand addresses its customers. Empty fields are unknown."""

    # BCP 47, as the site states it: "nb", "nb-NO", "en-GB".
    language: str | None = None
    # ISO 4217.
    currency: str | None = None
    # The name an email signs itself with.
    display_name: str | None = None
    # Who the email is from.
    sender_name: str | None = None
    sender_email: str | None = None
    # The legal block at the bottom: address, company number, whatever the
    # brand is obliged to state.
    footer_text: str | None = None
    # field -> where that value came from.
    sources: dict[str, str] = field(default_factory=dict)

    @property
    def language_tag(self) -> str | None:
        """Just the language, without the region: `nb-NO` -> `nb`."""
        return self.language.split("-")[0].lower() if self.language else None

    @property
    def money(self) -> Currency | None:
        return CURRENCIES.get((self.currency or "").upper())

    def as_dict(self) -> dict[str, Any]:
        return {
            "language": self.language,
            "currency": self.currency,
            "display_name": self.display_name,
            "sender_name": self.sender_name,
            "sender_email": self.sender_email,
            "footer_text": self.footer_text,
            "sources": self.sources,
        }

    def _offer(self, key: str, value: str | None, source: str) -> None:
        """Take `value` only if its source is stronger than what we have."""
        if not value:
            return
        held = self.sources.get(key)
        if held and _STRENGTH.get(source, 0) <= _STRENGTH.get(held, 0):
            # Keep the stronger answer, but record that another was seen.
            self.sources.setdefault(f"{key}_also", source)
            return
        setattr(self, key, value)
        self.sources[key] = source


# --------------------------------------------------------------- detection

# `Shopify.locale = "nb"` / `Shopify.currency = {"active":"NOK","rate":"1.0"}`
_SHOPIFY_LOCALE = re.compile(r"Shopify\.locale\s*=\s*[\"']([a-zA-Z-]{2,10})[\"']")
_SHOPIFY_CURRENCY = re.compile(
    r"Shopify\.currency\s*=\s*\{[^}]*?[\"']active[\"']\s*:\s*[\"']([A-Za-z]{3})[\"']"
)
_HTML_LANG = re.compile(r"<html[^>]*\slang\s*=\s*[\"']([a-zA-Z-]{2,10})[\"']", re.I)
_OG_LOCALE = re.compile(
    r"<meta[^>]+property\s*=\s*[\"']og:locale[\"'][^>]+content\s*=\s*[\"']([a-zA-Z_-]{2,10})[\"']",
    re.I,
)
_META_CURRENCY = re.compile(
    r"<meta[^>]+(?:property|name)\s*=\s*[\"'](?:og:price:currency|product:price:currency)[\"']"
    r"[^>]+content\s*=\s*[\"']([A-Za-z]{3})[\"']",
    re.I,
)
_JSON_LD = re.compile(
    r"<script[^>]+type\s*=\s*[\"']application/ld\+json[\"'][^>]*>(.*?)</script>",
    re.I | re.S,
)


def _currency_in(node: Any) -> str | None:
    """The first `priceCurrency` anywhere in a JSON-LD graph."""
    if isinstance(node, dict):
        value = node.get("priceCurrency")
        if isinstance(value, str) and len(value.strip()) == 3:
            return value.strip().upper()
        for child in node.values():
            found = _currency_in(child)
            if found:
                return found
    elif isinstance(node, list):
        for child in node:
            found = _currency_in(child)
            if found:
                return found
    return None


def money(amount: float, currency: str | None) -> str:
    """A price written the way the brand's own market writes it.

    "499 kr" for a Norwegian shop, "£49.99" for a British one. Nothing here
    is a guess: the symbol, where it goes and whether a whole amount keeps
    its decimals are properties of the currency, recorded above.

    An unknown currency gets the amount and the code, which is honest and
    ugly, rather than a symbol invented for it.
    """
    known = CURRENCIES.get((currency or "").upper())
    if known is None:
        return f"{amount:.2f} {currency}".strip() if currency else f"{amount:.2f}"

    whole = abs(amount - round(amount)) < 0.005
    places = 0 if (known.drop_whole_decimals and whole) else known.decimals
    figure = f"{amount:,.{places}f}"
    if not known.symbol_first:
        # Nordic markets use a space for thousands and a comma for decimals.
        figure = figure.replace(",", "\u00a0").replace(".", ",")
    symbol = known.symbols[0]
    return f"{symbol}{figure}" if known.symbol_first else f"{figure}\u00a0{symbol}"


def detect(html: str, *, catalogue_currencies: list[str] | None = None) -> Locale:
    """Read the locale off a home page, plus whatever the catalogue says.

    `html` is the raw page, before the text crawl strips its chrome — the
    signals live in the head and in scripts, which that pass removes.
    """
    found = Locale()

    # Strongest: the platform's own globals.
    match = _SHOPIFY_LOCALE.search(html)
    if match:
        found._offer("language", match.group(1), PLATFORM)
    match = _SHOPIFY_CURRENCY.search(html)
    if match:
        found._offer("currency", match.group(1).upper(), PLATFORM)

    # Structured data, written to be read.
    for block in _JSON_LD.findall(html)[:12]:
        try:
            parsed = json.loads(block.strip())
        except (ValueError, TypeError):
            continue
        currency = _currency_in(parsed)
        if currency:
            found._offer("currency", currency, STRUCTURED)
            break
    match = _META_CURRENCY.search(html)
    if match:
        found._offer("currency", match.group(1).upper(), STRUCTURED)
    match = _OG_LOCALE.search(html)
    if match:
        found._offer("language", match.group(1).replace("_", "-"), STRUCTURED)

    # The document's own declaration.
    match = _HTML_LANG.search(html)
    if match:
        found._offer("language", match.group(1), DOCUMENT)

    # The catalogue, which can only speak to currency — but speaks from the
    # shop's commerce rather than its markup.
    if catalogue_currencies:
        counted = Counter(c.upper() for c in catalogue_currencies if c)
        if counted:
            found._offer("currency", counted.most_common(1)[0][0], CATALOGUE)

    # A currency we have never heard of is still recorded: the merchant may
    # confirm it, and an unknown code is better than a wrong one.
    if found.currency and found.currency not in CURRENCIES:
        log.info("locale.unknown_currency", code=found.currency)

    return found


def merge(observed: Locale, stated: Locale) -> Locale:
    """The merchant's answers over what was read, field by field.

    A merchant who sets one field has not cleared the rest, which is why this
    is per-field rather than one object replacing the other.
    """
    out = Locale(**{k: v for k, v in observed.as_dict().items() if k != "sources"})
    out.sources = dict(observed.sources)
    for key in (
        "language",
        "currency",
        "display_name",
        "sender_name",
        "sender_email",
        "footer_text",
    ):
        value = getattr(stated, key, None)
        if value:
            out._offer(key, value, MERCHANT)
    return out


__all__ = [
    "ALL_CODES",
    "ALL_SYMBOLS",
    "CATALOGUE",
    "CURRENCIES",
    "DOCUMENT",
    "MERCHANT",
    "PLATFORM",
    "STRUCTURED",
    "Currency",
    "Locale",
    "Vocabulary",
    "colour_option_names",
    "detect",
    "every_vocabulary",
    "merge",
    "money",
    "vocabulary_for",
]
