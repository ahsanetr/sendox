"""Fetching rules, and the first frame of an animation.

No network in here: the fetch rules are tested against a transport that
answers in the shapes that matter — a redirect, an HTML page served where an
image was promised, something too large — because what is being asserted is
what we *refuse*, and a refusal is not visible in a successful download.
"""

from __future__ import annotations

import io
from pathlib import Path

import httpx
import pytest

from sendox_api.config import Settings
from sendox_api.services import library_media


def a_gif(frames: int, size: tuple[int, int] = (40, 30)) -> bytes:
    from PIL import Image as Pillow

    # Distinct colours, and RGB rather than palette mode: four identical
    # palette frames are collapsed into one by the encoder, which made this
    # helper build a still image and the test assert against its own fixture.
    images = [
        Pillow.new("RGB", size, (40 + index * 50, 30, 20)) for index in range(frames)
    ]
    out = io.BytesIO()
    images[0].save(
        out, format="GIF", save_all=frames > 1, append_images=images[1:], duration=100, loop=0
    )
    return out.getvalue()


def a_png(size: tuple[int, int] = (600, 400)) -> bytes:
    from PIL import Image as Pillow

    out = io.BytesIO()
    Pillow.new("RGB", size, (200, 180, 160)).save(out, format="PNG")
    return out.getvalue()


def transport(**routes: httpx.Response) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        for name, response in routes.items():
            if name in str(request.url):
                return response
        return httpx.Response(404)

    return httpx.MockTransport(handler)


def test_an_animated_gif_is_stored_as_its_first_frame() -> None:
    """What Outlook shows, and what a still screenshot can represent."""
    from PIL import Image as Pillow

    data, media_type, animated = library_media.first_frame(a_gif(frames=4))

    assert animated is True
    assert media_type == "image/png"
    kept = Pillow.open(io.BytesIO(data))
    assert kept.format == "PNG"
    assert getattr(kept, "is_animated", False) is False
    assert kept.size == (40, 30)


def test_a_still_image_is_left_exactly_as_it_was() -> None:
    """Recoding a photograph to prove it is not a GIF only loses quality."""
    original = a_png()

    data, media_type, animated = library_media.first_frame(original)

    assert animated is False
    assert data == original
    assert media_type == "image/png"


def test_a_single_frame_gif_is_not_called_animated() -> None:
    _, _, animated = library_media.first_frame(a_gif(frames=1))

    assert animated is False


def test_something_that_is_not_an_image_does_not_raise() -> None:
    data, media_type, animated = library_media.first_frame(b"certainly not an image")

    assert data == b"certainly not an image"
    assert animated is False
    assert media_type == "application/octet-stream"


@pytest.mark.asyncio
async def test_a_redirect_is_not_followed() -> None:
    """A redirect is how a CDN URL becomes a tracking endpoint."""
    moved = httpx.Response(302, headers={"location": "https://t.example/op/abc"})
    async with httpx.AsyncClient(transport=transport(hero=moved), follow_redirects=False) as client:
        got = await library_media.fetch(client, "https://cdn.example/hero.jpg")

    assert got is None


@pytest.mark.asyncio
async def test_a_page_served_where_an_image_was_promised_is_discarded() -> None:
    page = httpx.Response(200, headers={"content-type": "text/html"}, content=b"<html>hi</html>")
    async with httpx.AsyncClient(transport=transport(hero=page)) as client:
        got = await library_media.fetch(client, "https://cdn.example/hero.jpg")

    assert got is None


@pytest.mark.asyncio
async def test_an_image_over_the_ceiling_is_discarded() -> None:
    huge = httpx.Response(
        200,
        headers={"content-type": "image/png"},
        content=b"\x89PNG" + b"0" * (library_media.MAX_BYTES + 1),
    )
    async with httpx.AsyncClient(transport=transport(hero=huge)) as client:
        got = await library_media.fetch(client, "https://cdn.example/hero.jpg")

    assert got is None


@pytest.mark.asyncio
async def test_a_real_image_comes_back() -> None:
    fine = httpx.Response(200, headers={"content-type": "image/png"}, content=a_png())
    async with httpx.AsyncClient(transport=transport(hero=fine)) as client:
        got = await library_media.fetch(client, "https://cdn.example/hero.jpg")

    assert got is not None and got.startswith(b"\x89PNG")


@pytest.mark.asyncio
async def test_rehosting_stores_what_it_can_and_records_what_it_could_not(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A missing image keeps the reference and raises a flag; it does not fail
    the import. An email whose hero has gone from the CDN is still a design."""
    settings = Settings(env="test", log_level="WARNING", assets_dir=str(tmp_path))  # type: ignore[arg-type]

    def handler(request: httpx.Request) -> httpx.Response:
        if "good" in str(request.url):
            return httpx.Response(200, headers={"content-type": "image/png"}, content=a_png())
        return httpx.Response(404)

    real = httpx.AsyncClient

    def patched(*args: object, **kwargs: object) -> httpx.AsyncClient:
        kwargs.pop("transport", None)
        return real(**{**kwargs, "transport": httpx.MockTransport(handler)})  # type: ignore[arg-type]

    monkeypatch.setattr(library_media.httpx, "AsyncClient", patched)

    out = await library_media.rehost(
        settings, ("https://cdn.example/good.png", "https://cdn.example/gone.png")
    )

    assert len(out.by_source) == 1
    assert out.failures == ["https://cdn.example/gone.png"]
    assert "good.png" not in next(iter(out.by_source.values()))  # stored under our own name


def test_rewriting_points_the_kept_html_at_our_copies() -> None:
    rehosted = library_media.Rehosted(
        by_source={"https://cdn.example/hero.jpg": "/library/imported/abc.png"}
    )

    html = library_media.rewrite('<img src="https://cdn.example/hero.jpg">', rehosted)

    assert html == '<img src="/library/imported/abc.png">'
