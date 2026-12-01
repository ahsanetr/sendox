"""Square thumbnails, so a grid of mixed-shape photography still lines up."""

from __future__ import annotations

from urllib.parse import parse_qs, urlparse

import pytest

from sendox_api.services import product_images

SHOPIFY = "https://cdn.shopify.com/s/files/1/0123/4567/files/mat.png?v=1785429618"
OWN_DOMAIN = "https://louvera.no/cdn/shop/files/15.png?v=1785429618&width=600"


def params(url: str) -> dict[str, list[str]]:
    return parse_qs(urlparse(url).query)


def test_a_shopify_url_is_asked_for_a_centre_cropped_square() -> None:
    out = product_images.square(SHOPIFY)
    assert out is not None
    assert params(out)["width"] == ["600"]
    assert params(out)["height"] == ["600"]
    assert params(out)["crop"] == ["center"]


def test_the_cache_buster_survives() -> None:
    """`v=` is what makes a replaced photograph actually appear.

    Rebuilding the query from scratch would drop it and serve the old image
    until the CDN happened to expire it.
    """
    out = product_images.square(SHOPIFY)
    assert out is not None
    assert params(out)["v"] == ["1785429618"]


def test_a_store_on_its_own_domain_is_still_the_shopify_cdn() -> None:
    """Shopify proxies the CDN under /cdn/shop/ on the merchant's domain, so
    matching on hostname alone would miss most real catalogues."""
    out = product_images.square(OWN_DOMAIN)
    assert out is not None
    assert params(out)["crop"] == ["center"]
    assert params(out)["height"] == ["600"]


def test_an_existing_width_is_replaced_not_duplicated() -> None:
    out = product_images.square(OWN_DOMAIN)
    assert out is not None
    assert params(out)["width"] == ["600"]
    assert out.count("width=") == 1


@pytest.mark.parametrize(
    "url",
    [
        "https://images.unsplash.com/photo-123.jpg",
        "https://example.test/media/product.png?token=abc",
    ],
)
def test_an_image_from_anywhere_else_is_left_alone(url: str) -> None:
    """Another CDN would ignore the parameters at best, and a signed URL
    breaks when its query string is rewritten."""
    assert product_images.square(url) == url


@pytest.mark.parametrize("url", [None, "", "   "])
def test_a_missing_image_stays_missing(url: str | None) -> None:
    assert product_images.square(url) == url
