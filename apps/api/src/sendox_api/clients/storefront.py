"""Storefront crawler (scope M6 FE-3, FE-4, FE-6).

Reads a brand's own website — product pages, the About page, policies — because
that is where its voice actually lives. The Admin API gives us structured data;
only the storefront shows how the brand *writes*.

Three rules this crawler keeps, and they are not optional:

* **robots.txt is obeyed.** We are a guest on a merchant's site.
* **one request per second, serialised.** A storefront is a shop, not a test
  target; a crawl must never be the reason a real customer sees a slow page.
* **only the merchant's own origin** is followed. A link out is not ours to crawl.
"""

import asyncio
import re
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

import httpx
import structlog

# selectolax 1.0 deprecated the modest backend; lexbor follows HTML5 properly.
from selectolax.lexbor import LexborHTMLParser

from sendox_api.clients import crawl_plan, site_regions
from sendox_api.clients.crawl_plan import Candidate, Target
from sendox_api.clients.site_regions import SiteFacts

log = structlog.get_logger(__name__)

USER_AGENT = "SendoxBot/0.1 (+https://sendox.app/bot; brand voice indexing)"
REQUEST_TIMEOUT = 20.0
CRAWL_DELAY_SECONDS = 1.0
# A ceiling, not a target. The plan's own budgets add up to about fifty; this
# only matters if somebody raises them.
MAX_PAGES = 60

# How much of a sitemap is read while looking for candidates. A large shop
# lists tens of thousands of products across dozens of files, and the plan
# will choose twenty of them — so reading every file would spend most of the
# crawl's requests on a list it then throws away.
MAX_SITEMAPS = 10
MAX_SITEMAP_URLS = 3000

# "Slow down", in the three ways a shop says it. 430 is Shopify's own.
THROTTLED = (429, 430, 503)
# How long to wait when the shop does not say, and the longest we will wait
# when it does. A shop asking for five minutes is asking us to go away.
THROTTLE_PAUSE_SECONDS = 8.0
MAX_THROTTLE_PAUSE_SECONDS = 30.0
# After this many refusals in a row the shop means it, and carrying on would
# be exactly the behaviour its limit exists to stop.
MAX_CONSECUTIVE_THROTTLES = 3

# Chrome, navigation, legal boilerplate — present on every page and therefore
# useless for telling one brand's voice from another's.
STRIP_SELECTORS = (
    "script",
    "style",
    "noscript",
    "nav",
    "header",
    "footer",
    "svg",
    "form",
    "iframe",
    "[aria-hidden='true']",
)

# A line appearing on this share of pages is site furniture, not brand voice.
# Catching it by repetition rather than by selector is what makes this work on
# any theme, including ones we have never seen.
BOILERPLATE_RATIO = 0.5
MIN_PAGES_FOR_BOILERPLATE = 4


@dataclass(frozen=True, slots=True)
class Page:
    url: str
    title: str
    text: str
    kind: str  # product | page | blog | collection | home
    images: tuple[str, ...] = ()
    # What the page is for — about, shipping, returns, faq… — where `kind` is
    # only what its address looks like. See `crawl_plan`.
    role: str = ""

    @property
    def word_count(self) -> int:
        return len(self.text.split())


@dataclass
class CrawlReport:
    pages: list[Page] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    robots_blocked: int = 0
    # What the home page states outside its body text: the announcement bar,
    # the menu, social accounts. None when the home page could not be read.
    facts: SiteFacts | None = None
    # The pages that were actually read, with the role each was read as.
    read: list[Target] = field(default_factory=list)
    # Addresses the shop answered "not here" for. Different from a page that
    # timed out or was refused: these are gone, and what was learned from
    # them should go too.
    gone: list[str] = field(default_factory=list)
    # The crawl stopped early because the shop asked it to. What it did not
    # reach is unknown, and must not be mistaken for missing.
    cut_short: bool = False

    @property
    def coverage(self) -> dict[str, list[str]]:
        """Which pages a brand is expected to have were found, and which not."""
        return crawl_plan.coverage(self.read)

    @property
    def words(self) -> int:
        return sum(page.word_count for page in self.pages)


