"""Finding the products a brief is actually about.

A merchant asks for "an email for the sale on the Shadow Stix vault". The
writing agent may only state what is in the workspace's catalogue, and for a
public brand that catalogue is the first sixty products the shop lists — out
of, for ColourPop, several thousand. The product was not among them, so the
agent, correctly refusing to invent it, wrote about the one Shadow Stix it
could find mentioned on a collection page. Honest, and not the email that
was asked for.

Two things fix that, and they are separate:

**Looking the products up.** Before anything is written, the brief is searched
for on the shop itself, using the same public search a customer's search box
uses, and what comes back is added to the catalogue. A product page address in
the brief is fetched directly, because that is the merchant pointing at it.

**Choosing which products the agent is shown.** The prompt has room for about
a dozen, and they used to be the first dozen alphabetically. They are now the
ones closest to what the brief says.

Nothing here writes copy or decides what is true. It widens what the agent
can be right about.
"""

import re
import uuid
from collections.abc import Sequence
from functools import lru_cache
from typing import Any
from urllib.parse import quote, urlparse

import httpx
import structlog
from sqlalchemy.orm import Session

from sendox_api.models import Product, Tenant
from sendox_api.services import locale, public_brand
from sendox_api.services.public_brand import Catalogue

log = structlog.get_logger(__name__)

TIMEOUT = httpx.Timeout(10.0, connect=5.0)

# Shopify's predictive search returns at most ten of each kind.
SEARCH_LIMIT = 10
# How many products one brief may add to the catalogue. Enough for a
# collection email; few enough that a vague brief cannot import a shop.
MAX_ADDED = 12
COLLECTION_PAGE = 50

# Words in a brief that say what to do rather than what about. Searching a
# shop for "create an email for the current sale" finds whatever product has
# "email" in its description.
#
# Read off the brand's language rather than listed here. The list was English,
# so a Norwegian brief — "lag en e-post for salget på laken" — had none of its
# function words removed and every product scored the same; the one word that
# said which product, "laken", counted no more than "lag". Nothing below names
# a brand: a stopword is a property of a language.


@lru_cache(maxsize=16)
def noise_words(language: str | None = None) -> frozenset[str]:
    """The words in a brief that are not its subject, for one language.

    With no language, every language's at once. Over-stripping a brief is the
    safe direction: it loses a function word, where under-stripping searches
    the shop for "email" and returns whatever mentions one.
    """
    vocab = locale.vocabulary_for(language) if language else locale.every_vocabulary()
    words = set(vocab.stopwords)
    for phrase in (*vocab.sale, *vocab.discount):
        for word in phrase.split():
            words.add(word)
            # English pluralises; the Nordic forms simply will not appear.
            words.add(word + "s")
    return frozenset(words)


@lru_cache(maxsize=16)
def sale_words(language: str | None = None) -> re.Pattern[str]:
    """A brief that is about a price cut, in one language.

    Products that are actually reduced go first for these, since "the sale on
    X" names the reduced X — and "salget på laken" says the same thing.
    """
    vocab = locale.vocabulary_for(language) if language else locale.every_vocabulary()
    words = sorted(set(vocab.sale) | set(vocab.discount), key=len, reverse=True)
    alternation = "|".join(re.escape(word) for word in words)
    return re.compile(rf"(?:\b(?:{alternation})|\d+\s?%)", re.IGNORECASE)


_PRODUCT_URL = re.compile(r"https?://[^\s<>\"']+/products/([a-z0-9][a-z0-9\-_]*)", re.I)

# Letters and digits in any script. `[a-z0-9]+` cut "sengetøy" into
# "senget" and "y", so a Norwegian brief could not match a Norwegian
# product title even when both said the same word.
_WORD = re.compile(r"[^\W_]+", re.UNICODE)


def _words(text: str) -> list[str]:
    return _WORD.findall(text.lower())


def subject_of(goal: str, language: str | None = None) -> str:
    """The part of a brief that names things, for a search box.

    Links are removed first: a product address is handled on its own, and its
    words would otherwise be searched for twice.
    """
    without_links = re.sub(r"https?://\S+", " ", goal)
    noise = noise_words(language)
    kept = [word for word in _words(without_links) if word not in noise and len(word) > 1]
    return " ".join(kept[:8])


