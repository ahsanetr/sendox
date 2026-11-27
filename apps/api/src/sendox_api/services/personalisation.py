"""Personalisation tokens and how they are filled (scope M10 FE-4, FR9.4).

A token is written `{name|fallback}` — `{first_name|there}` — and the fallback
is not optional. That is the whole design, and it comes from the way this
feature usually breaks: a merchant writes "Hi {first_name}," the import has no
name for a third of the list, and a third of the list gets "Hi ,". Requiring
the fallback in the syntax means the broken version cannot be expressed.

**Only tokens backed by data we actually hold.** FR9.4 names
`{last_product_viewed}` as an example; browsing events arrive with the webhook
module (M4, R2), so that token is not offered here. Offering a token that
always resolves to its fallback would teach merchants to use it and quietly
produce generic email at scale — worse than not having it, because it looks
like it worked.

Rendering is deliberately pure and takes a plain dict rather than an ORM row,
so the preview path and the send path cannot diverge: the same function fills a
token for a real contact and for the sample shown in the UI.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

# {name|fallback}. The fallback may contain anything except a closing brace,
# which keeps "Hi {first_name|there}," parseable without escaping rules nobody
# will remember.
TOKEN_PATTERN = re.compile(r"\{([a-z_][a-z0-9_]*)\|([^}]*)\}")

# A bare {name} with no fallback. Matched only so it can be reported as the
# mistake it is, rather than silently rendering as an empty string.
BARE_TOKEN_PATTERN = re.compile(r"\{([a-z_][a-z0-9_]*)\}")


@dataclass(frozen=True, slots=True)
class Token:
    name: str
    describes: str
    example: str
    suggested_fallback: str


TOKENS: tuple[Token, ...] = (
    Token("first_name", "The contact's first name", "Ayesha", "there"),
    Token("last_name", "The contact's surname", "Khan", ""),
    Token("brand_name", "This workspace's brand name", "Northpeak Outdoor", "us"),
    Token("orders_count", "How many orders they have placed", "3", "your first"),
    Token("last_order_date", "When they last bought, as a date", "14 March", "a while ago"),
)

TOKEN_NAMES = frozenset(token.name for token in TOKENS)


def catalogue() -> list[dict[str, str]]:
    """What the agent is told it may use, and what the UI lists."""
    return [
        {
            "name": token.name,
            "describes": token.describes,
            "example": token.example,
            "suggested_fallback": token.suggested_fallback,
            "write_as": f"{{{token.name}|{token.suggested_fallback}}}",
        }
        for token in TOKENS
    ]


def as_prompt_block() -> str:
    lines = [
        "Write tokens exactly as {name|fallback}. The fallback is required and "
        "is what a reader sees when we do not hold that fact about them, so it "
        "has to read naturally in the sentence.",
        "",
        "Available tokens — no others exist, and inventing one produces literal "
        "braces in a real person's inbox:",
        "",
    ]
    for token in TOKENS:
        lines.append(
            f"- `{{{token.name}|{token.suggested_fallback}}}` — {token.describes} "
            f"(e.g. {token.example or '—'})"
        )
    return "\n".join(lines)


def values_for(contact: dict[str, Any] | None, brand_name: str | None = None) -> dict[str, str]:
    """Turn a contact into token values. Absent facts are absent, not blank.

    A key missing from the returned dict means "we do not know this", and the
    renderer uses the fallback. A key present with an empty string would mean
    "we know it is empty", which is not a thing we ever know.
    """
    values: dict[str, str] = {}
    if brand_name:
        values["brand_name"] = brand_name
    if not contact:
        return values

    if first := (contact.get("first_name") or "").strip():
        values["first_name"] = first
    if last := (contact.get("last_name") or "").strip():
        values["last_name"] = last

    orders = contact.get("orders_count")
    if isinstance(orders, int) and orders > 0:
        values["orders_count"] = str(orders)

    last_order = contact.get("last_order_at")
    if isinstance(last_order, datetime | date):
        values["last_order_date"] = last_order.strftime("%-d %B")
    elif isinstance(last_order, str) and last_order:
        values["last_order_date"] = last_order[:10]

    return values


def render(text: str, values: dict[str, str]) -> str:
    """Fill tokens from `values`, falling back to the text's own fallbacks."""

    def substitute(match: re.Match[str]) -> str:
        name, fallback = match.group(1), match.group(2)
        return values.get(name) or fallback

    return TOKEN_PATTERN.sub(substitute, text)


def preview(text: str) -> str:
    """How the copy reads for someone we know nothing about.

    This is the version worth reviewing. Copy that only works when every token
    resolves is copy that breaks for the part of the list you imported last.
    """
    return render(text, {})


def used_in(text: str) -> list[str]:
    return sorted({match.group(1) for match in TOKEN_PATTERN.finditer(text)})


def problems_in(text: str) -> list[str]:
    """Tokens that would reach a real inbox as literal braces."""
    found: list[str] = []
    for match in TOKEN_PATTERN.finditer(text):
        name = match.group(1)
        if name not in TOKEN_NAMES:
            found.append(f"{{{name}|…}} is not a token this system can fill")
    for match in BARE_TOKEN_PATTERN.finditer(text):
        found.append(f"{{{match.group(1)}}} has no fallback, so it renders empty")
    return found
