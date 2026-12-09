"""Which pages a crawl reads, decided without a network.

The plan is pure on purpose. Every rule in it is a judgement about what a
brand's site is likely to look like, and each can be wrong on its own — so
each is pinned by the case that would catch it.
"""

from sendox_api.clients import crawl_plan, site_regions
from sendox_api.clients.crawl_plan import (
    FROM_HOME,
    FROM_SHOPIFY,
    FROM_SITEMAP,
    Candidate,
    plan,
    role_of,
)

SHOP = "https://shop.example"


def _urls(targets: list[crawl_plan.Target], role: str) -> list[str]:
    return [target.url.removeprefix(SHOP) for target in targets if target.role == role]


# ------------------------------------------------------------------- roles


def test_shopifys_fixed_paths_need_no_keywords() -> None:
    assert role_of(f"{SHOP}/") == "home"
    assert role_of(f"{SHOP}/products/ridgeline-parka") == "product"
    assert role_of(f"{SHOP}/collections/winter") == "collection"
    assert role_of(f"{SHOP}/blogs/journal/a-post") == "blog"


def test_a_page_is_named_by_its_address() -> None:
    assert role_of(f"{SHOP}/pages/about-us") == "about"
    assert role_of(f"{SHOP}/pages/faqs") == "faq"
    assert role_of(f"{SHOP}/pages/size-guide") == "size_guide"
    assert role_of(f"{SHOP}/policies/refund-policy") == "returns"
    assert role_of(f"{SHOP}/policies/shipping-policy") == "shipping"
    assert role_of(f"{SHOP}/pages/lookbook-2026") == "page"


def test_the_words_linking_to_a_page_name_it_when_its_address_does_not() -> None:
    """`/pages/info` is whatever the brand's menu says it is."""
    assert role_of(f"{SHOP}/pages/info", "Delivery times") == "shipping"
    assert role_of(f"{SHOP}/pages/info") == "page"


def test_other_languages_are_read_too() -> None:
    """The shops this is tested against are Norwegian."""
    assert role_of(f"{SHOP}/pages/om-oss") == "about"
    assert role_of(f"{SHOP}/pages/kundeservice") == "contact"
    assert role_of(f"{SHOP}/pages/x", "Frakt og levering") == "shipping"
    assert role_of(f"{SHOP}/pages/x", "Størrelsesguide") == "size_guide"
    assert role_of(f"{SHOP}/pages/x", "Über uns") == "about"
    assert role_of(f"{SHOP}/pages/x", "Bytte og retur") == "returns"


def test_a_keyword_only_matches_from_the_start_of_a_word() -> None:
    """`retur` is Norwegian for a return and is also inside `couture`."""
    assert role_of(f"{SHOP}/pages/couture") == "page"
    assert role_of(f"{SHOP}/pages/returns") == "returns"


def test_a_page_named_for_two_things_is_filed_under_the_more_specific() -> None:
    assert role_of(f"{SHOP}/pages/shipping-and-returns") == "returns"
    assert crawl_plan.topics_of(f"{SHOP}/pages/shipping-and-returns") == ["returns", "shipping"]


# -------------------------------------------------------------------- plan


def test_the_catalogue_cannot_spend_the_whole_budget() -> None:
    """The bug this replaces: 120 products, and About was never opened."""
    candidates = [Candidate(f"{SHOP}/products/p{n}", FROM_SITEMAP) for n in range(300)] + [
        Candidate(f"{SHOP}/pages/about", FROM_SITEMAP)
    ]

    targets = plan(candidates)

    assert len(_urls(targets, "product")) == crawl_plan.BUDGETS["product"]
    assert _urls(targets, "about") == ["/pages/about"]


def test_what_the_home_page_links_to_goes_first() -> None:
    """The home page is the brand's own answer to which products matter."""
    candidates = [Candidate(f"{SHOP}/products/p{n}", FROM_SITEMAP) for n in range(40)]
    candidates.append(Candidate(f"{SHOP}/products/bestseller", FROM_HOME, label="Bestseller"))

    assert _urls(plan(candidates), "product")[0] == "/products/bestseller"


def test_the_newest_writing_is_read_first() -> None:
    candidates = [
        Candidate(f"{SHOP}/blogs/news/old-{n}", FROM_SITEMAP, lastmod=f"2024-01-{n + 10}")
        for n in range(10)
    ]
    candidates.append(Candidate(f"{SHOP}/blogs/news/latest", FROM_SITEMAP, lastmod="2026-11-30"))

    posts = _urls(plan(candidates), "blog")

    assert posts[0] == "/blogs/news/latest"
    assert len(posts) == crawl_plan.BUDGETS["blog"]