def handles_in(goal: str, origin: str) -> list[str]:
    """Product pages the brief links to on this shop."""
    host = urlparse(origin).netloc.lower().removeprefix("www.")
    found: list[str] = []
    for match in _PRODUCT_URL.finditer(goal):
        linked = urlparse(match.group(0)).netloc.lower().removeprefix("www.")
        handle = match.group(1).lower()
        if linked == host and handle not in found:
            found.append(handle)
    return found


def on_sale(item: dict[str, Any]) -> bool:
    for variant in item.get("variants") or []:
        if not isinstance(variant, dict):
            continue
        try:
            was = float(str(variant.get("compare_at_price") or 0))
            now = float(str(variant.get("price") or 0))
        except ValueError:
            continue
        if was > now > 0:
            return True
    return False


def score(
    text: str,
    title: str,
    kind: str = "",
    tags: Sequence[str] = (),
    language: str | None = None,
) -> float:
    """How much a product is what this text is about. Zero means not at all.

    Words in the title count most, then the product's type, then its tags —
    "Neutral Swipe" is a Shadow Stix set by its type and not by its name, and
    a brief that says "shadow stix" still means it.
    """
    noise = noise_words(language)
    wanted = {word for word in _words(text) if word not in noise and len(word) > 2}
    if not wanted:
        return 0.0
    in_title = wanted & set(_words(title))
    in_kind = (wanted & set(_words(kind))) - in_title
    in_tags = (wanted & set(_words(" ".join(tags)))) - in_title - in_kind
    return (3 * len(in_title) + 2 * len(in_kind) + len(in_tags)) / len(wanted)


def most_relevant(
    products: Sequence[Product], text: str, limit: int, language: str | None = None
) -> list[Product]:
    """The products closest to the text, then the rest in their usual order.

    Sorting is stable, so products that match nothing keep the order they came
    in — which is what every caller showed before this existed.
    """
    scored = sorted(
        products,
        key=lambda p: -score(text, p.title, p.product_type or "", p.tags or [], language),
    )
    return scored[:limit]


async def _json(client: httpx.AsyncClient, url: str) -> Any:
    try:
        response = await client.get(url, headers={"Accept": "application/json"})
    except httpx.HTTPError:
        return None
    if response.status_code != 200:
        return None
    try:
        return response.json()
    except ValueError:
        return None


async def find(origin: str, goal: str, language: str | None = None) -> list[dict[str, Any]]:
    """Products on this shop that the brief is about, best first.

    Three sources, each the shop's own public answer: the product pages the
    brief links to, the products its search returns, and the products in the
    collection its search returns — because "the Shadow Stix sale" names a
    range, and the range's sets and bundles are not always called by its name.
    """
    origin = origin.rstrip("/")
    subject = subject_of(goal, language)
    found: dict[str, dict[str, Any]] = {}
    linked: list[str] = []

    def keep(item: object) -> None:
        if isinstance(item, dict) and item.get("id") and item.get("title"):
            found.setdefault(str(item["id"]), item)

    async with httpx.AsyncClient(
        timeout=TIMEOUT,
        follow_redirects=True,
        headers={"User-Agent": public_brand.USER_AGENT},
    ) as client:
        for handle in handles_in(goal, origin)[:3]:
            payload = await _json(client, f"{origin}/products/{handle}.json")
            item = payload.get("product") if isinstance(payload, dict) else None
            if isinstance(item, dict) and item.get("id"):
                keep(item)
                linked.append(str(item["id"]))

        if subject:
            search = await _json(
                client,
                f"{origin}/search/suggest.json?q={quote(subject)}"
                f"&resources%5Btype%5D=product,collection&resources%5Blimit%5D={SEARCH_LIMIT}",
            )
            results = (
                search.get("resources", {}).get("results", {}) if isinstance(search, dict) else {}
            )

            # The collection the brief names, if its search finds one whose
            # title really is in the brief. Its listing has everything a
            # product record does, including what each item used to cost.
            for collection in results.get("collections") or []:
                handle = str(collection.get("handle") or "")
                title = str(collection.get("title") or "")
                if handle and score(subject, title, language=language) >= 1.5:
                    listing = await _json(
                        client,
                        f"{origin}/collections/{handle}/products.json?limit={COLLECTION_PAGE}",
                    )
                    for item in (listing or {}).get("products") or []:
                        keep(item)
                    break

            # A search result is a summary, but it is enough of one: title,
            # price, what it used to cost, description, picture. Fetching each
            # product's full record as well cost five more requests, and on
            # the first shop this was tried against every one of them was
            # refused as too many — so the lookup found the product and then
            # threw it away. One request, and what it returns is used.
            for hit in results.get("products") or []:
                keep(from_search_hit(hit))

    wants_sale = bool(sale_words(language).search(goal))

    def rank(item: dict[str, Any]) -> tuple[int, int, float]:
        return (
            0 if str(item["id"]) in linked else 1,
            0 if wants_sale and on_sale(item) else 1,
            -score(
                subject,
                str(item["title"]),
                str(item.get("product_type") or ""),
                _tags(item),
                language,
            ),
        )

    return sorted(found.values(), key=rank)[:MAX_ADDED]


