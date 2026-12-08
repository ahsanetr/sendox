"""Reading a brand's palette and mark off its own storefront.

The thing this has to get right is not finding *an* image. It is refusing
the wrong one: the first two answers for a real Norwegian storefront were a
product photograph and a lifestyle shot, either of which would have been
stamped on every email the brand ever sent.
"""

from __future__ import annotations

import io

import pytest

from sendox_api.services import brand_identity


def png(colour: tuple[int, int, int, int], size: tuple[int, int] = (64, 24)) -> bytes:
    from PIL import Image

    image = Image.new("RGBA", size, colour)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def mark_on_transparent(ink: tuple[int, int, int]) -> bytes:
    """A wordmark shape: mostly nothing, with some ink in the middle."""
    from PIL import Image

    image = Image.new("RGBA", (200, 60), (0, 0, 0, 0))
    for x in range(40, 160):
        for y in range(20, 40):
            image.putpixel((x, y), (*ink, 255))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def photograph() -> bytes:
    """Noise, which is what separates a photograph from a wordmark."""
    import random

    from PIL import Image

    random.seed(7)
    image = Image.new("RGB", (80, 80))
    for x in range(80):
        for y in range(80):
            image.putpixel(
                (x, y), (random.randrange(256), random.randrange(256), random.randrange(256))
            )
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


# ------------------------------------------------------------- colours


@pytest.mark.parametrize(
    ("declaration", "expected"),
    [
        ("--color-brand: #1a1a1a;", "#1a1a1a"),
        ("--color-brand: #abc;", "#aabbcc"),
        ("--color-accent: rgb(124, 132, 86);", "#7c8456"),
        # Shopify writes bare triplets, read back through rgb(var(--x)).
        ("--color-foreground: 124, 132, 86;", "#7c8456"),
    ],
)
def test_every_shape_a_theme_writes_a_colour_in(declaration: str, expected: str) -> None:
    assert brand_identity.colours_from_css(f":root{{{declaration}}}") == [expected]


def test_colours_are_ordered_by_how_often_the_theme_uses_them() -> None:
    """A scheme's real accent is referenced from many rules; a one-off once."""
    css = """
      :root { --color-accent: #7c8456; }
      .a { --color-button: #7c8456; }
      .b { --color-link: #7c8456; }
      .c { --color-promo: #c5b48b; }
    """
    assert brand_identity.colours_from_css(css)[0] == "#7c8456"


def test_black_and_white_are_not_brand_colours() -> None:
    """Every site has them and no site chose them."""
    css = ":root { --color-background: #ffffff; --color-text: #000000; --color-brand: #7c8456; }"
    assert brand_identity.colours_from_css(css) == ["#7c8456"]


def test_a_non_colour_property_is_not_mistaken_for_one() -> None:
    assert brand_identity.colours_from_css(":root { --color-scheme-name: dark; }") == []


def test_settings_data_is_walked_rather_than_reached_into() -> None:
    """The shape differs per theme, so known keys are not a reliable route."""
    payload = {"current": {"sections": {"header": {"color_scheme": "#7c8456"}}, "n": 3}}
    assert brand_identity.colours_from_settings(payload) == ["#7c8456"]


# ---------------------------------------------------------------- logo


def test_the_mark_is_found_when_only_its_filename_says_so() -> None:
    """Bosant's real logo. Its class is `is-loading` and its alt is the brand
    name — the only signal is the word in the path."""
    html = """
      <header><a class="header__logo__link" href="/" data-logo-link>
        <img class="is-loading" alt="Bosant"
             src="//shop.test/cdn/shop/files/logo_uten_bakgrunn_8.png?v=1" />
      </a></header>
    """
    found = brand_identity.logo_candidates(html, "https://shop.test")
    assert found[0] == "https://shop.test/cdn/shop/files/logo_uten_bakgrunn_8.png?v=1"


def test_a_header_full_of_products_does_not_outrank_the_logo() -> None:
    html = """
      <header>
        <a href="/"><img src="/promo-banner.jpg" /></a>
        <a class="site-logo" href="/"><img src="/mark.png" /></a>
      </header>
    """
    assert brand_identity.logo_candidates(html, "https://shop.test")[0].endswith("/mark.png")


def test_a_share_card_is_never_the_logo() -> None:
    """`og:image` is a lifestyle shot far more often than it is a mark."""
    html = """
      <meta property="og:image" content="https://shop.test/lifestyle.jpg" />
      <img class="logo" src="/mark.png" />
    """
    found = brand_identity.logo_candidates(html, "https://shop.test")
    assert found == ["https://shop.test/mark.png"]