def test_one_page_is_read_once_however_it_is_spelled() -> None:
    candidates = [
        Candidate(f"{SHOP}/products/parka", FROM_SITEMAP),
        Candidate(f"{SHOP}/products/parka?variant=42", FROM_HOME, label="The parka"),
        Candidate(f"{SHOP}/products/parka/", FROM_SITEMAP),
        Candidate(f"{SHOP}/collections/winter/products/parka", FROM_HOME),
    ]

    targets = plan(candidates)

    assert _urls(targets, "product") == ["/products/parka"]
    # The better of the sources it was seen from, and the words it was given.
    assert targets[0].source == FROM_HOME
    assert targets[0].label == "The parka"


def test_translations_and_machinery_are_left_out() -> None:
    candidates = [
        Candidate(f"{SHOP}/pages/about", FROM_SITEMAP),
        Candidate(f"{SHOP}/en/pages/about", FROM_SITEMAP),
        Candidate(f"{SHOP}/de-de/pages/about", FROM_SITEMAP),
        Candidate(f"{SHOP}/cart", FROM_HOME),
        Candidate(f"{SHOP}/account/login", FROM_HOME),
        Candidate(f"{SHOP}/search", FROM_HOME),
        Candidate(f"{SHOP}/cdn/shop/files/lookbook.pdf", FROM_HOME),
    ]

    assert [target.url for target in plan(candidates)] == [f"{SHOP}/pages/about"]


def test_legal_pages_are_never_read() -> None:
    """A privacy policy teaches the copy agent to sound like a lawyer."""
    candidates = [
        Candidate(f"{SHOP}/pages/privacy-policy", FROM_HOME, label="Privacy"),
        Candidate(f"{SHOP}/pages/terms-and-conditions", FROM_SITEMAP),
        Candidate(f"{SHOP}/pages/vilkar", FROM_HOME, label="Vilkår"),
    ]

    assert plan(candidates) == []


def test_a_ceiling_cuts_from_the_end_not_the_start() -> None:
    candidates = [
        *(Candidate(f"{SHOP}/products/p{n}", FROM_SITEMAP) for n in range(30)),
        Candidate(f"{SHOP}/", FROM_HOME),
        Candidate(f"{SHOP}/pages/about", FROM_SITEMAP),
        Candidate(f"{SHOP}/policies/refund-policy", FROM_SHOPIFY),
    ]

    roles = [target.role for target in plan(candidates, max_pages=4)]

    assert roles == ["home", "about", "returns", "product"]


# ----------------------------------------------------------------- regions


def test_a_header_group_and_the_header_inside_it_are_one_region() -> None:
    """On Shopify the group contains the tag; reading both doubles every link."""
    html = """<body><div class="shopify-section-group-header-group">
      <header><nav><a href="/pages/about">About</a></nav></header></div></body>"""

    found = site_regions.links(html, SHOP)

    assert [(link.url, link.label, link.region) for link in found] == [
        (f"{SHOP}/pages/about", "About", "header")
    ]


def test_links_off_the_shop_are_not_candidates() -> None:
    html = """<body><footer>
      <a href="https://other.example/pages/about">Partner</a>
      <a href="mailto:hi@shop.example">Email</a>
      <a href="#top">Top</a>
      <a href="/pages/contact">Contact</a></footer></body>"""

    assert [link.url for link in site_regions.links(html, SHOP)] == [f"{SHOP}/pages/contact"]


def test_an_image_link_is_named_by_its_label() -> None:
    html = (
        '<body><header><a href="/pages/about" aria-label="Our story">'
        '<img src="x"></a></header></body>'
    )

    assert site_regions.links(html, SHOP)[0].label == "Our story"


def test_an_announcement_is_a_sentence_not_a_control() -> None:
    html = """<body><div class="announcement-bar">
      <button>Previous</button><p>Free returns within 60 days</p>
      <p>Free returns within 60 days</p><p>New</p><button>Next</button></div></body>"""

    assert site_regions.read_home(html, SHOP).announcements == ["Free returns within 60 days"]


