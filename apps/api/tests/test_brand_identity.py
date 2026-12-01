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


def test_the_share_card_is_the_last_resort() -> None:
    """`og:image` is a lifestyle shot more often than it is a logo."""
    html = """
      <meta property="og:image" content="https://shop.test/lifestyle.jpg" />
      <img class="logo" src="/mark.png" />
    """
    found = brand_identity.logo_candidates(html, "https://shop.test")
    assert found.index("https://shop.test/mark.png") < found.index(
        "https://shop.test/lifestyle.jpg"
    )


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