HEARS_LIKE = """
  <script type="application/ld+json">
    {"@type": "Organization", "name": "Hears", "logo": "https://hears.test/cdn/Hears_logo.png"}
  </script>
  <div class="shopify-section-group-header-group"><header>
    <a href="/"><img class="header__logo-image" src="/cdn/Hears_Earplugs.png" alt=""></a>
    <a href="/"><img class="header__logo-image" src="/cdn/Logo_Full_white.png" alt=""></a>
  </header></div>
  <main><section class="logo-list">
    <img class="logo-list__image" src="/cdn/designboom-vector-logo.png" alt="">
    <img class="logo-list__image" src="/cdn/Vogue_2.png" alt="">
    <img class="logo-list__image" src="/cdn/YSL_2.png" alt="">
  </section></main>
"""


def test_a_press_strip_is_not_the_brands_logo() -> None:
    """The bug: Hears came back as `designboom-vector-logo.png`.

    An "as seen in" strip is a row of other companies' logos, each one
    classed and named `logo` by the theme. Only the header's are the brand's.
    """
    found = brand_identity.logo_candidates(HEARS_LIKE, "https://hears.test", brand="Hears")

    assert found == [
        "https://hears.test/cdn/Hears_Earplugs.png",
        "https://hears.test/cdn/Logo_Full_white.png",
    ]


def test_the_logo_a_shop_declares_comes_first() -> None:
    """Structured data is the merchant's own setting, not an inference."""
    found = brand_identity.logo_candidates(
        HEARS_LIKE,
        "https://hears.test",
        declared="https://hears.test/cdn/Hears_logo.png",
        brand="Hears",
    )

    assert found[0] == "https://hears.test/cdn/Hears_logo.png"
    assert not any("designboom" in url or "Vogue" in url for url in found)


def test_a_logo_outside_the_header_must_carry_the_brands_name() -> None:
    html = """
      <main>
        <img src="/cdn/partner-logo.png" alt="">
        <img src="/cdn/acme-logo-dark.png" alt="">
      </main>
    """
    found = brand_identity.logo_candidates(html, "https://acme.test", brand="Acme")

    assert found == ["https://acme.test/cdn/acme-logo-dark.png"]


def test_the_shops_own_domain_in_an_address_is_not_the_brands_name() -> None:
    """Every image on a shop is served from the shop's domain."""
    html = '<main><img src="//hears.test/cdn/shop/files/designboom-vector-logo.png" alt=""></main>'

    assert brand_identity.logo_candidates(html, "https://hears.test", brand="Hears") == []


def test_a_photograph_is_not_a_mark() -> None:
    assert brand_identity.looks_like_a_mark(photograph()) is False


def test_flat_artwork_is_a_mark() -> None:
    assert brand_identity.looks_like_a_mark(mark_on_transparent((20, 20, 20))) is True


# ---------------------------------------------------- which surface it suits


def test_dark_ink_on_transparent_belongs_on_a_light_surface() -> None:
    assert brand_identity.classify_image(mark_on_transparent((20, 20, 20))) == "light"


def test_white_on_transparent_belongs_on_a_dark_surface() -> None:
    """The case that rendered an invisible header: a mark drawn for a dark
    band, dropped onto white."""
    assert brand_identity.classify_image(mark_on_transparent((255, 255, 255))) == "dark"


def test_a_mid_grey_mark_is_not_guessed_at() -> None:
    """It reads acceptably on both, so the merchant's choice should win over
    a coin flip."""
    assert brand_identity.classify_image(mark_on_transparent((128, 128, 128))) is None


def test_an_opaque_logo_is_judged_by_the_background_it_carries() -> None:
    assert brand_identity.classify_image(png((245, 243, 238, 255))) == "light"
    assert brand_identity.classify_image(png((26, 26, 26, 255))) == "dark"


def test_an_svg_painted_white_belongs_on_a_dark_surface() -> None:
    svg = '<svg><path fill="#ffffff" d="M0 0" /></svg>'
    assert brand_identity.classify_svg(svg) == "dark"


def test_an_svg_painted_dark_belongs_on_a_light_surface() -> None:
    svg = '<svg><path fill="#1a1a1a" d="M0 0" /></svg>'
    assert brand_identity.classify_svg(svg) == "light"


def test_something_that_is_not_an_image_is_refused_rather_than_raising() -> None:
    assert brand_identity.classify_image(b"not an image at all") is None
    assert brand_identity.looks_like_a_mark(b"not an image at all") is False


# ------------------------------------------------------------------- fonts


