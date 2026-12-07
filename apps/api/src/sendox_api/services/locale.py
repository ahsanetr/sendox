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
from dataclasses import dataclass, field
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


CURRENCIES: dict[str, Currency] = {
    "NOK": Currency("NOK", ("kr",), ("kroner", "kr.", "NOK")),
    "SEK": Currency("SEK", ("kr",), ("kronor", "kr.", "SEK")),
    "DKK": Currency("DKK", ("kr",), ("kroner", "kr.", "DKK")),
    "ISK": Currency("ISK", ("kr",), ("krónur", "ISK"), decimals=0),
    "EUR": Currency("EUR", ("€",), ("euro", "EUR")),
    "GBP": Currency("GBP", ("£",), ("pounds", "GBP")),
    "USD": Currency("USD", ("$", "US$"), ("dollars", "USD")),
    "CAD": Currency("CAD", ("$", "C$"), ("CAD",)),
    "AUD": Currency("AUD", ("$", "A$"), ("AUD",)),
    "CHF": Currency("CHF", ("CHF",), ("franken", "francs")),
    "PLN": Currency("PLN", ("zł",), ("złoty", "PLN")),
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
    "detect",
    "merge",
]
