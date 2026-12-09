"""Reading the parts of a home page that are not its body text.

The text crawl deletes the header, the footer and the navigation before it
reads anything, and it is right to: they repeat on every page and would drown
the brand's voice. But they are also where a shop keeps the facts an email
needs — the free-shipping threshold in the bar above the logo, the names it
gives its own categories, its social accounts, the links to its policies.

So this reads those regions on purpose, once, from the home page, and returns
them as facts with a note of where each was found. It runs on the raw HTML
before the text crawl strips it.

**Why this works across themes.** Shopify wraps every section a theme renders
in an element whose id begins `shopify-section`, and groups the ones around
the page as `shopify-section-group-header-group` and `…-footer-group`. That
markup comes from the platform, not the theme, so it is there on a theme
nobody here has seen. The semantic tags (`header`, `footer`, `nav`) are the
fallback for everything else.
"""

import json
import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urljoin, urlparse

from selectolax.lexbor import LexborHTMLParser, LexborNode

MAX_ANNOUNCEMENTS = 4
MAX_NAVIGATION = 24
MAX_LINKS = 400

# An announcement is a sentence, not a word and not a paragraph.
MIN_ANNOUNCEMENT_CHARS = 8
MAX_ANNOUNCEMENT_CHARS = 140

# Navigation labels are names: "Jackets", "New arrivals".
MAX_LABEL_CHARS = 40

_HEADER = (
    ".shopify-section-group-header-group",
    "[id^='shopify-section-header']",
    "header",
)
_FOOTER = (
    ".shopify-section-group-footer-group",
    "[id^='shopify-section-footer']",
    "footer",
)
_ANNOUNCEMENT = (
    "[id*='announcement']",
    "[class*='announcement']",
    "[class*='utility-bar']",
    "[class*='promo-bar']",
)

# Host to the name the rest of the system uses for it.
_SOCIAL_HOSTS = {
    "instagram.com": "instagram",
    "facebook.com": "facebook",
    "tiktok.com": "tiktok",
    "youtube.com": "youtube",
    "pinterest.com": "pinterest",
    "x.com": "x",
    "twitter.com": "x",
    "linkedin.com": "linkedin",
    "snapchat.com": "snapchat",
}

# A share button points at these, and it is not the brand's account.
_SHARE_PATHS = ("/sharer", "/share", "/intent/", "/pin/create")

# A digit or an arrow: a product count, a price, or a "see all" link.
_NOT_A_NAME = re.compile(r"\d|[←-⇿›»>]")  # noqa: RUF001

# Things an announcement bar holds that are not an announcement.
_NOT_AN_ANNOUNCEMENT = re.compile(
    r"^(skip to|previous|next|close|pause|play|search|menu|log ?in|cart|"
    r"country|language|currency)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class Link:
    """An anchor on the home page, and the part of the page it sat in."""

    url: str
    label: str
    region: str  # header | footer | body


@dataclass
class SiteFacts:
    """What the home page says about the shop, outside its body text.

    Every field is something read, never something inferred, and `sources`
    says from where. An empty field means it was not found, not that the
    brand has none.
    """

    name: str = ""
    description: str = ""
    headline: str = ""
    announcements: list[str] = field(default_factory=list)
    # Announcements that are a promotion: true on the day they were read and
    # for an unknown time after. Kept apart so nothing treats them as facts.
    promotions: list[str] = field(default_factory=list)
    navigation: list[str] = field(default_factory=list)
    socials: dict[str, str] = field(default_factory=dict)
    # How the shop says to reach it, from its own structured data: an email
    # address, a phone number, or both. Never scraped from page text, where
    # the first address found is as likely to be a supplier's.
    contact: dict[str, str] = field(default_factory=dict)
    logo_url: str = ""
    sources: dict[str, str] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "headline": self.headline,
            "announcements": self.announcements,
            "promotions": self.promotions,
            "navigation": self.navigation,
            "socials": self.socials,
            "contact": self.contact,
            "logo_url": self.logo_url,
            "sources": self.sources,
        }


