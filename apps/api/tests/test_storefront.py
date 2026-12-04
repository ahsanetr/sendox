"""Storefront extraction.

The boilerplate pass is the part worth testing hardest. Without it every chunk
opens with the same hundred words of cart and navigation, every embedding
crowds into the same region, and retrieval scores *highly* while returning site
furniture — which is worse than returning nothing, because it looks like it
worked.
"""

from sendox_api.clients.storefront import (
    classify,
    extract_text,
    strip_boilerplate,
)

CHROME = [
    "Skip to content",
    "Your cart is empty",
    "Log in to check out faster",
    "Subscribe to our newsletter",
]


def _page(url: str, unique: list[str]) -> tuple[str, str, list[str]]:
    return (url, "Title", [*CHROME, *unique])


def test_lines_repeating_across_the_site_are_removed() -> None:
    pages = [
        _page("/a", ["The Ridgeline Parka is a three-layer waterproof shell."]),
        _page("/b", ["Summit Liner Gloves are merino-blend touchscreen liners."]),
        _page("/c", ["We started in a garage in 2016 after a jacket failed."]),
        _page("/d", ["Returns accepted within 60 days, worn or unworn."]),
    ]

    cleaned = strip_boilerplate(pages)

    for _, _, text in cleaned:
        for chrome in CHROME:
            assert chrome not in text
    assert "Ridgeline Parka" in cleaned[0][2]
    assert "garage in 2016" in cleaned[2][2]


def test_a_small_site_is_left_alone() -> None:
    """With two pages, everything looks repeated. Better to keep too much than
    to strip a brand's only paragraph."""
    pages = [
        _page("/a", ["The Ridgeline Parka is waterproof."]),
        _page("/b", ["Summit Liner Gloves are merino."]),
    ]

    cleaned = strip_boilerplate(pages)

    assert "Skip to content" in cleaned[0][2]


def test_content_appearing_on_a_minority_of_pages_survives() -> None:
    """A line on two of six pages is a shared product claim, not furniture."""
    shared = "Free shipping over 150 USD."
    pages = [
        _page("/a", [shared]),
        _page("/b", [shared]),
        _page("/c", ["Unique one."]),
        _page("/d", ["Unique two."]),
        _page("/e", ["Unique three."]),
        _page("/f", ["Unique four."]),
    ]

    cleaned = strip_boilerplate(pages)

    assert shared in cleaned[0][2]


def test_extraction_prefers_the_main_region() -> None:
    """When a theme marks its content, that is the most reliable signal there is."""
    html = """
    <html><head><title>Ridgeline Parka</title></head><body>
      <nav>Shop All Collections</nav>
      <div class="announcement-bar">Free shipping this week</div>
      <main><p>The Ridgeline Parka is a three-layer waterproof shell.</p></main>
      <footer>Terms and conditions</footer>
    </body></html>
    """

    title, lines = extract_text(html)
    text = " ".join(lines)

    assert title == "Ridgeline Parka"
    assert "three-layer waterproof shell" in text
    assert "Shop All Collections" not in text
    assert "Terms and conditions" not in text


def test_scripts_and_styles_never_reach_the_text() -> None:
    html = """
    <html><body><main>
      <script>window.shop = {money:'$'};</script>
      <style>.cart { display: none; }</style>
      <p>We write plainly and never oversell.</p>
    </main></body></html>
    """

    _, lines = extract_text(html)
    text = " ".join(lines)

    assert "We write plainly" in text
    assert "window.shop" not in text
    assert "display: none" not in text


def test_pages_are_classified_by_their_url() -> None:
    """Content type drives retrieval filtering later, so it must be right."""
    assert classify("https://b.example/products/parka") == "product"
    assert classify("https://b.example/pages/about") == "page"
    assert classify("https://b.example/blogs/news/winter") == "blog"
    assert classify("https://b.example/collections/outerwear") == "collection"
    assert classify("https://b.example/") == "home"


# ---------------------------------------------------- pictures, not furniture


def test_pictures_every_page_shares_are_furniture() -> None:
    """The bug: twelve menu thumbnails, the same twelve on all twenty-one pages."""
    from sendox_api.clients import storefront

    menu = [f"https://shop.example/cdn/menu-{n}.jpg?width=200" for n in range(12)]
    pages = {
        f"https://shop.example/pages/p{n}": [*menu, f"https://shop.example/cdn/hero-{n}.jpg"]
        for n in range(6)
    }

    kept = storefront.strip_image_furniture(pages)

    assert kept["https://shop.example/pages/p3"] == ["https://shop.example/cdn/hero-3.jpg"]


def test_a_small_site_keeps_its_pictures() -> None:
    """Three pages cannot say what is shared and what is coincidence."""
    from sendox_api.clients import storefront

    pages = {f"https://shop.example/p{n}": ["https://shop.example/cdn/a.jpg"] for n in range(3)}

    assert storefront.strip_image_furniture(pages) == pages


def test_a_hero_in_a_picture_tag_or_a_video_poster_is_read() -> None:
    """Scene photography is as often on a `<source>` or a poster as on an `<img>`."""
    from sendox_api.clients import storefront

    html = """<main>
      <picture><source srcset="/cdn/hero.jpg?width=800 800w, /cdn/hero.jpg?width=1600 1600w">
        <img src="data:image/gif;base64,AAAA" alt=""></picture>
      <video poster="/cdn/film-poster.jpg"></video>
    </main>"""

    found = storefront.extract_images(html, "https://shop.example/")

    assert found == [
        "https://shop.example/cdn/hero.jpg?width=1600",
        "https://shop.example/cdn/film-poster.jpg",
    ]