def test_a_shop_that_says_nothing_about_itself_yields_nothing() -> None:
    """Empty means "not found". It must never mean a guess."""
    facts = site_regions.read_home("<html><body><main><p>Hello</p></main></body></html>", SHOP)

    assert facts.as_dict() == {
        "name": "",
        "description": "",
        "headline": "",
        "announcements": [],
        "promotions": [],
        "navigation": [],
        "socials": {},
        "contact": {},
        "logo_url": "",
        "sources": {},
    }


# ------------------------------------------- what the findings are used for


def test_a_footer_links_only_to_pages_that_were_read() -> None:
    """A guessed address in every email's footer is worse than no link."""
    from types import SimpleNamespace

    from sendox_api.design import derive

    profile = SimpleNamespace(
        site_facts={
            "pages": {
                "returns": {"url": f"{SHOP}/pages/shipping-and-returns", "label": "Frakt og retur"},
                "shipping": {
                    "url": f"{SHOP}/pages/shipping-and-returns",
                    "label": "Frakt og retur",
                },
                "contact": {"url": f"{SHOP}/pages/kontakt", "label": "Kontakt oss"},
                "about": {"url": f"{SHOP}/pages/om-oss", "label": "Om oss"},
                "faq": {"url": "", "label": "FAQ"},
            }
        }
    )

    links = derive._footer_links(profile)  # type: ignore[arg-type]

    # In the brand's own words, one link per page, and no About: a footer is
    # where people look for help.
    assert [(link.label, link.url) for link in links] == [
        ("Kontakt oss", f"{SHOP}/pages/kontakt"),
        ("Frakt og retur", f"{SHOP}/pages/shipping-and-returns"),
    ]
    assert derive._footer_links(None) == []
    assert derive._footer_links(SimpleNamespace(site_facts={})) == []  # type: ignore[arg-type]


def test_a_link_is_called_what_the_brand_called_it() -> None:
    from sendox_api.services.brand_profile import _link_label

    assert _link_label("Frakt og retur", "Shipping | Northwind") == "Frakt og retur"
    # No link text, so the page's own title without the shop's name on the end.
    assert _link_label("", "Shipping policy \u2013 Northwind Supply") == "Shipping policy"
    assert _link_label("", "Kontakt oss | Bosant") == "Kontakt oss"


# ----------------------------------------- found by reading a real shop


def test_a_blog_index_is_not_an_article() -> None:
    """Five lists of excerpts once took the whole blog budget."""
    assert role_of(f"{SHOP}/blogs/news/why-bamboo") == "blog"
    assert role_of(f"{SHOP}/blogs/news") == "listing"
    assert role_of(f"{SHOP}/blogs/news/tagged/sleep") == "listing"

    candidates = [Candidate(f"{SHOP}/blogs/list-{n}", FROM_SITEMAP) for n in range(6)]
    candidates.append(Candidate(f"{SHOP}/blogs/news/why-bamboo", FROM_SITEMAP))

    assert [target.url for target in plan(candidates)] == [f"{SHOP}/blogs/news/why-bamboo"]


def test_terms_of_sale_are_legal_in_norwegian_too() -> None:
    assert role_of(f"{SHOP}/pages/kjopsvilkar", "Kjøpsvilkår") == "legal"


def test_a_sections_own_css_is_not_an_announcement() -> None:
    """Shopify puts each section's `<style>` inside the section's element."""
    html = """<body><div id="shopify-section-announcement-bar">
      <style>.announcement{--announcement-height-desktop: max(calc(1px * 2), 36px);}</style>
      <p>Gratis sovemaske ved kjøp over 2000 kr</p></div></body>"""

    assert site_regions.read_home(html, SHOP).promotions == [
        "Gratis sovemaske ved kjøp over 2000 kr"
    ]


def test_a_menu_label_is_a_name_not_a_card() -> None:
    """A mega-menu repeats each category with its product count."""
    html = """<body><header><nav>
      <a href="/collections/sengesett">Sengesett</a>
      <a href="/collections/sengesett">Sengesett 25 produkter</a>
      <a href="/collections/all">Se alt sengetøy →</a>
      <a href="/collections/laken">Laken</a>
      <a href="/pages/om-oss">Om oss</a></nav></header></body>"""

    assert site_regions.read_home(html, SHOP).navigation == ["Sengesett", "Laken", "Om oss"]


def test_the_headline_is_not_the_logo() -> None:
    """Three of the shops tested wrap their logo in an h1, in the header."""
    html = """<body><header><h1 class="header__logo"><a href="/">Louvera AS</a></h1></header>
      <main><h1>Towels that dry you in one pass</h1></main></body>"""

    assert site_regions.read_home(html, SHOP).headline == "Towels that dry you in one pass"