# What makes an announcement a promotion rather than a standing fact.
#
# Deliberately quick to say "promotion". The two mistakes are not equal: a
# standing offer filed as a promotion is a fact an email does not use, and a
# promotion filed as a standing offer is a discount promised after it ended.
_PROMOTION = re.compile(
    r"%"
    r"|\b(?:sale|salg|udsalg|rea|soldes|rebajas|uitverkoop|ausverkauf|saldi|clearance)\b"
    r"|\b\d+\s*(?:off|rabatt|korting|de descuento)\b"
    r"|\b(?:save|spar|spara|sparen)\b"
    r"|black\s*friday|cyber|bfcm|christmas|xmas|\bjul\w*|holiday|easter|p[aå]ske|halloween"
    r"|valentine|thanksgiving|new\s*year|nytt[aå]r|singles'? day|prime day"
    r"|now live|ends\b|ending|today only|this week(?:end)? only|limited[- ]time|last chance"
    r"|while (?:stocks?|supplies) last|flash|\bdeals?\b|doorbuster|early access|pre-?order"
    r"|buy one|get one|bogo|2 for 1|3 for 2|free gift|gift with"
    r"|\bgratis\s+(?!frakt|levering|retur|shipping|delivery|returns|versand)\w+\s+(?:ved|bij|bei|con)\b"
    r"|\b(?:kun|nur|only)\s+(?:i dag|heute|today|denne uken)"
    r"|\b(?:january|february|march|april|june|july|august|september|october|november|december)\b",
    re.I,
)


def is_promotion(text: str) -> bool:
    """Whether an announcement is true only for now."""
    return bool(_PROMOTION.search(text))


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _region_nodes(tree: LexborHTMLParser, selectors: tuple[str, ...]) -> list[LexborNode]:
    """The nodes for a region, from the most reliable selector that finds any.

    The first that matches wins rather than the union of all three: on a
    Shopify theme the section group *contains* the `header` tag, and reading
    both would count every link twice.
    """
    for selector in selectors:
        nodes = tree.css(selector)
        if nodes:
            return list(nodes)
    return []


def _same_site(url: str, origin: str) -> bool:
    return urlparse(url).netloc.lower() == urlparse(origin).netloc.lower()


def links(html: str, origin: str) -> list[Link]:
    """Every link on the page to the same shop, with its words and its region.

    Header and footer are read first and a URL keeps the first region it was
    seen in, so a page linked from the navigation and again from a banner is
    remembered as a navigation link — the stronger statement of the two.
    """
    tree = LexborHTMLParser(html)
    found: dict[str, Link] = {}

    def take(nodes: list[LexborNode], region: str) -> None:
        for node in nodes:
            for anchor in node.css("a[href]"):
                href = (anchor.attributes.get("href") or "").strip()
                if not href or href.startswith(("#", "mailto:", "tel:", "javascript:")):
                    continue
                url = urljoin(origin + "/", href).split("#", 1)[0]
                if not url.startswith(("http://", "https://")) or not _same_site(url, origin):
                    continue
                label = _clean(anchor.text(separator=" ", strip=True))
                if not label:
                    # An image link: its `alt` or `aria-label` is all the
                    # brand said about where it goes.
                    label = _clean(
                        anchor.attributes.get("aria-label") or anchor.attributes.get("title") or ""
                    )
                known = found.get(url)
                if known is None:
                    if len(found) < MAX_LINKS:
                        found[url] = Link(url=url, label=label[:120], region=region)
                elif not known.label and label:
                    found[url] = Link(url=url, label=label[:120], region=known.region)

    take(_region_nodes(tree, _HEADER), "header")
    take(_region_nodes(tree, _FOOTER), "footer")
    if tree.body is not None:
        take([tree.body], "body")
    return list(found.values())


