"""Reading a shop's catalogue as a catalogue, not as a list of rows.

Three things a product list does not say by itself, and an email needs all of
them.

**What a thing used to cost.** Shopify puts `compare_at_price` on each
variant. Until now the only place a reduction survived was a sentence glued to
the front of the description — "On sale: 77.00 (was 90.00)." — which the
writing agent could read and a block could not. The renderer has had a
`compare_at` slot and a struck-through `was` colour since the block library
was built, and nothing had ever filled them, so no email this system has sent
has shown a sale price as a sale price.

**Which rows are one thing.** "Formsydd laken - Isblå" and "Formsydd laken -
Mokka" are eight rows to Shopify and one product to a customer. An email
offered twelve rows showed one sheet set twelve times in twelve colours, which
is how the laken brief looked before this: a grid of the same pillowcase.
Grouping is derived from the shop's own data — its option names, its own
titles, and whether the rows actually repeat — never from a list of colour
words. A shop with no colour option has no families, which is correct.

**Where a group of products lives.** "An email for all our sheets" wants the
shop's own sheets page as its call to action. Without the collections table
the agent had no address for a group and could only link to one product of
twelve, or invent a URL that looks like a collection and 404s.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

import structlog
from sqlalchemy import select
from sqlalchemy.orm import Session

from sendox_api.models import Collection, Product
from sendox_api.services import locale, product_lookup

log = structlog.get_logger(__name__)

# Separators a shop puts between a product and its colourway. A hyphen
# surrounded by spaces, an en or em dash, a slash, a comma, a pipe. Not a bare
# hyphen: "T-shirt" is one word and splitting it makes a family of nothing.
_SEPARATORS = re.compile("\\s+[-\u2013\u2014/|]\\s+|,\\s+")

# How many rows must share a stem before it is a family. One is a product with
# a dash in its name.
MIN_FAMILY = 2

# A colourway's name is short. "Formsydd laken - Isblå" is a family; "Laken -
# organic cotton, woven in Portugal" is a product whose title has a comma.
MAX_VARIANT_WORDS = 3

# Marks a key as "this row is in no family", so one walk can cover both.
_UNGROUPED = "\u0000"


# --------------------------------------------------------------- the variants


@dataclass(frozen=True)
class Variant:
    """One buyable version of a product, as the shop states it."""

    id: str
    title: str
    price: float | None
    compare_at: float | None
    available: bool = True
    # Option name to value, as the merchant named them: `{"Farge": "Isblå"}`.
    options: dict[str, str] = field(default_factory=dict)

    @property
    def on_sale(self) -> bool:
        return bool(self.compare_at and self.price is not None and self.compare_at > self.price)

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "price": self.price,
            "compare_at": self.compare_at,
            "available": self.available,
            "options": self.options,
        }


def _money(raw: object) -> float | None:
    """A price as Shopify writes it, which is a decimal string.

    Stored as a float only because the existing column is one. A blank, a
    null and a zero all mean "no price": a zero `compare_at_price` is how
    Shopify says a product is not reduced, and reading it as "it used to cost
    nothing" would strike through every price in the shop.
    """
    if raw in (None, ""):
        return None
    try:
        value = float(str(raw))
    except (TypeError, ValueError):
        return None
    # Zero is how Shopify says "not reduced", and the one rule covers every
    # way it writes it — 0, "0", "0.00". Listing those spellings as well, as
    # the first version did, was a second guard that could not fail.
    return value if value > 0 else None


def read_variants(raw: dict[str, Any]) -> list[Variant]:
    """The variants of one product, from either Shopify shape.

    The public `/products.json` and the Admin API agree on the fields this
    reads — `id`, `title`, `price`, `compare_at_price`, `available` — and
    disagree about where the option values are: the public feed names them
    `option1`, `option2`, `option3`, and the Admin API does too. The option
    *names* are on the product, so they are matched up here.
    """
    names = [
        str(option.get("name") or "").strip()
        for option in (raw.get("options") or [])
        if isinstance(option, dict)
    ]
    out: list[Variant] = []
    for item in raw.get("variants") or []:
        if not isinstance(item, dict):
            continue
        chosen: dict[str, str] = {}
        for index, name in enumerate(names[:3], start=1):
            value = item.get(f"option{index}")
            if name and isinstance(value, str) and value.strip():
                chosen[name] = value.strip()
        out.append(
            Variant(
                id=str(item.get("id") or ""),
                title=str(item.get("title") or "").strip(),
                price=_money(item.get("price")),
                compare_at=_money(item.get("compare_at_price")),
                # The public feed states availability; the Admin API does not,
                # and a product whose stock we cannot see is offered rather
                # than hidden.
                available=bool(item.get("available", True)),
                options=chosen,
            )
        )
    return out


def read_options(raw: dict[str, Any], variants: Sequence[Variant]) -> dict[str, list[str]]:
    """Option names to the values actually present, in the shop's own words."""
    out: dict[str, list[str]] = {}
    for option in raw.get("options") or []:
        if not isinstance(option, dict):
            continue
        name = str(option.get("name") or "").strip()
        values = [str(v).strip() for v in (option.get("values") or []) if str(v).strip()]
        if name and values:
            out[name] = values
    if out:
        return out
    # Some feeds list the names on the product and the values only on the
    # variants. Both halves are needed, so the variants fill the gap.
    for variant in variants:
        for name, value in variant.options.items():
            values = out.setdefault(name, [])
            if value not in values:
                values.append(value)
    return out