def classify(url: str) -> str:
    path = urlparse(url).path
    for marker, kind in (
        ("/products/", "product"),
        ("/pages/", "page"),
        ("/policies/", "page"),
        ("/blogs/", "blog"),
        ("/collections/", "collection"),
    ):
        if marker in path:
            return kind
    return "home"


# Shopify serves one image at many sizes from the same path, distinguished by a
# query string (?v=, &width=). Keeping every variant would fill the inspector
# with duplicates of the same photograph, so the query is dropped when deciding
# whether an image has been seen before.
MAX_IMAGES_PER_PAGE = 12
# How many are read off a page before the ones every page shares are removed.
# The limit of twelve used to be applied here, in the order the page lists
# them — and a page lists its menu first. On a shop with a picture menu the
# twelve were the menu's thumbnails, the same twelve on every page, and not
# one photograph from the page itself was kept.
MAX_IMAGES_READ = 80
TRACKING_PIXEL_HINTS = ("/cdn/shop/t/", "pixel", "spacer", "1x1", "blank.")


def _absolutise(src: str, page_url: str) -> str | None:
    """Resolve an image reference against the page it was found on.

    Themes mix absolute URLs, root-relative paths and protocol-relative `//cdn`
    references in the same document. Data URIs are dropped: they are almost
    always an inline placeholder swapped out by lazy-loading, so keeping one
    means keeping the blur rather than the photograph.
    """
    src = src.strip()
    if not src or src.startswith("data:"):
        return None
    absolute = urljoin(page_url, src)
    return absolute if absolute.startswith(("http://", "https://")) else None


def extract_images(html: str, page_url: str, limit: int = MAX_IMAGES_READ) -> list[str]:
    """Image URLs on a page, in document order, deduplicated by path.

    Lazy-loading themes leave the real image in `data-src` or the largest entry
    of a `srcset` while `src` holds a placeholder, so all three are read and the
    first that resolves wins.

    A hero is as often a `<picture>` with its files on `<source>` tags, or a
    video with a poster frame, as it is an `<img>` — and those are the scene
    photographs a brand leads with, so they are read too.
    """
    tree = LexborHTMLParser(html)
    for selector in STRIP_SELECTORS:
        for node in tree.css(selector):
            node.decompose()

    found: list[str] = []
    seen_paths: set[str] = set()
    for node in tree.css("img, picture source, video[poster]"):
        candidates = [
            node.attributes.get("data-src"),
            node.attributes.get("src") if node.tag == "img" else None,
            node.attributes.get("poster") if node.tag == "video" else None,
        ]
        srcset = node.attributes.get("srcset") or node.attributes.get("data-srcset")
        if srcset:
            # "url 400w, url 800w" — the last entry is conventionally the largest.
            candidates.append(srcset.split(",")[-1].strip().split(" ")[0])

        for candidate in candidates:
            if not candidate:
                continue
            url = _absolutise(candidate, page_url)
            if url is None:
                continue
            if any(hint in url.lower() for hint in TRACKING_PIXEL_HINTS):
                break
            path = urlparse(url).path
            if path in seen_paths:
                break
            seen_paths.add(path)
            found.append(url)
            break

        if len(found) >= limit:
            break
    return found


def strip_image_furniture(images_by_url: dict[str, list[str]]) -> dict[str, list[str]]:
    """Drop the pictures every page shares, then keep each page's first few.

    The same idea as the text pass, for the same reason. A menu's thumbnails,
    a payment strip and a newsletter banner are on every page, so a picture
    seen on half of them is furniture and says nothing about any one page.
    What is left is what that page is actually showing: its hero, its banner,
    its product.
    """
    pages = [url for url, images in images_by_url.items() if images]
    if len(pages) < MIN_PAGES_FOR_BOILERPLATE:
        return {url: images[:MAX_IMAGES_PER_PAGE] for url, images in images_by_url.items()}

    seen: dict[str, int] = {}
    for url in pages:
        for path in {urlparse(image).path for image in images_by_url[url]}:
            seen[path] = seen.get(path, 0) + 1
    threshold = max(3, int(len(pages) * BOILERPLATE_RATIO))
    furniture = {path for path, count in seen.items() if count >= threshold}

    log.info("storefront.image_furniture_removed", images=len(furniture), pages=len(pages))
    return {
        url: [image for image in images if urlparse(image).path not in furniture][
            :MAX_IMAGES_PER_PAGE
        ]
        for url, images in images_by_url.items()
    }