def _json_ld(tree: LexborHTMLParser) -> list[dict[str, Any]]:
    """Every schema.org object the page declares, flattened.

    A theme may publish one object, a list of them, or a `@graph` holding
    several; invalid JSON in one block must not lose the others, since the
    block that fails is usually an app's and the one we want is the theme's.
    """
    out: list[dict[str, Any]] = []

    def collect(value: object) -> None:
        if isinstance(value, list):
            for item in value:
                collect(item)
        elif isinstance(value, dict):
            out.append(value)
            collect(value.get("@graph"))

    for node in tree.css('script[type="application/ld+json"]'):
        try:
            collect(json.loads(node.text() or ""))
        except (ValueError, TypeError):
            continue
    return out


def _types(item: dict[str, Any]) -> set[str]:
    raw = item.get("@type")
    if isinstance(raw, str):
        return {raw}
    if isinstance(raw, list):
        return {str(value) for value in raw}
    return set()


def _social(url: str) -> tuple[str, str] | None:
    parsed = urlparse(url)
    host = parsed.netloc.lower().removeprefix("www.").removeprefix("m.")
    name = _SOCIAL_HOSTS.get(host)
    if name is None:
        return None
    # A bare host is a link to the network; a share URL is a button.
    if parsed.path.strip("/") == "" or any(part in parsed.path for part in _SHARE_PATHS):
        return None
    # Tracking parameters are dropped, except where the query *is* the
    # address: a Facebook page without a username is `profile.php?id=…`.
    if parsed.path.rstrip("/").endswith(".php"):
        return name, url
    return name, url.split("?", 1)[0]


def _is_a_bar_of_controls(node: LexborNode) -> bool:
    """Whether an element is the page's controls rather than a message.

    A theme's "top bar" is as often the row holding the search box and the
    Women / Men / Accessories switch as it is an announcement. Reading that
    one gave a sportswear shop the announcements "What are you looking for?"
    and "Accessories".
    """
    if node.css_first("input, select, nav, [role='search'], [role='navigation']") is not None:
        return True
    return len(node.css("a[href]")) > 6


def _announcements(tree: LexborHTMLParser) -> list[str]:
    found: list[str] = []
    for selector in _ANNOUNCEMENT:
        for node in tree.css(selector):
            if _is_a_bar_of_controls(node):
                continue
            for line in node.text(separator="\n", strip=True).split("\n"):
                text = _clean(line.replace("*br*", " "))
                if not MIN_ANNOUNCEMENT_CHARS <= len(text) <= MAX_ANNOUNCEMENT_CHARS:
                    continue
                # A message is a few words. One word is a label on a control.
                if len(text.split()) < 2:
                    continue
                if _NOT_AN_ANNOUNCEMENT.match(text) or text in found:
                    continue
                found.append(text)
                if len(found) >= MAX_ANNOUNCEMENTS:
                    return found
    return found


# Parts of a header that hold links and are not its menu: the products a
# mega-menu advertises, the searches it suggests, the account drop-down.
_NOT_THE_MENU = re.compile(
    r"product|card|predictive|search|suggest|account|customer|cart|wishlist|locali[sz]ation"
    r"|country|currency|language|icon|skip|social|announcement",
    re.I,
)
# Links every shop's header has, in the languages tested. They are the shop's
# machinery and say nothing about what it sells.
_NOT_A_CATEGORY = re.compile(
    r"^(?:skip\b.*|log ?in|logg inn|sign ?in|sign ?up|register|create account|my account|account"
    r"|konto|min konto|cart|bag|basket|handlekurv|search|open search|s[oø]k|menu|close|wishlist"
    r"|help|support|accessibility.*|track.*|store locator|find a store|gift cards?)$",
    re.I,
)
MIN_NAVIGATION = 3


def _in_a_side_panel(anchor: LexborNode) -> bool:
    """Whether a link sits in something that is in the header but is not its menu."""
    current = anchor.parent
    for _ in range(6):
        if current is None or current.tag in ("header", "body"):
            return False
        attrs = current.attributes or {}
        if _NOT_THE_MENU.search(f"{attrs.get('class') or ''} {attrs.get('id') or ''}"):
            return True
        current = current.parent
    return False