def test_a_themes_font_variables_are_read() -> None:
    """Shopify themes state their fonts in custom properties."""
    from sendox_api.services import site_fonts

    css = """:root {
      --font-heading-family: "Playfair Display", serif;
      --font-body-family: Assistant, sans-serif;
      --font-body-weight: 400;
      --button-font-family: "Some Button Face", sans-serif;
    }"""
    fonts = site_fonts.read(css)

    assert fonts["heading"].family == "Playfair Display"
    assert fonts["heading"].google_href and "Playfair+Display" in fonts["heading"].google_href
    assert fonts["body"].family == "Assistant"


def test_a_custom_typeface_falls_to_what_its_own_stack_names_next() -> None:
    """Hears ships a face called HearsBody, which no inbox can load.

    What an email shows instead is the brand's own next choice, not ours.
    """
    from sendox_api.services import site_fonts

    font = site_fonts.usable('HearsBody, "Helvetica Neue", Helvetica, Arial, sans-serif !important')

    assert font is not None
    assert (font.family, font.google_href) == ("Helvetica Neue", None)
    assert font.wanted == "HearsBody"


def test_a_stack_of_only_unknown_faces_keeps_its_kind() -> None:
    from sendox_api.services import site_fonts

    serif = site_fonts.usable("'Brand Serif', serif")
    sans = site_fonts.usable("'Brand Grotesk', sans-serif")

    assert serif is not None and serif.family == "Georgia"
    assert sans is not None and sans.family == "Helvetica"


def test_a_site_that_states_no_font_yields_none() -> None:
    """Nothing read means the kit keeps its default and says nothing was found."""
    from sendox_api.services import site_fonts

    assert site_fonts.read("body { color: #111; } .x { font-family: var(--f); }") == {}


def test_fonts_are_read_from_element_rules_when_there_are_no_variables() -> None:
    from sendox_api.services import site_fonts

    fonts = site_fonts.read(
        "body { margin: 0; font-family: Lora, serif } h1, h2 { font-family: Jost }"
    )

    assert fonts["body"].family == "Lora"
    assert fonts["heading"].family == "Jost"


def test_the_kit_takes_the_sites_fonts_and_drops_the_borrowed_italics() -> None:
    """Italic headings are a reference design's signature, not every brand's."""
    from types import SimpleNamespace

    from sendox_api.design import derive
    from sendox_api.services import site_fonts

    helvetica = site_fonts.usable("Helvetica, Arial, sans-serif")
    assert helvetica is not None
    profile = SimpleNamespace(
        site_facts={"fonts": {"heading": helvetica.as_dict(), "body": helvetica.as_dict()}}
    )
    type_ = derive._typography(profile)  # type: ignore[arg-type]

    assert (type_.family, type_.google_href) == ("Helvetica", None)
    assert type_.heading_italic is False
    assert type_.heading_stack is None

    # A brand we read nothing from keeps the default, unchanged.
    assert derive._typography(None).family == "Inter"


# ---------------------------------------------- found on a third real shop


def test_a_logo_written_into_the_page_is_recognised_as_one() -> None:
    """Magic Spoon's header: no image file at all, only vector code."""
    html = """<header><a href="https://shop.test" aria-label="Shop logo that links to homepage">
      <svg viewBox="0 0 10 5"><path class="logo-fill" d="M0 0h10v5H0z"/></svg></a></header>"""

    assert brand_identity.has_inline_svg_logo(html, "https://shop.test") is True
    assert brand_identity.logo_candidates(html, "https://shop.test") == []


def test_an_icon_that_links_home_is_not_a_logo() -> None:
    html = '<nav><a href="/" class="breadcrumb"><svg viewBox="0 0 1 1"></svg></a></nav>'

    assert brand_identity.has_inline_svg_logo(html, "https://shop.test") is False


def test_a_web_font_the_page_loads_is_the_fallback_answer() -> None:
    from sendox_api.services import site_fonts

    html = """<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Made+Up+Face:wght@400&amp;family=Poppins:ital,wght@0,400;1,400&amp;family=Saira+Condensed:wght@400&amp;display=swap">"""
    fonts = site_fonts.from_font_links(html)

    assert fonts["body"].family == "Poppins"
    assert fonts["heading"].family == "Poppins"
    assert site_fonts.from_font_links("<link href='/theme.css'>") == {}


def test_a_themes_own_variable_names_are_understood() -> None:
    """Magic Spoon calls them `--rc-title-font` and `--rc-body-font`."""
    from sendox_api.services import site_fonts

    fonts = site_fonts.read(
        ":root{--rc-body-font: 'Poppins', 'Helvetica', sans-serif;"
        "--rc-title-font: 'Poppins', 'Helvetica', sans-serif;--rc-font-color: #3f0791}"
    )

    assert fonts["body"].family == "Poppins"
    assert fonts["heading"].family == "Poppins"