def pricing(variants: Sequence[Variant]) -> tuple[float | None, float | None, bool]:
    """The price, the was-price and whether it is reduced, for the card.

    The cheapest variant's price — which is what a shop shows as "from" — and
    the compare-at of *that* variant. Taking the highest compare-at in the
    product would pair a small size's price with a large size's old price and
    claim a saving nobody can buy.
    """
    priced = [variant for variant in variants if variant.price is not None]
    if not priced:
        return None, None, False
    cheapest = min(priced, key=lambda variant: variant.price or 0.0)
    return cheapest.price, cheapest.compare_at, cheapest.on_sale


def colour_of(
    variants: Sequence[Variant], options: dict[str, list[str]], language: str | None
) -> tuple[str | None, str | None]:
    """The colour option's name and this product's value for it, if any.

    `(option_name, value)` or `(None, None)`. Driven by what the shop calls
    the option, read against the words for "colour" in the brand's language,
    because the merchant names their own options and Shopify does not mark
    which one is a colour.
    """
    wanted = locale.colour_option_names(language)
    for name in options:
        if name.strip().lower() in wanted:
            values = {variant.options.get(name, "") for variant in variants}
            values.discard("")
            if len(values) == 1:
                return name, next(iter(values))
            return name, None
    return None, None


# -------------------------------------------------------------- the families


def _stem(title: str) -> tuple[str, str] | None:
    """A title split into what it shares and what distinguishes it."""
    parts = _SEPARATORS.split(title)
    if len(parts) < 2:
        return None
    tail = parts[-1].strip()
    stem = title[: title.rindex(tail)].rstrip(" -\u2013\u2014/|,").strip()
    if not stem or not tail or len(tail.split()) > MAX_VARIANT_WORDS:
        return None
    return stem, tail


@dataclass(frozen=True)
class Family:
    """One product as a customer thinks of it, and all the rows that are it."""

    key: str
    members: tuple[Product, ...]

    @property
    def lead(self) -> Product:
        """The row to show. The cheapest one that is in stock, else the first.

        Reduced first where any of them is: an email about a sale that shows
        the one colour that is still full price is an email about nothing.
        """
        on_sale = [row for row in self.members if row.on_sale]
        pool = on_sale or list(self.members)
        priced = [row for row in pool if row.price is not None]
        return min(priced, key=lambda row: row.price or 0.0) if priced else pool[0]

    @property
    def colours(self) -> list[str]:
        """The colourways, in the order the shop lists them."""
        seen: list[str] = []
        for row in self.members:
            name = (row.family_variant or "").strip()
            if name and name not in seen:
                seen.append(name)
        return seen

    def as_dict(self) -> dict[str, Any]:
        return {"key": self.key, "lead": self.lead.title, "colours": self.colours}


