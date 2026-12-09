"""Deciding which pages of a storefront are worth reading.

The crawler used to take the first 120 URLs a sitemap listed. Shopify lists
products first, so a shop with 120 products spent its whole budget on product
pages and never opened About, the FAQ or the shipping policy — the pages that
say the most about a brand per request.

So the crawl is planned. Every candidate URL is given a **role** (what the
page is for), each role has a **budget** (how many of them are worth a
request), and where a candidate came from decides who goes first: a page the
brand links from its own home page outranks one that merely exists in the
sitemap, because the home page is the brand's own answer to "what matters".

Nothing here touches the network. It takes candidates and returns a plan, so
the decisions can be tested without a storefront.
"""

import re
import unicodedata
from dataclasses import dataclass
from urllib.parse import urlparse, urlunparse

# What a page is for. `kind` (product | page | blog | collection | home) is
# what its URL looks like; two `/pages/…` URLs can be an About page and a size
# chart, and only the role tells them apart.
HOME = "home"
ABOUT = "about"
FAQ = "faq"
SHIPPING = "shipping"
RETURNS = "returns"
CONTACT = "contact"
SIZE_GUIDE = "size_guide"
SUSTAINABILITY = "sustainability"
REVIEWS = "reviews"
PAGE = "page"
COLLECTION = "collection"
PRODUCT = "product"
BLOG = "blog"
LEGAL = "legal"
# A page that only lists other pages.
LISTING = "listing"
# A page for doing something, not for reading: find a shop, track an order,
# apply for a job. Every shop has them and none says how the brand writes.
UTILITY = "utility"
# A page put up for one season. What it says stops being true when the season
# ends, and guidelines learned from it would still be in use afterwards.
CAMPAIGN = "campaign"

# How many of each are worth a request, at one request a second against
# somebody's live shop. About fifty pages in all, where it used to be 120 —
# and the fifty are chosen.
#
# Legal is zero on purpose. A privacy policy is a lawyer's template: reading
# it teaches the copy agent to sound like one, and nothing in it is a claim an
# email would ever make.
BUDGETS: dict[str, int] = {
    HOME: 1,
    ABOUT: 3,
    FAQ: 2,
    SHIPPING: 2,
    RETURNS: 2,
    CONTACT: 1,
    SIZE_GUIDE: 1,
    SUSTAINABILITY: 2,
    REVIEWS: 1,
    PAGE: 5,
    COLLECTION: 8,
    PRODUCT: 20,
    BLOG: 5,
    LEGAL: 0,
    LISTING: 0,
    UTILITY: 0,
    CAMPAIGN: 0,
}

# Fetched in this order, so that a crawl cut short by `max_pages` or by a
# storefront that starts refusing us has already read what matters most.
ROLE_ORDER = (
    HOME,
    ABOUT,
    SHIPPING,
    RETURNS,
    FAQ,
    CONTACT,
    SIZE_GUIDE,
    SUSTAINABILITY,
    REVIEWS,
    COLLECTION,
    PRODUCT,
    PAGE,
    BLOG,
)

# Where a candidate was found, best first.
FROM_HOME = "linked from the home page"
FROM_SHOPIFY = "a standard Shopify address"
FROM_SITEMAP = "listed in the sitemap"
_SOURCE_RANK = {FROM_HOME: 0, FROM_SHOPIFY: 1, FROM_SITEMAP: 2}

# Every Shopify store serves its policies here, on any theme, and never lists
# them in the sitemap — so they are tried rather than discovered. A store that
# has not written one answers 404, which costs a request and is otherwise
# harmless.
SHOPIFY_PATHS: tuple[tuple[str, str], ...] = (
    ("/policies/shipping-policy", SHIPPING),
    ("/policies/refund-policy", RETURNS),
    ("/policies/contact-information", CONTACT),
)