def test_a_section_title_is_not_a_headline() -> None:
    """ "Our selection" is a label on a shelf."""
    html = "<body><main><h2>New arrivals</h2><h2>Bestsellers</h2></main></body>"

    assert site_regions.read_home(html, SHOP).headline == ""


def test_a_hero_set_in_an_h2_is_still_the_headline() -> None:
    html = '<body><main><div class="hero__content"><h2>Sleep in real linen</h2></div></main></body>'

    assert site_regions.read_home(html, SHOP).headline == "Sleep in real linen"


def test_a_heading_that_only_repeats_the_brand_is_not_a_headline() -> None:
    html = """<head><meta property="og:site_name" content="Northwind Supply"></head>
      <body><main><h1>Northwind Supply</h1></main></body>"""

    assert site_regions.read_home(html, SHOP).headline == ""


def test_a_hero_that_is_this_weeks_offer_is_filed_as_a_promotion() -> None:
    """And a marquee that prints its line twice is one line."""
    html = """<body><main><h1 class="hero__headline">25% Off Sitewide *br* Holiday Rush Sale
      25% Off Sitewide *br* Holiday Rush Sale</h1></main></body>"""
    facts = site_regions.read_home(html, SHOP)

    assert facts.headline == ""
    assert facts.promotions == ["25% Off Sitewide Holiday Rush Sale"]


def test_a_bar_of_controls_is_not_an_announcement() -> None:
    """A sportswear shop's "top bar" holds its search box and section switch."""
    html = """<body><div class="announcement-tier">
      <input placeholder="What are you looking for?"><a href="/w">Women</a></div>
      <div class="announcement-bar"><p>Free returns within 60 days</p></div></body>"""

    assert site_regions.read_home(html, SHOP).announcements == ["Free returns within 60 days"]


def test_the_menu_is_not_the_products_it_advertises_or_the_searches_it_suggests() -> None:
    """ColourPop's "menu" came back as "Disney Princess Gloss"."""
    html = """<body><header>
      <div id="predictive-search-popular"><a href="/search?q=glitter">glitter</a></div>
      <div class="product-card"><a href="/products/gloss">Disney Princess Gloss</a></div>
      <div class="header__account-dropdown"><a href="/pages/rewards">My Rewards</a></div>
      <ul class="menu"><li><a href="/collections/lips">Lips</a></li>
        <li><a href="/collections/eyes">Eyes</a></li><li><a href="/collections/face">Face</a></li>
        <li><a href="/account/login">Log in</a></li></ul>
    </header></body>"""

    assert site_regions.read_home(html, SHOP).navigation == ["Lips", "Eyes", "Face"]


def test_a_header_with_two_links_has_no_readable_menu() -> None:
    """Its menu is drawn by a script; two leftovers are not a vocabulary."""
    html = """<body><header><a href="/pages/rewards">Rewards</a>
      <a href="/pages/our-stores">Our Stores</a></header></body>"""

    assert site_regions.read_home(html, SHOP).navigation == []


# -------------------------------------------- pages not worth a request


def test_a_page_for_doing_something_is_not_read() -> None:
    """Every shop has them and none says how the brand writes."""
    for path, label in (
        ("/pages/store-locator", "Store Locator"),
        ("/pages/accessibility-statement", "Accessibility Statement"),
        ("/pages/jobs", "Jobs"),
        ("/pages/order-tracking", "Track Orders"),
        ("/pages/press", "Press"),
        ("/pages/creator", "Bli Bosant ambassadør"),
        ("/wishlist", "Wishlist"),
        ("/apps/rewards", ""),
    ):
        assert role_of(f"{SHOP}{path}", label) == "utility", path
    candidates = [Candidate(f"{SHOP}/pages/store-locator", FROM_HOME, "Store Locator")]
    assert plan(candidates) == []


def test_a_seasonal_page_is_not_read() -> None:
    """What it says stops being true when the season does."""
    assert role_of(f"{SHOP}/pages/holiday-gift-guide-2026", "Holiday Shop") == "campaign"
    assert role_of(f"{SHOP}/pages/black-friday") == "campaign"
    # A page about the brand is still a page about the brand.
    assert role_of(f"{SHOP}/pages/care-guide", "Care Guide") == "page"


# ----------------------------------------- what a page states as data