def _navigation(tree: LexborHTMLParser, origin: str) -> list[str]:
    """What the brand calls its own categories, in the order it lists them.

    Every labelled link in the header that is a menu link. The first version
    asked for links inside a `nav` or something classed `menu`, which missed
    headers built otherwise and, on a shop with a mega-menu, returned the
    names of the products advertised in it — "Disney Princess Gloss" — in
    place of "Lips", "Eyes" and "Face".

    Fewer than three is reported as none: two links are a header whose menu
    is drawn by a script, and "My Rewards, Our Stores" is not a brand's
    vocabulary.
    """
    labels: list[str] = []
    seen: set[str] = set()
    for node in _region_nodes(tree, _HEADER):
        for anchor in node.css("a[href]"):
            href = (anchor.attributes.get("href") or "").strip()
            if not href or href.startswith(("#", "mailto:", "tel:", "javascript:")):
                continue
            url = urljoin(origin + "/", href)
            path = urlparse(url).path.lower()
            if not _same_site(url, origin) or path in ("", "/"):
                continue
            if path.startswith(("/search", "/account", "/cart", "/customer", "/challenge")):
                continue
            label = _clean(anchor.text(separator=" ", strip=True))
            key = label.lower()
            if not label or len(label) > MAX_LABEL_CHARS or key in seen:
                continue
            # A mega-menu repeats each category as a card: "Sengesett 25
            # produkter", "Se alt sengetøy →". Those are the theme talking,
            # and a category's own name has neither a count nor an arrow.
            if _NOT_A_NAME.search(label) or _NOT_A_CATEGORY.match(label):
                continue
            if _in_a_side_panel(anchor):
                continue
            seen.add(key)
            labels.append(label)
            if len(labels) >= MAX_NAVIGATION:
                break
    return labels if len(labels) >= MIN_NAVIGATION else []


def _meta(tree: LexborHTMLParser, *selectors: str) -> str:
    for selector in selectors:
        node = tree.css_first(selector)
        if node is not None:
            value = _clean(node.attributes.get("content") or "")
            if value:
                return value
    return ""


def _without_code(tree: LexborHTMLParser) -> None:
    """Remove everything that is text to a parser and not to a reader.

    A Shopify section carries its own `<style>` block, so the announcement
    bar's element holds its CSS as well as its message — and on the first
    real shop this read, two of the four "announcements" were custom
    properties. Structured data is read before this runs, because it lives in
    a script tag.
    """
    for node in tree.css("style, script, noscript, template, svg"):
        node.decompose()


def _headline(tree: LexborHTMLParser, name: str) -> str:
    """The first thing the home page says in its body, in the brand's words.

    Not the heading in the header: on three of the shops tested that is the
    logo, wrapped in an `h1` for search engines, and it reported the brand's
    registered company name as its headline. And not a heading that only
    repeats the brand's name, which is the same thing done another way.
    """
    main = tree.css_first("main") or tree.css_first("[role=main]")
    if main is None:
        return ""
    brand = _clean(name).lower()
    # An h1, or failing that an h2 in the hero. Any other h2 is the title of
    # a section — "Our selection", "New arrivals" — which is a label on a
    # shelf, and reported as the brand's headline it is simply wrong.
    for selector in ("h1", "[class*='hero'] h2, [class*='banner'] h2, [class*='slideshow'] h2"):
        for node in main.css(selector):
            # A marquee prints its line twice so it can scroll; a theme may
            # write a line break as the literal text `*br*`.
            text = _clean(node.text(separator=" ", strip=True).replace("*br*", " "))
            half = len(text) // 2
            if half > 12 and text[:half].strip() == text[half:].strip():
                text = text[:half].strip()
            if len(text) < 8 or len(text.split()) < 2:
                continue
            if brand and (text.lower() == brand or text.lower() in brand):
                continue
            return text[:200]
    return ""