# Words that give a page's purpose away, matched against its address and
# against the words the brand itself used to link to it. Unaccented and lower
# case, because the text is folded to that before matching.
#
# Several languages, because the stores this is tested on are Norwegian and a
# list of English words finds nothing on them. The first role to match wins,
# so the order is from most specific to least: "returns" before "shipping",
# since "shipping & returns" is one page and its return terms are the part a
# customer asks about.
_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        UTILITY,
        (
            "accessibility",
            "store locator",
            "stores",
            "our stores",
            "find a store",
            "where to buy",
            "stockists",
            "retailers",
            "butikker",
            "forhandlere",
            "handler",
            "jobs",
            "careers",
            "career",
            "jobb",
            "karriere",
            "stillinger",
            "press",
            "presse",
            "media kit",
            "patents",
            "track",
            "tracking",
            "order status",
            "spor",
            "wishlist",
            "onskeliste",
            "gift card balance",
            "wholesale",
            "trade",
            "affiliate",
            "affiliates",
            "ambassador",
            "ambassador",
            "creator",
            "creators",
            "referral",
            "refer a friend",
            "student discount",
            "sitemap",
            "login",
            "register",
            "widerruf",
            "recall",
            "menu image list",
            "unsubscribe",
            "preferences",
        ),
    ),
    (
        CAMPAIGN,
        (
            "black friday",
            "cyber",
            "bfcm",
            "holiday",
            "christmas",
            "xmas",
            "jul",
            "julegave",
            "julegaver",
            "gift guide",
            "gaveguide",
            "easter",
            "paske",
            "halloween",
            "valentine",
            "valentines",
            "mothers day",
            "fathers day",
            "morsdag",
            "farsdag",
            "thanksgiving",
            "new year",
            "singles day",
            "prime day",
            "summer sale",
            "winter sale",
            "flash sale",
        ),
    ),
    (
        LEGAL,
        (
            "privacy",
            "do not sell",
            "terms",
            "cookie",
            "imprint",
            "impressum",
            "legal",
            "gdpr",
            "personvern",
            "vilkar",
            "kjopsvilkar",
            "salgsvilkar",
            "betingelser",
            "salgsbetingelser",
            "handelsbetingelser",
            "kopvillkor",
            "datenschutz",
            "agb",
            "mentions legales",
            "confidentialite",
            "privacidad",
            "voorwaarden",
        ),
    ),
    (
        SIZE_GUIDE,
        (
            "size guide",
            "size chart",
            "sizing",
            "fit guide",
            "storrelsesguide",
            "storrelse",
            "grossentabelle",
            "guide des tailles",
            "guia de tallas",
            "maattabel",
        ),
    ),
    (
        RETURNS,
        (
            "return",
            "refund",
            "exchange",
            "retur",
            "bytte",
            "angrerett",
            "ruckgabe",
            "rucksendung",
            "umtausch",
            "retour",
            "remboursement",
            "devolucion",
            "devoluciones",
            "retourneren",
        ),
    ),
    (
        SHIPPING,
        (
            "shipping",
            "delivery",
            "frakt",
            "levering",
            "versand",
            "lieferung",
            "livraison",
            "envio",
            "envios",
            "verzending",
            "bezorging",
        ),
    ),
    (
        FAQ,
        (
            "faq",
            "frequently asked",
            "help center",
            "help centre",
            "questions",
            "ofte stilte",
            "sporsmal",
            "hjelp",
            "haufige fragen",
            "hilfe",
            "questions frequentes",
            "preguntas frecuentes",
            "veelgestelde",
        ),
    ),
    (
        CONTACT,
        (
            "contact",
            "kontakt",
            "customer service",
            "customer care",
            "kundeservice",
            "kundenservice",
            "contacto",
            "service client",
            "klantenservice",
        ),
    ),
    (
        SUSTAINABILITY,
        (
            "sustainab",
            "responsib",
            "our impact",
            "materials",
            "barekraft",
            "miljo",
            "nachhaltig",
            "durable",
            "durabilite",
            "sostenib",
            "duurzaam",
        ),
    ),
    (
        REVIEWS,
        (
            "reviews",
            "testimonials",
            "anmeldelser",
            "omtaler",
            "bewertungen",
            "avis clients",
            "opiniones",
            "beoordelingen",
        ),
    ),
    (
        ABOUT,
        (
            "about",
            "our story",
            "who we are",
            "our mission",
            "the brand",
            "om oss",
            "var historie",
            "historien",
            "uber uns",
            "ueber uns",
            "unsere geschichte",
            "a propos",
            "notre histoire",
            "sobre nosotros",
            "nuestra historia",
            "over ons",
            "ons verhaal",
        ),
    ),
)

