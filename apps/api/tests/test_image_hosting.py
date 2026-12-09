"""A sent email carries our copy of every picture, and only a sent one does."""

from __future__ import annotations

import io
import uuid
from typing import Any

import pytest
from PIL import Image

from sendox_api.config import Settings
from sendox_api.models import EmailRender
from sendox_api.services import asset_store, image_hosting

TENANT = uuid.UUID("11111111-2222-3333-4444-555555555555")
BASE = "https://assets.test"

HTML = """<html><head><style>
@import url(https://fonts.googleapis.com/css2?family=Inter);
.x { background: url(https://cdn.shop.test/hero.jpg?v=1&amp;width=2835) }
</style></head><body>
<v:image src="https://cdn.shop.test/hero.jpg?v=1&amp;width=2835" />
<td background="https://cdn.shop.test/hero.jpg?v=1&amp;width=2835">
<img src="https://cdn.shop.test/card.png" alt="Card">
<img src="https://assets.test/assets/t/dark.jpg" alt="Already ours">
<img src="data:image/svg+xml,%3Csvg%3E" alt="Inline">
<a href="https://shop.test/products/card.png">Shop</a>
</body></html>"""


def picture(width: int = 800, kind: str = "JPEG") -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (width, 40), (120, 90, 60)).save(out, format=kind)
    return out.getvalue()


@pytest.fixture
def stored(monkeypatch: pytest.MonkeyPatch) -> dict[str, bytes]:
    """A bucket that is a dictionary, and a storage that says it is set up."""
    kept: dict[str, bytes] = {}

    def put(settings: Settings, key: str, data: bytes, **_: Any) -> str:
        kept[key] = data
        return f"{BASE}/{key}"

    monkeypatch.setattr(asset_store, "configured", lambda settings: True)
    monkeypatch.setattr(asset_store, "put", put)
    monkeypatch.setattr(asset_store, "public_url", lambda settings, key: f"{BASE}/{key}")
    return kept


def a_render() -> EmailRender:
    return EmailRender(id=uuid.uuid4(), html=HTML, html_bytes=len(HTML))


def test_only_pictures_are_found_not_fonts_links_or_inline_data() -> None:
    assert image_hosting.pictures_in(HTML) == [
        "https://cdn.shop.test/hero.jpg?v=1&amp;width=2835",
        "https://cdn.shop.test/card.png",
        "https://assets.test/assets/t/dark.jpg",
    ]


def test_every_remote_picture_is_copied_under_the_workspace_and_the_email_rewritten(
    stored: dict[str, bytes],
) -> None:
    asked: list[str] = []

    def fetcher(url: str) -> tuple[bytes, str]:
        asked.append(url)
        return (picture(), "image/jpeg") if "hero" in url else (picture(kind="PNG"), "image/png")

    render = a_render()
    done = image_hosting.host(Settings(env="test"), TENANT, render, fetcher=fetcher)

    # Fetched by its real address, not the escaped one in the markup.
    assert asked == [
        "https://cdn.shop.test/hero.jpg?v=1&width=2835",
        "https://cdn.shop.test/card.png",
    ]
    assert done.copied == 2 and done.already_ours == 1
    assert all(key.startswith(f"assets/{TENANT}/used/") for key in stored)
    assert "cdn.shop.test" not in render.html.replace("shop.test/products", "")
    assert render.html.count(f"{BASE}/assets/{TENANT}/used/") == 4  # hero x3, card x1
    # The link to the shop is a link, and is left alone.
    assert 'href="https://shop.test/products/card.png"' in render.html
    assert "fonts.googleapis.com" in render.html

    # And asking again copies nothing: every address is already ours.
    again = image_hosting.host(Settings(env="test"), TENANT, render, fetcher=fetcher)
    assert again.copied == 0 and len(asked) == 2


def test_a_picture_that_cannot_be_copied_stops_it_and_says_which(stored: dict[str, bytes]) -> None:
    render = a_render()
    with pytest.raises(image_hosting.CannotHost, match=r"cdn\.shop\.test/hero\.jpg"):
        image_hosting.host(Settings(env="test"), TENANT, render, fetcher=lambda url: None)
    assert render.html == HTML, "a failed copy must leave the email as it was"


def test_an_oversized_photograph_is_brought_down_to_what_an_email_can_show() -> None:
    data, kind = image_hosting.fit(picture(width=2800), "image/jpeg")
    assert Image.open(io.BytesIO(data)).width == image_hosting.MAX_WIDTH
    assert kind == "image/jpeg"
    small = picture(width=600)
    assert image_hosting.fit(small, "image/jpeg") == (small, "image/jpeg")


def test_a_laptop_with_no_bucket_copies_nothing_and_says_so(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(asset_store, "configured", lambda settings: False)
    render = a_render()
    done = image_hosting.host(Settings(env="development"), TENANT, render, fetcher=lambda u: None)
    assert done.copied == 0 and "nothing was copied" in done.skipped
    assert render.html == HTML