# --------------------------------------------- found on a fourth real shop


def test_a_product_photograph_in_the_menu_is_not_the_logo() -> None:
    """ColourPop: a brush in the mega-menu, described as having the logo on it."""
    html = """<div class="shopify-section-group-header-group"><header>
      <a href="/"><img src="/cdn/shop/files/colourpop-logo.svg?v=1&width=600" alt=""></a>
      <div id="MegaMenu-Content-11"><div class="product-card"><a href="/products/brush">
        <img src="/cdn/shop/products/Small-Shader-Brush.jpg"
             alt="Brush resting on a white surface, white handle with ColourPop logo">
      </a></div></div>
    </header></div>"""
    found = brand_identity.logo_candidates(html, "https://colourpop.test", brand="ColourPop")

    assert found == ["https://colourpop.test/cdn/shop/files/colourpop-logo.svg?v=1&width=600"]


def test_a_vector_logo_on_shopify_is_asked_for_as_a_png() -> None:
    """Gmail and Outlook will not show an SVG; Shopify will convert one."""
    url = "https://shop.test/cdn/shop/files/logo.svg?v=1728523904&width=150"

    assert brand_identity.as_raster(url) == (
        "https://shop.test/cdn/shop/files/logo.svg?v=1728523904&width=600&format=png"
    )


def test_a_vector_logo_anywhere_else_cannot_be_used() -> None:
    assert brand_identity.as_raster("https://other.test/assets/logo.svg") is None


def test_an_ordinary_image_is_left_as_it_is() -> None:
    url = "https://shop.test/cdn/shop/files/logo.png?v=1&width=500"

    assert brand_identity.as_raster(url) == url


# ------------------------------------------------- found by auditing the crawl


def test_the_home_page_is_not_read_through_the_stylesheet_limit() -> None:
    """Half the shops tested have a home page over 900 KB."""
    assert brand_identity.MAX_HTML_BYTES >= 4 * brand_identity.MAX_CSS_BYTES


def test_a_logo_that_could_not_be_downloaded_is_not_a_logo_that_does_not_exist() -> None:
    """A throttled image request used to wipe the logo an earlier crawl found."""
    from types import SimpleNamespace

    from sendox_api.services import brand_profile
    from sendox_api.services.brand_identity import Identity

    def profile() -> SimpleNamespace:
        return SimpleNamespace(
            brand_colors=[],
            logo_url="https://shop.test/logo.png",
            logo_on_dark_url=None,
            identity_sources={"logo_on_light": "storefront header"},
            site_facts={},
        )

    class _Session:
        def flush(self) -> None: ...

    def record(identity: Identity) -> SimpleNamespace:
        row = profile()
        original = brand_profile.ensure_profile
        brand_profile.ensure_profile = lambda *_: row  # type: ignore[assignment]
        try:
            brand_profile.record_identity(_Session(), None, identity)  # type: ignore[arg-type]
        finally:
            brand_profile.ensure_profile = original
        return row

    # Read the page, but the image request failed: keep what we had.
    assert record(Identity(read=True, logo_checked=False)).logo_url == "https://shop.test/logo.png"
    # Read the page and looked at every candidate: there is no such logo now.
    assert record(Identity(read=True, logo_checked=True)).logo_url is None


# --------------------------------------------------- a favicon is not a logo


def a_png(width: int, height: int = 40) -> bytes:
    import io

    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", (width, height), (10, 10, 10)).save(out, format="PNG")
    return out.getvalue()


@pytest.mark.parametrize("width", [16, 32, 64, 119])
def test_an_image_too_small_for_the_slot_is_not_a_logo(width: int) -> None:
    """Brooklinen's footer carried `favicon.png?width=16&height=16` as its
    mark, drawn at 120px. The critic found it in both reviews: "a 16px image
    shown at 120px, so it renders as a blurred smudge"."""
    assert brand_identity.big_enough(a_png(width)) is False


@pytest.mark.parametrize("width", [120, 240, 600])
def test_an_image_that_can_fill_the_slot_is_kept(width: int) -> None:
    assert brand_identity.big_enough(a_png(width)) is True


def test_the_measurement_is_the_pixels_not_the_url() -> None:
    """That favicon's own query string said `width=600`. A request to a CDN is
    not a measurement."""
    assert brand_identity.big_enough(a_png(16)) is False


def test_something_that_is_not_an_image_is_not_a_logo() -> None:
    assert brand_identity.big_enough(b"certainly not a png") is False