def extract_text(html: str) -> tuple[str, list[str]]:
    """Return (title, content lines) with chrome removed.

    Lines rather than one blob, because the boilerplate pass below works by
    spotting lines that repeat across pages.
    """
    tree = LexborHTMLParser(html)
    for selector in STRIP_SELECTORS:
        for node in tree.css(selector):
            node.decompose()

    title_node = tree.css_first("title")
    title = title_node.text(strip=True) if title_node else ""

    # Prefer the page's main region when the theme marks one: it is the single
    # most reliable signal of "this is the content, the rest is furniture".
    root = tree.css_first("main") or tree.css_first("[role=main]") or tree.body
    raw = root.text(separator="\n", strip=True) if root else ""

    lines = [re.sub(r"\s+", " ", line).strip() for line in raw.split("\n")]
    return title, [line for line in lines if line]


MAX_STRUCTURED_LINES = 40


def structured_lines(html: str) -> list[str]:
    """What a page states as data rather than as text, written out as sentences.

    A product page publishes its star rating for search engines, and an FAQ
    its questions and answers — often the only place the answers exist as
    text, since the page draws them with a script when a question is opened.
    None of it was read: the crawler took the visible text and discarded the
    `<script>` tags, structured data included.

    Returned as lines to add to the page's text, so the knowledge base and
    the claim checker see them through the path they already use. A rating
    quoted in an email is then a rating the shop itself publishes.
    """
    import json

    tree = LexborHTMLParser(html)
    items: list[dict[str, object]] = []

    def collect(value: object) -> None:
        if isinstance(value, list):
            for entry in value:
                collect(entry)
        elif isinstance(value, dict):
            items.append(value)
            collect(value.get("@graph"))

    for node in tree.css('script[type="application/ld+json"]'):
        try:
            collect(json.loads(node.text() or ""))
        except (ValueError, TypeError):
            continue

    def kinds(item: dict[str, object]) -> set[str]:
        raw = item.get("@type")
        return (
            {raw}
            if isinstance(raw, str)
            else {str(v) for v in raw or []}
            if isinstance(raw, list)
            else set()
        )

    def plain(value: object) -> str:
        """Text out of what is often HTML, and often HTML that has been escaped.

        A theme prints an answer's markup into JSON by escaping it, so the
        value arrives as `&lt;p&gt;Yes&lt;/p&gt;` — and sometimes escaped
        twice. Unescaped until it stops changing, then stripped of tags.
        """
        from html import unescape

        text = str(value or "")
        for _ in range(3):
            unescaped = unescape(text)
            if unescaped == text:
                break
            text = unescaped
        text = re.sub(r"<[^>]+>", " ", text)
        return re.sub(r"\s+", " ", text).strip()

    lines: list[str] = []
    for item in items:
        types = kinds(item)
        if types & {"Product", "ProductGroup"}:
            rating = item.get("aggregateRating")
            if isinstance(rating, dict):
                try:
                    value = float(str(rating.get("ratingValue")))
                    best = float(str(rating.get("bestRating") or 5))
                except ValueError:
                    continue
                count = str(rating.get("reviewCount") or rating.get("ratingCount") or "").strip()
                if 0 < value <= best:
                    name = plain(item.get("name"))
                    reviews = (
                        f", from {count} reviews" if count.isdigit() and int(count) > 0 else ""
                    )
                    lines.append(
                        f"Customer rating{' for ' + name if name else ''}: "
                        f"{value:g} out of {best:g}{reviews}."
                    )
        if "FAQPage" in types:
            entries = item.get("mainEntity")
            for entry in entries if isinstance(entries, list) else []:
                if not isinstance(entry, dict):
                    continue
                answer = entry.get("acceptedAnswer")
                question = plain(entry.get("name"))
                text = plain(answer.get("text") if isinstance(answer, dict) else "")
                if question and text:
                    lines.append(f"Q: {question} A: {text[:600]}")
    return list(dict.fromkeys(lines))[:MAX_STRUCTURED_LINES]


