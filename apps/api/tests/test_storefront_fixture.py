"""Crawl a realistic storefront end to end.

The fixture under tests/fixtures/storefront is a small brand with an About page,
six written product descriptions and a shipping policy — roughly 900 words of
actual voice, wrapped in the same chrome a Shopify theme produces.

It exists because the two worst bugs in this crawler so far were both invisible
to canned-page tests: a sitemap whose query string defeated a suffix check, and
boilerplate that made every chunk score highly while returning the cart. Those
only appear when something crawls a whole site. This gives us that, repeatably,
without depending on a live store's contents.
"""

import http.server
import re
import socketserver
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import ClassVar

import pytest

from sendox_api.clients.storefront import StorefrontCrawler
from sendox_api.services.brand_knowledge import chunks_from_pages

FIXTURES = Path(__file__).parent / "fixtures" / "storefront"


class _Handler(http.server.SimpleHTTPRequestHandler):
    """Serves the fixture, rewriting the port the sitemaps were written with."""

    # Shopify-shaped URLs mapped onto flat fixture files, so the crawler sees
    # the paths it will see in production and classification is exercised.
    ROUTES: ClassVar[dict[str, str]] = {
        "/": "index.html",
        "/pages/about": "pages-about.html",
        "/pages/shipping-and-returns": "pages-faq.html",
        "/products/ridgeline-parka": "products-ridgeline-parka.html",
        "/products/summit-liner-gloves": "products-summit-liner-gloves.html",
        "/products/boundary-fleece": "products-boundary-fleece.html",
        "/products/tarn-rain-pant": "products-tarn-rain-pant.html",
        "/products/field-beanie": "products-field-beanie.html",
        "/products/approach-pack-28": "products-approach-pack.html",
        "/blogs/journal/why-our-range-is-small": "blogs-journal-why-small-range.html",
    }

    def translate_path(self, path: str) -> str:
        route = path.split("?", 1)[0]
        name = self.ROUTES.get(route, route.lstrip("/"))
        return str(FIXTURES / name)

    def do_GET(self) -> None:  # name fixed by the base class
        target = Path(self.translate_path(self.path))
        if not target.is_file():
            self.send_error(404)
            return
        # The sitemaps carry an {origin} placeholder so the fixture is not tied
        # to one hostname: whatever address the crawler used to reach us is the
        # address it must see in the sitemap, or every URL looks off-origin.
        origin = f"http://{self.headers.get('Host', '127.0.0.1')}".encode()
        body = target.read_bytes().replace(b"{origin}", origin)
        kind = "application/xml" if target.suffix == ".xml" else "text/html"
        self.send_response(200)
        self.send_header("Content-Type", f"{kind}; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args: object) -> None:
        """Silence the default access log."""


@pytest.fixture(scope="module")
def storefront() -> Iterator[str]:
    with socketserver.TCPServer(("127.0.0.1", 0), _Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_address[1]}"
        finally:
            server.shutdown()
            thread.join(timeout=5)


@pytest.fixture(scope="module")
async def crawled(storefront: str):  # type: ignore[no-untyped-def]
    # No delay: this is our own loopback server, not someone's shop.
    return await StorefrontCrawler(storefront, delay=0).crawl()


async def test_every_page_is_found_through_the_sitemap(crawled) -> None:  # type: ignore[no-untyped-def]
    """Child sitemaps carry a query string, which once defeated the suffix check."""
    assert len(crawled.pages) == 10


async def test_site_furniture_never_reaches_the_text(crawled) -> None:  # type: ignore[no-untyped-def]
    """The bug this guards: boilerplate made every chunk score highly on the cart."""
    furniture = [
        "Skip to content",
        "Your cart is empty",
        "Log in to check out faster",
        "Subscribe to our newsletter",
        "Free shipping on orders over 150 USD",  # the announcement bar, on every page
    ]
    for page in crawled.pages:
        for phrase in furniture:
            assert phrase not in page.text, f"{phrase!r} survived on {page.url}"


async def test_the_brand_voice_survives(crawled) -> None:  # type: ignore[no-untyped-def]
    """Stripping chrome must not take the content with it."""
    everything = " ".join(page.text for page in crawled.pages)

    assert "We write plainly and we do not oversell" in everything
    assert "three-layer waterproof shell" in everything
    assert "Returns are accepted within 60 days" in everything


async def test_a_claim_stated_once_is_not_mistaken_for_furniture(crawled) -> None:  # type: ignore[no-untyped-def]
    """Shipping terms appear on one page, so they must survive the repetition pass."""
    everything = " ".join(page.text for page in crawled.pages)

    assert "Repairs are free for the first three years" in everything


async def test_pages_are_classified(crawled) -> None:  # type: ignore[no-untyped-def]
    kinds = {page.kind for page in crawled.pages}

    assert "product" in kinds
    assert "page" in kinds
    assert "blog" in kinds


async def test_chunking_produces_usable_passages(crawled) -> None:  # type: ignore[no-untyped-def]
    import uuid

    chunks = chunks_from_pages(uuid.uuid4(), crawled.pages)

    assert len(chunks) >= len(crawled.pages)
    # Nothing so short it carries no meaning on its own.
    assert all(len(chunk.text.split()) >= 20 for chunk in chunks)
    assert all(chunk.metadata["source_url"] for chunk in chunks)


async def test_the_crawl_yields_enough_voice_to_learn_from(crawled) -> None:  # type: ignore[no-untyped-def]
    """A floor on signal.

    The live development store yields ~1,085 words, almost all variant labels.
    A brand with real copy clears this comfortably; the number is here so the
    difference is visible rather than argued about.
    """
    assert crawled.words >= 700


def test_the_fixture_looks_like_a_real_shopify_page() -> None:
    """If the fixture stops resembling a theme, these tests stop proving anything."""
    home = (FIXTURES / "index.html").read_text()

    assert "cart-drawer" in home
    assert "announcement-bar" in home
    assert re.search(r"<nav>.*</nav>", home, re.S)
    # The wrappers Shopify itself adds around a theme's header and footer,
    # which is what lets the crawler find those regions on any theme.
    assert "shopify-section-group-header-group" in home
    assert "shopify-section-group-footer-group" in home


async def test_images_are_extracted_without_duplicates_or_placeholders(crawled) -> None:  # type: ignore[no-untyped-def]
    """Theme markup is hostile to naive image extraction, in four specific ways.

    The fixture's home page carries one of each: a protocol-relative logo, a
    lazy-loaded hero whose `src` is an inline placeholder, the same photograph
    twice at different widths, and a tracking pixel.
    """
    home = next(page for page in crawled.pages if page.kind == "home")

    assert any(url.endswith("logo.png?v=1700000000") for url in home.images)
    # The real hero, taken from data-src rather than the base64 placeholder.
    assert any("hero-ridgeline.jpg" in url for url in home.images)
    assert not any(url.startswith("data:") for url in home.images)
    # The largest srcset entry wins, and the second, smaller copy of the same
    # photograph is not listed again.
    assert sum(1 for url in home.images if "lookbook.jpg" in url) == 1
    assert any("lookbook.jpg?width=1200" in url for url in home.images)
    assert not any("tracking-pixel" in url for url in home.images)


async def test_pages_without_images_report_none(crawled) -> None:  # type: ignore[no-untyped-def]
    """Absence must be an empty tuple, not a crash or a borrowed list."""
    bare = [page for page in crawled.pages if not page.images]

    assert bare, "the fixture should still contain pages with no imagery"
    assert all(page.images == () for page in bare)


# ------------------------------------------------------------ the guided crawl


async def test_each_page_is_read_as_what_it_is_for(crawled) -> None:  # type: ignore[no-untyped-def]
    """Two `/pages/…` addresses, two different purposes."""
    roles = {page.url.rsplit("/", 1)[-1]: page.role for page in crawled.pages}

    assert roles["about"] == "about"
    # Named for both; returns is the more specific of the two.
    assert roles["shipping-and-returns"] == "returns"
    assert roles["ridgeline-parka"] == "product"
    assert roles["why-our-range-is-small"] == "blog"


async def test_the_pages_that_matter_are_read_before_the_catalogue(crawled) -> None:  # type: ignore[no-untyped-def]
    """A crawl cut short must already hold About and the policies."""
    order = [target.role for target in crawled.read]

    assert order[0] == "home"
    assert order.index("about") < order.index("product")
    assert order.index("returns") < order.index("product")


async def test_the_home_page_is_fetched_once(storefront: str) -> None:
    """It is read for its facts and again as a page — from the same response."""
    seen: list[str] = []
    original = _Handler.do_GET

    def counting(self: _Handler) -> None:
        seen.append(self.path)
        original(self)

    _Handler.do_GET = counting  # type: ignore[method-assign]
    try:
        await StorefrontCrawler(storefront, delay=0).crawl()
    finally:
        _Handler.do_GET = original  # type: ignore[method-assign]

    assert seen.count("/") == 1


async def test_the_shops_machinery_is_not_crawled(storefront: str) -> None:
    """The home page links to the cart, the login and the legal pages."""
    seen: list[str] = []
    original = _Handler.do_GET

    def recording(self: _Handler) -> None:
        seen.append(self.path)
        original(self)

    _Handler.do_GET = recording  # type: ignore[method-assign]
    try:
        report = await StorefrontCrawler(storefront, delay=0).crawl()
    finally:
        _Handler.do_GET = original  # type: ignore[method-assign]

    for path in (
        "/cart",
        "/account/login",
        "/policies/privacy-policy",
        "/policies/terms-of-service",
    ):
        assert path not in seen
    # Shopify's own policy addresses are tried, and this shop has not written
    # them. That is not a failed crawl and must not be reported as one.
    assert "/policies/refund-policy" in seen
    assert not any("/policies/" in line for line in report.skipped)


async def test_the_header_and_footer_are_read_as_facts(crawled) -> None:  # type: ignore[no-untyped-def]
    """The text crawl deletes them. These are what it was throwing away."""
    facts = crawled.facts

    assert facts.announcements == ["Free shipping on orders over 150 USD"]
    assert facts.navigation[:3] == ["Jackets", "Gloves", "Our story"]
    assert facts.name == "Northwind Supply"
    assert facts.sources["name"] == "structured data"
    assert facts.logo_url.endswith("/cdn/shop/files/northwind-mark.png")
    assert facts.headline.startswith("Gear that has already been tested")
    # One from structured data, one from a footer link with its tracking
    # query removed — and the share button is not an account.
    assert facts.socials["tiktok"] == "https://www.tiktok.com/@northwindsupply"
    assert facts.socials["instagram"] == "https://www.instagram.com/northwindsupply/"
    assert "facebook" not in facts.socials


async def test_what_was_not_found_is_said(crawled) -> None:  # type: ignore[no-untyped-def]
    """Silence would look the same as "this brand has no FAQ"."""
    coverage = crawled.coverage

    assert "about" in coverage["found"]
    # One page, named for both, answers for both.
    assert "shipping" in coverage["found"]
    assert "returns" in coverage["found"]
    assert "faq" in coverage["missing"]
    assert "contact" in coverage["missing"]


async def test_a_shop_that_says_slow_down_is_asked_once_more(storefront: str) -> None:
    """A refusal used to cost the page. Now it costs a pause."""
    refused: list[str] = []
    original = _Handler.do_GET

    def flaky(self: _Handler) -> None:
        if self.path == "/pages/about" and self.path not in refused:
            refused.append(self.path)
            self.send_response(429)
            self.send_header("Retry-After", "0")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        original(self)

    _Handler.do_GET = flaky  # type: ignore[method-assign]
    try:
        report = await StorefrontCrawler(storefront, delay=0).crawl()
    finally:
        _Handler.do_GET = original  # type: ignore[method-assign]

    assert refused == ["/pages/about"]
    assert any(page.role == "about" for page in report.pages)


async def test_a_shop_that_keeps_refusing_is_left_alone(storefront: str) -> None:
    """What was read first is kept; the rest waits for the next crawl."""
    asked: list[str] = []
    original = _Handler.do_GET

    def closed(self: _Handler) -> None:
        if self.path.startswith("/products/"):
            asked.append(self.path)
            self.send_response(430)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        original(self)

    _Handler.do_GET = closed  # type: ignore[method-assign]
    try:
        report = await StorefrontCrawler(storefront, delay=0).crawl()
    finally:
        _Handler.do_GET = original  # type: ignore[method-assign]

    # Three products were each asked for twice, and then it stopped: the other
    # three were never requested at all.
    assert len(set(asked)) == 3
    assert len(asked) == 6
    assert any("asked us to slow down" in line for line in report.skipped)
    # About and the policies come before the catalogue, so they were read.
    roles = {page.role for page in report.pages}
    assert {"home", "about", "returns"} <= roles
    assert "product" not in roles


async def test_a_page_the_shop_no_longer_has_is_reported_as_gone(storefront: str) -> None:
    """Gone is different from refused, and only gone may be forgotten."""
    original = _Handler.do_GET

    def missing(self: _Handler) -> None:
        if self.path == "/pages/about":
            self.send_error(404)
            return
        original(self)

    _Handler.do_GET = missing  # type: ignore[method-assign]
    try:
        report = await StorefrontCrawler(storefront, delay=0).crawl()
    finally:
        _Handler.do_GET = original  # type: ignore[method-assign]

    # Shopify's standard policy addresses also answer 404 on a shop that never
    # wrote them. Nothing is stored under those, so reporting them is harmless;
    # the page that matters is the one that used to exist.
    gone = [url.rsplit("/", 1)[-1] for url in report.gone if "/policies/" not in url]
    assert gone == ["about"]
    assert report.cut_short is False


async def test_a_crawl_the_shop_cut_short_says_so(storefront: str) -> None:
    original = _Handler.do_GET

    def closed(self: _Handler) -> None:
        if self.path.startswith("/products/"):
            self.send_response(429)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        original(self)

    _Handler.do_GET = closed  # type: ignore[method-assign]
    try:
        report = await StorefrontCrawler(storefront, delay=0).crawl()
    finally:
        _Handler.do_GET = original  # type: ignore[method-assign]

    assert report.cut_short is True
    # Refused is not gone: not one of the products it was turned away from.
    assert not any("/products/" in url for url in report.gone)