# `/en/`, `/de/`, `/en-us/` at the front of a path: the same shop again in
# another language. Reading it doubles the requests and teaches the knowledge
# base nothing it does not already have.
_LOCALE_PREFIX = re.compile(r"^/[a-z]{2}(?:-[a-z]{2})?/", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class Candidate:
    """A page that might be worth reading, and why we know about it."""

    url: str
    source: str
    # The words the brand linked it with, when it was found as a link.
    label: str = ""
    # From the sitemap, as written. Only ever compared with another, so the
    # ISO string sorts correctly without being parsed.
    lastmod: str = ""


@dataclass(frozen=True, slots=True)
class Target:
    """A page the crawl will read."""

    url: str
    role: str
    source: str
    label: str = ""


def fold(text: str) -> str:
    """Lower case, unaccented, with separators as spaces.

    `Størrelsesguide`, `storrelsesguide` and `/pages/størrelses-guide` all
    have to meet the same keyword.
    """
    # ø and æ do not decompose under NFKD, so they are replaced by hand.
    text = text.lower().replace("ø", "o").replace("æ", "ae").replace("ß", "ss")
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def _path_kind(path: str) -> str | None:
    """What the address alone says, for the kinds Shopify gives fixed paths."""
    if path in ("", "/"):
        return HOME
    if "/products/" in path:
        return PRODUCT
    if "/blogs/" in path:
        # `/blogs/journal/a-post` is writing. `/blogs/journal` is the list of
        # posts — an excerpt of each, which the posts themselves say better —
        # and on the first real shop this read, five such lists took the
        # whole blog budget and not one article was opened.
        after = path.split("/blogs/", 1)[1].strip("/").split("/")
        is_post = len(after) == 2 and after[0] != "tagged" and after[1] != "tagged"
        return BLOG if is_post else LISTING
    if "/collections/" in path or path.rstrip("/") == "/collections":
        return COLLECTION
    return None


def topics_of(url: str, label: str = "") -> list[str]:
    """Every purpose this page's address and link text name, most specific first.

    More than one is normal: "Shipping & returns" is a single page that
    answers two questions, and a crawl that read it has found both policies.
    """
    # The last segment is the page's own name; the ones before it are the
    # theme's structure and say nothing (`/pages/`, `/policies/`).
    slug = fold(urlparse(url).path.rstrip("/").rsplit("/", 1)[-1])
    words = fold(label)
    return [
        role
        for role, keywords in _KEYWORDS
        if any(_has(slug, keyword) or _has(words, keyword) for keyword in keywords)
    ]


# Where a Shopify storefront keeps things to read. An address under none of
# these — `/wishlist`, `/apps/rewards`, `/community` — is an app's page or a
# tool, and the old plan read them as brand content.
_CONTENT_PATHS = ("/pages/", "/policies/", "/blogs/", "/collections", "/products/")


def role_of(url: str, label: str = "") -> str:
    """What this page is for, from its address and the words linking to it."""
    path = urlparse(url).path
    kind = _path_kind(path)
    if kind is not None:
        return kind
    if not path.lower().startswith(_CONTENT_PATHS):
        return UTILITY
    topics = topics_of(url, label)
    return topics[0] if topics else PAGE


def _has(haystack: str, keyword: str) -> bool:
    """Whether the keyword appears starting on a word boundary.

    A prefix match, so "return" finds "returns" and "sustainab" finds
    "sustainability" — but only from the start of a word, so "terms" does not
    find itself inside "watermsomething" and "retur" is not found in
    "couture".
    """
    return f" {keyword}" in f" {haystack}"


def canonical(url: str) -> str:
    """One spelling per page: no query, no fragment, no trailing slash.

    `?variant=…` is the same product page, and `#reviews` is the same page
    scrolled. Shopify's own paths are case-insensitive, so the path is lowered
    too.
    """
    parsed = urlparse(url.strip())
    path = parsed.path.rstrip("/").lower() or "/"
    # `/collections/winter/products/parka` is `/products/parka` reached through
    # a collection. Shopify serves both, and they are one page.
    if "/products/" in path and path.startswith("/collections/"):
        path = path[path.index("/products/") :]
    return urlunparse((parsed.scheme, parsed.netloc.lower(), path, "", "", ""))


def is_locale_copy(url: str) -> bool:
    return bool(_LOCALE_PREFIX.match(urlparse(url).path))


# The shop's machinery rather than its content. A home page links to all of
# these, and none of them says anything about the brand.
_UTILITY = (
    "/account",
    "/cart",
    "/checkout",
    "/search",
    "/password",
    "/challenge",
    "/apps/",
    "/tools/",
    "/cdn/",
    "/services/",
    "/customer_authentication",
    "/policies/privacy-policy",
    "/policies/terms-of-service",
)
_NOT_A_PAGE = (".xml", ".json", ".js", ".css", ".pdf", ".jpg", ".jpeg", ".png", ".webp", ".svg")


def is_utility(url: str) -> bool:
    path = urlparse(url).path.lower()
    return path.startswith(_UTILITY) or path.endswith(_NOT_A_PAGE)


def plan(
    candidates: list[Candidate],
    *,
    budgets: dict[str, int] | None = None,
    max_pages: int | None = None,
) -> list[Target]:
    """Choose which candidates to read, in the order to read them.

    Within a role, a page the brand linked from its home page goes before one
    Shopify always serves, which goes before one only the sitemap knows about;
    and among sitemap entries the most recently changed goes first, so the
    blog budget is spent on what the brand wrote lately rather than on its
    oldest five posts.
    """
    limits = dict(BUDGETS if budgets is None else budgets)

    by_url: dict[str, tuple[Candidate, str]] = {}
    for candidate in candidates:
        if is_locale_copy(candidate.url) or is_utility(candidate.url):
            continue
        url = canonical(candidate.url)
        role = role_of(url, candidate.label)
        known = by_url.get(url)
        if known is None:
            by_url[url] = (candidate, role)
            continue
        # Seen twice: keep the better source, but let a label that names the
        # page's purpose win over an address that does not. `/pages/info`
        # linked as "Shipping" is the shipping page.
        best = min((known[0], candidate), key=lambda c: _SOURCE_RANK.get(c.source, 9))
        label = known[0].label or candidate.label
        merged = Candidate(
            url=best.url,
            source=best.source,
            label=label,
            lastmod=known[0].lastmod or candidate.lastmod,
        )
        by_url[url] = (merged, known[1] if known[1] != PAGE else role)

    by_role: dict[str, list[tuple[str, Candidate]]] = {}
    for url, (candidate, role) in by_url.items():
        by_role.setdefault(role, []).append((url, candidate))

    targets: list[Target] = []
    for role in ROLE_ORDER:
        entries = by_role.get(role, [])
        # Newest first, then stably by source so the better source still
        # leads: two sorts, because one key cannot be ascending in one part
        # and descending in the other.
        # Only for writing, where "newest" means what the brand said lately.
        # A collection's date moves every time a product in it sells out, so
        # sorting collections by it chose a different handful each day, and
        # the same shop read twice came back with different pictures. Those
        # stay in the order the shop lists them, which does not move.
        if role == BLOG:
            entries.sort(key=lambda entry: entry[1].lastmod, reverse=True)
        entries.sort(key=lambda entry: _SOURCE_RANK.get(entry[1].source, 9))
        for url, candidate in entries[: limits.get(role, 0)]:
            targets.append(
                Target(url=url, role=role, source=candidate.source, label=candidate.label)
            )

    return targets if max_pages is None else targets[:max_pages]


def coverage(read: list[Target]) -> dict[str, list[str]]:
    """Which of the pages a brand is expected to have were read, and which not.

    Said out loud because the alternative is silence: an email that never
    mentions the returns policy looks the same whether the brand has none or
    we simply did not find it, and only one of those is the merchant's to fix.

    A page counts for every purpose it names, so one "Shipping & returns" page
    answers for both.
    """
    answered: set[str] = set()
    for target in read:
        answered.add(target.role)
        answered.update(topics_of(target.url, target.label))
    expected = (ABOUT, SHIPPING, RETURNS, FAQ, CONTACT)
    return {
        "found": [role for role in expected if role in answered],
        "missing": [role for role in expected if role not in answered],
    }