def strip_boilerplate(pages: list[tuple[str, str, list[str]]]) -> list[tuple[str, str, str]]:
    """Drop lines that repeat across the site.

    Theme chrome is, by definition, the text every page shares — a cart drawer,
    a currency selector, a cookie notice. Selectors only catch the markup we
    thought to name; repetition catches the rest, on any theme.

    Without this, every chunk opens with the same hundred words and the
    embeddings all crowd together: retrieval then scores highly while returning
    the cart, which is worse than returning nothing because it looks like it
    worked.
    """
    if len(pages) < MIN_PAGES_FOR_BOILERPLATE:
        return [(url, title, " ".join(lines)) for url, title, lines in pages]

    seen: dict[str, int] = {}
    for _, _, lines in pages:
        for line in set(lines):
            seen[line] = seen.get(line, 0) + 1

    threshold = max(2, int(len(pages) * BOILERPLATE_RATIO))
    furniture = {line for line, count in seen.items() if count >= threshold}

    cleaned: list[tuple[str, str, str]] = []
    for url, title, lines in pages:
        kept = [line for line in lines if line not in furniture]
        cleaned.append((url, title, " ".join(kept)))

    log.info(
        "storefront.boilerplate_removed",
        lines_dropped=len(furniture),
        pages=len(pages),
    )
    return cleaned