def test_a_products_rating_is_read_from_what_the_shop_publishes() -> None:
    from sendox_api.clients import storefront

    html = """<script type="application/ld+json">{"@type": "Product", "name": "Hears Sleep",
      "aggregateRating": {"@type": "AggregateRating", "ratingValue": "4.9", "reviewCount": "1250"}}
      </script>"""

    assert storefront.structured_lines(html) == [
        "Customer rating for Hears Sleep: 4.9 out of 5, from 1250 reviews."
    ]


def test_an_faq_drawn_by_a_script_is_still_read() -> None:
    from sendox_api.clients import storefront

    html = """<script type="application/ld+json">{"@type": "FAQPage", "mainEntity": [
      {"@type": "Question", "name": "Can I wash them?",
       "acceptedAnswer": {"@type": "Answer", "text": "<p>Yes, with warm water and soap.</p>"}}]}
      </script>"""

    assert storefront.structured_lines(html) == [
        "Q: Can I wash them? A: Yes, with warm water and soap."
    ]


def test_broken_or_irrelevant_structured_data_yields_nothing() -> None:
    from sendox_api.clients import storefront

    html = """<script type="application/ld+json">{ not json }</script>
      <script type="application/ld+json">{"@type": "BreadcrumbList"}</script>
      <script type="application/ld+json">{"@type": "Product", "name": "X",
        "aggregateRating": {"ratingValue": "eleven"}}</script>"""

    assert storefront.structured_lines(html) == []


# ------------------------------------------------ promotions are not facts


def test_a_standing_offer_and_a_promotion_are_told_apart() -> None:
    """Both sit in the same bar. Only one of them is true next month."""
    standing = [
        "Free shipping on orders over 150 USD",
        "Free U.S. shipping $35+",
        "Gratis frakt over 1 200 kr",
        "60 dagers åpent kjøp",
        "Free returns within 60 days",
    ]
    promotions = [
        "NOW LIVE: CYBER WEEK SALE - SAVE UP TO 35%",
        "Julesalg opptil 50%",
        "-30% PÅ GAVESETT",
        "Gratis sovemaske ved kjøp over 2000 kr",
        "Buy one advent calendar, get one free!",
        "25% Off Sitewide",
        "Black Friday starts now",
        "Ends Sunday",
    ]
    for line in standing:
        assert not site_regions.is_promotion(line), line
    for line in promotions:
        assert site_regions.is_promotion(line), line


def test_a_promotion_is_kept_but_not_as_an_announcement() -> None:
    html = """<body><div class="announcement-bar">
      <p>Free shipping on orders over 150 USD</p><p>Cyber week: up to 35% off</p></div></body>"""
    facts = site_regions.read_home(html, SHOP)

    assert facts.announcements == ["Free shipping on orders over 150 USD"]
    assert facts.promotions == ["Cyber week: up to 35% off"]


def test_a_promotion_backs_a_claim_only_for_a_few_days() -> None:
    """After that the site has to be read again before an email may repeat it."""
    from datetime import UTC, datetime, timedelta

    from sendox_api.services import claim_check

    now = datetime.now(UTC)
    assert claim_check._recently(now.isoformat()) is True
    assert claim_check._recently((now - timedelta(days=30)).isoformat()) is False
    assert claim_check._recently(None) is False
    assert claim_check._recently("not a date") is False


def test_an_answer_printed_as_escaped_html_is_read_as_text() -> None:
    """Found on a live FAQ: every answer arrived as `&lt;p&gt;…`."""
    from sendox_api.clients import storefront

    html = """<script type="application/ld+json">{"@type": "FAQPage", "mainEntity": [
      {"@type": "Question", "name": "What are net carbs?",
       "acceptedAnswer": {"@type": "Answer",
        "text": "&lt;p&gt;Not all carbs are equal. We&#39;ve done the maths.&lt;/p&gt;"}}]}
      </script>"""

    assert storefront.structured_lines(html) == [
        "Q: What are net carbs? A: Not all carbs are equal. We've done the maths."
    ]


def test_collections_are_chosen_the_same_way_whatever_their_dates() -> None:
    """A collection's date moves when stock does; the choice must not."""

    def chosen(dates: list[str]) -> list[str]:
        candidates = [
            Candidate(f"{SHOP}/collections/c-{n}", FROM_SITEMAP, lastmod=dates[n])
            for n in range(12)
        ]
        return [t.url for t in plan(candidates) if t.role == "collection"]

    monday = [f"2026-11-{n + 10}" for n in range(12)]
    tuesday = list(reversed(monday))
    assert chosen(monday) == chosen(tuesday)