def from_search_hit(hit: object) -> dict[str, Any] | None:
    """A search result, reshaped as the product record the catalogue stores.

    The two endpoints describe the same product with different field names;
    this is the only place that knows both.
    """
    if not isinstance(hit, dict) or not hit.get("id") or not hit.get("title"):
        return None
    image = hit.get("featured_image")
    src = image.get("url") if isinstance(image, dict) else hit.get("image")
    was = str(hit.get("compare_at_price_max") or hit.get("compare_at_price_min") or "")
    return {
        "id": hit["id"],
        "title": hit["title"],
        "handle": hit.get("handle"),
        "body_html": hit.get("body"),
        "product_type": hit.get("type"),
        "vendor": hit.get("vendor"),
        "tags": hit.get("tags") or [],
        "variants": [{"price": hit.get("price"), "compare_at_price": was}],
        "images": [{"src": src}] if isinstance(src, str) and src else [],
    }


def _tags(item: dict[str, Any]) -> list[str]:
    raw = item.get("tags")
    if isinstance(raw, list):
        return [str(tag) for tag in raw]
    return [tag.strip() for tag in str(raw or "").split(",") if tag.strip()]


async def ensure_for_brief(
    session: Session,
    tenant_id: uuid.UUID,
    goal: str,
    language: str | None = None,
    currency: str | None = None,
) -> list[str]:
    """Add the products a brief is about to the catalogue. Returns their titles.

    Only for a workspace built from a public shop. A connected store's
    catalogue is imported whole through the Admin API, so there is nothing to
    look up — and a search of somebody's storefront on every draft would be a
    request made for no reason.

    Never raises. A shop that will not answer leaves the catalogue as it was,
    and the agent writes from what it has, which is what it did before.
    """
    tenant = session.get(Tenant, tenant_id)
    origin = (tenant.source_url or "").rstrip("/") if tenant else ""
    if not origin or not goal.strip():
        return []

    try:
        items = await find(origin, goal, language)
    # A lookup must never cost the merchant their draft: a shop that answers
    # with something unexpected is the same as one that does not answer.
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError) as exc:
        log.info("product_lookup.failed", tenant=str(tenant_id), error=str(exc)[:200])
        return []
    if not items:
        log.info(
            "product_lookup.nothing_found",
            tenant=str(tenant_id),
            subject=subject_of(goal, language),
        )
        return []

    public_brand.store_products(
        session,
        tenant_id,
        origin,
        Catalogue(products=items),
        language=language,
        currency=currency,
    )
    titles = [str(item["title"]).strip()[:500] for item in items]
    log.info(
        "product_lookup.added",
        tenant=str(tenant_id),
        subject=subject_of(goal, language),
        products=len(titles),
        on_sale=sum(1 for item in items if on_sale(item)),
    )
    return titles