class StorefrontCrawler:
    """Polite, single-origin crawler for one storefront."""

    def __init__(
        self,
        base_url: str,
        *,
        storefront_password: str | None = None,
        max_pages: int = MAX_PAGES,
        delay: float = CRAWL_DELAY_SECONDS,
    ) -> None:
        parsed = urlparse(base_url if "://" in base_url else f"https://{base_url}")
        self.origin = f"{parsed.scheme}://{parsed.netloc}"
        self.storefront_password = storefront_password
        self.max_pages = max_pages
        self.delay = delay
        self._robots: RobotFileParser | None = None

    def _same_origin(self, url: str) -> bool:
        return urlparse(url).netloc == urlparse(self.origin).netloc

    async def _load_robots(self, client: httpx.AsyncClient) -> None:
        parser = RobotFileParser()
        try:
            response = await client.get(f"{self.origin}/robots.txt")
            parser.parse(response.text.splitlines() if response.status_code == 200 else [])
        except httpx.HTTPError:
            # Unreadable robots.txt is not permission to ignore it, but it is also
            # not a reason to refuse to crawl a site that may simply not have one.
            parser.parse([])
        self._robots = parser

    def _allowed(self, url: str) -> bool:
        return self._robots.can_fetch(USER_AGENT, url) if self._robots else True

    async def _unlock(self, client: httpx.AsyncClient) -> bool:
        """Get past a development store's storefront password.

        Only ever used in development: a real merchant's storefront is public, and
        a password wall is the signal that this is a dev store.
        """
        if not self.storefront_password:
            return False
        response = await client.post(
            f"{self.origin}/password",
            data={
                "form_type": "storefront_password",
                "utf8": "✓",
                "password": self.storefront_password,
            },
        )
        # Confirm by asking the storefront, not by inspecting cookie names: the
        # proof that the password worked is that the home page stops redirecting
        # to /password.
        probe = await client.get(self.origin, follow_redirects=False)
        unlocked = probe.status_code == 200 or "/password" not in probe.headers.get("location", "")
        log.info(
            "storefront.unlock",
            origin=self.origin,
            unlocked=unlocked,
            status=response.status_code,
        )
        return unlocked

    async def discover(self, client: httpx.AsyncClient) -> list[Candidate]:
        """Pages the sitemap lists, with when each last changed.

        Shopify keeps the sitemap current for us, which makes it complete and
        authoritative — but it is a list of everything, in no useful order.
        What it returns here are candidates; `crawl_plan` chooses among them.
        """
        found: dict[str, Candidate] = {}
        queue = [f"{self.origin}/sitemap.xml"]
        seen_sitemaps: set[str] = set()

        while queue and len(seen_sitemaps) < MAX_SITEMAPS and len(found) < MAX_SITEMAP_URLS:
            # Product lists last. A large shop splits its catalogue over many
            # files, and read in the order the index gives them they use the
            # whole allowance before the pages, collections and articles —
            # one small file each — are reached. On the first real shop this
            # read, the articles file was seventh of seven and never opened.
            queue.sort(key=lambda url: "sitemap_products" in urlparse(url).path)
            sitemap = queue.pop(0)
            if sitemap in seen_sitemaps:
                continue
            seen_sitemaps.add(sitemap)

            try:
                response = await client.get(sitemap)
            except httpx.HTTPError:
                continue
            if response.status_code != 200:
                continue

            # One entry at a time, so a `lastmod` is read with the `loc` it
            # belongs to. Shopify nests `<image:loc>` inside product entries;
            # the pattern asks for a bare `<loc>` and so never sees those.
            for entry in re.findall(
                r"<(?:url|sitemap)\b[^>]*>(.*?)</(?:url|sitemap)>", response.text, re.S
            ):
                loc = re.search(r"<loc>\s*([^<]+?)\s*</loc>", entry)
                if loc is None:
                    continue
                location = loc.group(1).replace("&amp;", "&").strip()
                if not self._same_origin(location):
                    continue
                # Shopify's child sitemaps look like
                # sitemap_products_1.xml?from=…&to=…, so the suffix has to be
                # tested on the path, not the whole URL. Testing the whole URL
                # made every child sitemap look like a content page, and the
                # crawler parsed raw XML as HTML instead of finding products.
                if urlparse(location).path.endswith(".xml"):
                    queue.append(location)
                elif location not in found:
                    lastmod = re.search(r"<lastmod>\s*([^<]+?)\s*</lastmod>", entry)
                    found[location] = Candidate(
                        url=location,
                        source=crawl_plan.FROM_SITEMAP,
                        lastmod=lastmod.group(1) if lastmod else "",
                    )

            await asyncio.sleep(self.delay)

        return list(found.values())[:MAX_SITEMAP_URLS]

    async def _home(self, client: httpx.AsyncClient) -> str | None:
        """The home page's HTML, or None if it cannot be read as a shop.

        A storefront behind a password answers every address with its login
        page, and reading that as the home page would record "Enter store
        using password" as the brand's headline.
        """
        url = f"{self.origin}/"
        if not self._allowed(url):
            return None
        try:
            response = await client.get(url)
        except httpx.HTTPError:
            return None
        if response.status_code != 200 or urlparse(str(response.url)).path.startswith("/password"):
            return None
        return response.text

    async def _fetch(self, client: httpx.AsyncClient, url: str) -> httpx.Response:
        """One page, waiting once if the shop asks us to slow down.

        A refusal used to be recorded as a skipped page and the crawl moved
        straight on to the next request, which is the one thing a rate limit
        asks a client not to do. Now it waits as long as it was told to —
        within reason — and asks once more.
        """
        response = await client.get(url)
        if response.status_code not in THROTTLED:
            return response

        try:
            asked = float(response.headers.get("retry-after", ""))
        except ValueError:
            asked = THROTTLE_PAUSE_SECONDS
        # No delay configured means a test against a loopback server, where
        # waiting eight seconds would prove nothing.
        pause = min(max(asked, 0.0), MAX_THROTTLE_PAUSE_SECONDS) if self.delay else 0.0
        log.info("storefront.throttled", url=url, status=response.status_code, pause=pause)
        await asyncio.sleep(pause)
        return await client.get(url)

    async def crawl(self) -> CrawlReport:
        report = CrawlReport()

        async with httpx.AsyncClient(
            timeout=REQUEST_TIMEOUT,
            follow_redirects=True,
            headers={"User-Agent": USER_AGENT},
        ) as client:
            await self._load_robots(client)
            await self._unlock(client)

            # The home page first, for two reasons: its header and footer hold
            # facts the text crawl is about to throw away, and its links are
            # the brand's own list of which pages matter.
            home_url = crawl_plan.canonical(f"{self.origin}/")
            home_html = await self._home(client)
            candidates: list[Candidate] = []
            if home_html is not None:
                report.facts = site_regions.read_home(home_html, self.origin)
                candidates.append(Candidate(url=home_url, source=crawl_plan.FROM_HOME))
                candidates += [
                    Candidate(url=link.url, source=crawl_plan.FROM_HOME, label=link.label)
                    for link in site_regions.links(home_html, self.origin)
                ]
                await asyncio.sleep(self.delay)

            listed = await self.discover(client)
            candidates += listed
            if home_html is None and not listed:
                report.skipped.append(
                    "no sitemap found — the storefront may be password-protected "
                    "or not yet published"
                )
                return report

            # Shopify serves these on every store and lists them nowhere.
            candidates += [
                Candidate(url=f"{self.origin}{path}", source=crawl_plan.FROM_SHOPIFY)
                for path, _ in crawl_plan.SHOPIFY_PATHS
            ]

            targets = crawl_plan.plan(candidates, max_pages=self.max_pages)

            collected: list[tuple[str, str, list[str]]] = []
            # Kept beside `collected` rather than inside it because the
            # boilerplate pass works on text alone and should not have to carry
            # anything it does not read.
            images_by_url: dict[str, list[str]] = {}
            target_by_url: dict[str, Target] = {}
            data_by_url: dict[str, list[str]] = {}
            seen_data: set[str] = set()

            throttled_in_a_row = 0

            for target in targets:
                url = target.url
                if throttled_in_a_row >= MAX_CONSECUTIVE_THROTTLES:
                    # The pages that matter most were read first, so stopping
                    # here loses the tail of the catalogue and not About.
                    left = len(targets) - targets.index(target)
                    report.skipped.append(
                        f"the shop asked us to slow down, so the last {left} pages "
                        "were left for the next crawl"
                    )
                    report.cut_short = True
                    break
                if not self._allowed(url):
                    report.robots_blocked += 1
                    continue

                if url == home_url and home_html is not None:
                    # Already in hand; a second request would only prove the
                    # shop still answers.
                    html = home_html
                else:
                    try:
                        response = await self._fetch(client, url)
                    except httpx.HTTPError as exc:
                        report.skipped.append(f"{url}: {type(exc).__name__}")
                        continue
                    # Serialised and spaced: a storefront is a shop, not a
                    # test target.
                    await asyncio.sleep(self.delay)
                    throttled = response.status_code in THROTTLED
                    throttled_in_a_row = throttled_in_a_row + 1 if throttled else 0
                    if response.status_code != 200:
                        # A standard address the shop has not filled in is not
                        # a failure of the crawl, and listing it as one would
                        # bury the skips that are.
                        if target.source != crawl_plan.FROM_SHOPIFY:
                            report.skipped.append(f"{url}: HTTP {response.status_code}")
                        if response.status_code in (404, 410):
                            report.gone.append(url)
                        continue
                    html = response.text

                title, lines = extract_text(html)
                collected.append((url, title, lines))
                # Each stated once, on the first page that has it. A shop
                # prints the same seven questions under every product, and
                # seven copies would be read as furniture and all removed.
                fresh = [line for line in structured_lines(html) if line not in seen_data]
                seen_data.update(fresh)
                data_by_url[url] = fresh
                images_by_url[url] = extract_images(html, url)
                target_by_url[url] = target

        # Furniture can only be spotted once every page is in hand, so the length
        # check waits until after it is removed: before stripping, a page that is
        # nothing but chrome still looks substantial.
        images_by_url = strip_image_furniture(images_by_url)

        for url, title, body in strip_boilerplate(collected):
            # Added after the furniture pass, which would otherwise have its
            # say about lines it was never meant for. Only what the visible
            # text does not already say: an answer printed on the page and
            # again in its structured data is one answer.
            said = re.sub(r"\s+", " ", body).lower()
            extra = [
                line
                for line in data_by_url.get(url, [])
                if re.sub(r"\s+", " ", line.split(" A: ", 1)[-1][:80]).lower() not in said
            ]
            text = " ".join([body, *extra]).strip()
            if len(text.split()) < 25:
                report.skipped.append(f"{url}: no content beyond site furniture")
                continue
            target = target_by_url[url]
            report.read.append(target)
            report.pages.append(
                Page(
                    url=url,
                    title=title,
                    text=text,
                    kind=classify(url),
                    images=tuple(images_by_url.get(url, ())),
                    role=target.role,
                )
            )

        log.info(
            "storefront.crawled",
            origin=self.origin,
            pages=len(report.pages),
            words=report.words,
            images=sum(len(page.images) for page in report.pages),
            blocked=report.robots_blocked,
            roles=sorted({page.role for page in report.pages}),
            missing=report.coverage["missing"],
        )
        return report