def assign_families(products: Sequence[Product], language: str | None = None) -> int:
    """Work out which rows are colourways of one thing, and record it.

    Returns how many rows were given a family. Two signals, and both come
    from the shop:

    1. The rows share a title stem and differ after a separator — and enough
       of them do that it is a pattern rather than a product with a dash in
       its name.
    2. What differs is the shop's own colour option value, where it has one.

    Rows with no family keep `family_key` null rather than being given one of
    their own: "this is in a family of one" and "this is not in a family" are
    the same thing to every reader, and a null says it without inventing a
    key that looks like a group.
    """
    # Worked out afresh each time. A grouping that held for last month's
    # catalogue and not for this one would otherwise stay on its rows.
    for row in products:
        row.family_key = None

    stems: dict[str, list[tuple[Product, str]]] = {}
    for row in products:
        split = _stem(row.title or "")
        if split is None:
            continue
        stem, tail = split
        stems.setdefault(stem.lower(), []).append((row, tail))

    assigned = 0
    for members in stems.values():
        if len(members) < MIN_FAMILY:
            continue
        # What distinguishes the rows has to actually differ. Twelve rows with
        # the same tail are not twelve colourways of anything.
        tails = {tail.lower() for _, tail in members}
        if len(tails) < MIN_FAMILY:
            continue
        key = members[0][0].title[: len(members[0][0].title) - len(members[0][1])]
        key = key.rstrip(" -\u2013\u2014/|,").strip()
        for row, tail in members:
            row.family_key = key[:500]
            # The shop's own colour value where it has one, and otherwise what
            # the title says differs — which for every Nordic bed-linen shop
            # we have looked at is the colour either way.
            variants = [Variant(**_as_variant(v)) for v in (row.variants or [])]
            _, colour = colour_of(variants, row.options or {}, language)
            row.family_variant = (colour or tail)[:200]
            assigned += 1

    assigned += _families_by_what_is_between(
        [row for row in products if not row.family_key], language
    )

    for row in products:
        if not row.family_key:
            row.family_variant = None
    return assigned


def _families_by_what_is_between(products: Sequence[Product], language: str | None) -> int:
    """Colourways named in the middle of a title: `Putetrekk Morell - Dobbel`.

    Some shops put the colour before the separator and the size after it, so
    every row ends the same way and no two share a stem. Here the rows that
    end alike are grouped by how they begin, and what is left between the two
    is what distinguishes them.

    Rows that end alike can still be several products — `Putetrekk …`,
    `Hotellputetrekk …`, `Tencel Blend Putetrekk …` — so a row is grouped by
    the longest opening it shares with others, unless that would split a far
    larger group: `Putetrekk dyp grå` and `Putetrekk dyp blå` are two of the
    seventeen, not a family of two called "Putetrekk dyp".
    """
    ends: dict[tuple[str, str], list[tuple[Product, list[str], str]]] = {}
    for row in products:
        title = row.title or ""
        parts = _SEPARATORS.split(title)
        # One separator exactly. `Laken - Sanddyne - lys brun` already says
        # its colour after a dash, and what is between its ends is not one.
        if len(parts) != 2:
            continue
        tail = parts[-1].strip()
        head = title[: title.rindex(tail)].rstrip(" -\u2013\u2014/|,").strip()
        words = head.split()
        if not tail or len(words) < 2:
            continue
        kind = (row.product_type or "").strip().lower()
        ends.setdefault((tail.lower(), kind), []).append((row, words, tail))

    assigned = 0
    for rows in ends.values():
        if len(rows) < MIN_FAMILY:
            continue
        counts: dict[tuple[str, ...], int] = {}
        for _, words, _ in rows:
            for size in range(1, len(words)):
                opening = tuple(word.lower() for word in words[:size])
                counts[opening] = counts.get(opening, 0) + 1

        groups: dict[tuple[str, ...], list[tuple[Product, list[str], str]]] = {}
        for row, words, tail in rows:
            shared = [
                tuple(word.lower() for word in words[:size])
                for size in range(1, len(words))
                if counts[tuple(word.lower() for word in words[:size])] >= MIN_FAMILY
            ]
            if not shared:
                continue
            widest = counts[shared[0]]
            opening = next(one for one in reversed(shared) if counts[one] * 2 >= widest)
            groups.setdefault(opening, []).append((row, words, tail))

        for opening, members in groups.items():
            between = [" ".join(words[len(opening) :]) for _, words, _ in members]
            if len({name.lower() for name in between}) < MIN_FAMILY:
                continue
            if any(len(name.split()) > MAX_VARIANT_WORDS for name in between):
                continue
            # A number in the middle is a size: `Laken 90 - hvit` and
            # `Laken 140 - hvit` are two widths of one colour.
            if any(char.isdigit() for name in between for char in name):
                continue
            _, words, tail = members[0]
            key = f"{' '.join(words[: len(opening)])} - {tail}"
            for (row, _, _), name in zip(members, between, strict=True):
                row.family_key = key[:500]
                variants = [Variant(**_as_variant(v)) for v in (row.variants or [])]
                _, colour = colour_of(variants, row.options or {}, language)
                row.family_variant = (colour or name)[:200]
                assigned += 1
    return assigned