def read_home(html: str, origin: str) -> SiteFacts:
    """The facts a home page states outside its body text."""
    tree = LexborHTMLParser(html)
    facts = SiteFacts()

    # Structured data first: it is the shop describing itself to a machine,
    # which is as close to an authoritative answer as a web page gives.
    for item in _json_ld(tree):
        kinds = _types(item)
        if not kinds & {"Organization", "Store", "OnlineStore", "Brand", "WebSite", "Corporation"}:
            continue
        name = item.get("name")
        if isinstance(name, str) and name.strip() and not facts.name:
            facts.name = _clean(name)
            facts.sources["name"] = "structured data"
        description = item.get("description")
        if isinstance(description, str) and description.strip() and not facts.description:
            facts.description = _clean(description)[:400]
            facts.sources["description"] = "structured data"
        logo = item.get("logo")
        if isinstance(logo, dict):
            logo = logo.get("url")
        if isinstance(logo, str) and logo.strip() and not facts.logo_url:
            facts.logo_url = urljoin(origin + "/", logo.strip())
            facts.sources["logo_url"] = "structured data"
        points = item.get("contactPoint")
        for holder in [item, *(points if isinstance(points, list) else [points])]:
            if not isinstance(holder, dict):
                continue
            for key, name in (("email", "email"), ("telephone", "phone")):
                value = holder.get(key)
                if isinstance(value, str) and value.strip() and name not in facts.contact:
                    facts.contact[name] = _clean(value.removeprefix("mailto:"))[:120]
                    facts.sources.setdefault("contact", "structured data")
        same_as = item.get("sameAs")
        for url in same_as if isinstance(same_as, list) else [same_as]:
            if isinstance(url, str) and (social := _social(url)):
                facts.socials.setdefault(social[0], social[1])
                facts.sources.setdefault("socials", "structured data")

    _without_code(tree)

    if not facts.name:
        facts.name = _meta(tree, 'meta[property="og:site_name"]')
        if facts.name:
            facts.sources["name"] = "page metadata"
    if not facts.description:
        facts.description = _meta(
            tree, 'meta[name="description"]', 'meta[property="og:description"]'
        )[:400]
        if facts.description:
            facts.sources["description"] = "page metadata"

    # Social accounts the page links to, wherever the link sits. The footer is
    # the usual place, but a theme that puts them in the header is not wrong.
    for anchor in tree.css("a[href]"):
        href = (anchor.attributes.get("href") or "").strip()
        if href.startswith("//"):
            href = "https:" + href
        if not href.startswith(("http://", "https://")):
            continue
        social = _social(href)
        if social and social[0] not in facts.socials:
            facts.socials[social[0]] = social[1]
            facts.sources.setdefault("socials", "links on the home page")

    # One bar, two kinds of sentence. "Free shipping over 35" is how the
    # shop always works. "Cyber week — up to 35% off" is how it works this
    # week, and it was being handed to the writing agent, and counted as
    # evidence by the claim checker, until the next crawl — so an email in
    # January could offer December's sale and pass every check.
    for line in _announcements(tree):
        (facts.promotions if is_promotion(line) else facts.announcements).append(line)
    if facts.announcements:
        facts.sources["announcements"] = "the bar above the header"
    if facts.promotions:
        facts.sources["promotions"] = "the bar above the header"

    facts.navigation = _navigation(tree, origin)
    if facts.navigation:
        facts.sources["navigation"] = "the header menu"

    headline = _headline(tree, facts.name)
    if headline and is_promotion(headline):
        # A hero that is this week's offer is this week's offer, wherever on
        # the page it is printed.
        if headline[:MAX_ANNOUNCEMENT_CHARS] not in facts.promotions:
            facts.promotions.append(headline[:MAX_ANNOUNCEMENT_CHARS])
            facts.sources.setdefault("promotions", "the home page's main heading")
    elif headline:
        facts.headline = headline
        facts.sources["headline"] = "the home page's main heading"

    return facts