def _as_variant(stored: dict[str, Any]) -> dict[str, Any]:
    """A stored variant back into `Variant`'s arguments."""
    return {
        "id": str(stored.get("id") or ""),
        "title": str(stored.get("title") or ""),
        "price": stored.get("price"),
        "compare_at": stored.get("compare_at"),
        "available": bool(stored.get("available", True)),
        "options": dict(stored.get("options") or {}),
    }


def variants_of(product: Product) -> list[Variant]:
    """The stored variants of a product, as objects."""
    return [Variant(**_as_variant(item)) for item in (product.variants or [])]


def families(products: Iterable[Product]) -> list[Family]:
    """Group rows into families, keeping the order they arrived in.

    A row with no family is a family of one, so a caller can walk families
    without caring which rows were grouped.
    """
    order: list[str] = []
    grouped: dict[str, list[Product]] = {}
    for row in products:
        key = row.family_key or f"{_UNGROUPED}{row.shopify_product_id or row.title}"
        if key not in grouped:
            grouped[key] = []
            order.append(key)
        grouped[key].append(row)
    return [Family(key=key.removeprefix(_UNGROUPED), members=tuple(grouped[key])) for key in order]


# ------------------------------------------------------------ the collections


def best_collection(
    collections: Sequence[Collection],
    focus: str,
    *,
    language: str | None = None,
    products: Sequence[Product] = (),
) -> Collection | None:
    """The collection this email is about, if it is about one.

    Two signals. The brief's own words against the collection's title, scored
    with the same locale-aware matching the catalogue is ranked with — so "alt
    sengetøy" finds the Sengetøy collection. And how much of what the email
    shows is inside it: a brief naming three products that are all in one
    collection is a brief about that collection, whatever words it used.

    Returns nothing rather than the closest thing. A call to action pointing
    at a page the email is not about is worse than one pointing at a product,
    because it reads as a mistake rather than as a choice.
    """
    if not collections:
        return None

    shown = {str(row.shopify_product_id) for row in products if row.shopify_product_id}
    best: tuple[float, Collection] | None = None
    for group in collections:
        if not group.url:
            # No address, no call to action. Keeping it would mean offering
            # the agent a destination it cannot link to.
            continue
        words = product_lookup.score(focus, group.title, language=language) if focus else 0.0
        inside = len(shown & {str(pid) for pid in group.product_ids}) / len(shown) if shown else 0.0
        # Covering what the email shows is the stronger signal: it is about
        # the products, where a title match is about the wording.
        total = words + inside * 4.0
        if total <= 0:
            continue
        if best is None or total > best[0]:
            best = (total, group)

    return best[1] if best else None


def upsert_collection(
    session: Session,
    tenant_id: uuid.UUID,
    *,
    shopify_id: str,
    title: str,
    handle: str | None,
    url: str | None,
    description: str | None = None,
    image_url: str | None = None,
    product_ids: Sequence[str] = (),
    product_count: int | None = None,
) -> Collection:
    """Store one collection, replacing what was there.

    Membership is replaced rather than merged: a product taken out of a
    collection has to stop being in it, or an email will send customers to a
    page that no longer holds what the email said it did.
    """
    row = session.scalars(
        select(Collection).where(Collection.shopify_collection_id == str(shopify_id))
    ).one_or_none()
    if row is None:
        row = Collection(tenant_id=tenant_id, shopify_collection_id=str(shopify_id), title="")
        session.add(row)

    row.title = (title or "").strip()[:500]
    row.handle = handle
    row.url = url
    row.description = description
    row.image_url = image_url
    row.product_ids = [str(pid) for pid in product_ids]
    row.product_count = int(product_count) if product_count is not None else len(row.product_ids)
    return row
