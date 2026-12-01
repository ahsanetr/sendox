"""Square product thumbnails, decided once at sync.

A product grid is only as tidy as its photography. A catalogue mixes a
portrait shot of a model in pyjamas with a landscape shot of a sleep mask,
and because an email column sizes to its own content, two cells side by side
come out different heights and their captions stop lining up. Nothing in the
block library can fix that — the block is handed a URL and has no idea what
shape the pixels are.

Shopify's CDN will crop on request, so the fix is to ask it for a square at
the point the URL is stored, and let every later reader — the renderer, the
preview, the library — get a consistent shape for free.

Only Shopify's CDN understands these parameters. A URL from anywhere else is
returned untouched rather than being handed parameters that would at best be
ignored and at worst break a signed link.
"""

from __future__ import annotations

from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import structlog

log = structlog.get_logger(__name__)

# 600 because the email body is 600px and a two-up grid therefore asks for at
# most 300 CSS pixels — 600 covers that at 2x on a retina screen without
# paying for pixels nobody sees.
THUMBNAIL_SIZE = 600

# The hosts that honour width/height/crop. `cdn.shopify.com` is where the
# platform serves from; a store on its own domain proxies the same CDN under
# `/cdn/shop/`, which is why the path is checked too.
_CDN_HOSTS = ("cdn.shopify.com", "cdn.shopifycdn.net")
_CDN_PATHS = ("/cdn/shop/", "/cdn/shopifycloud/", "/s/files/")


def is_shopify_cdn(url: str) -> bool:
    parsed = urlparse(url)
    host = parsed.netloc.lower()
    if any(host == h or host.endswith("." + h) for h in _CDN_HOSTS):
        return True
    return any(parsed.path.startswith(p) for p in _CDN_PATHS)


def square(url: str | None, size: int = THUMBNAIL_SIZE) -> str | None:
    """A centre-cropped square version of a Shopify image URL.

    Existing parameters are kept — `v=` is the cache buster that makes a
    replaced image actually appear, so dropping it would serve the old photo
    indefinitely.
    """
    if not url or not url.strip():
        return url
    if not is_shopify_cdn(url):
        return url

    parsed = urlparse(url)
    params = dict(parse_qsl(parsed.query, keep_blank_values=True))
    params["width"] = str(size)
    params["height"] = str(size)
    params["crop"] = "center"
    return urlunparse(parsed._replace(query=urlencode(params)))


def original(url: str | None) -> str | None:
    """The same image without any crop we asked for.

    A product card wants a square; a hero wants the photograph as shot. The
    featured image is stored cropped, so collecting assets from it would
    fill the pool with squares and a hero would be a square — which, in a
    600-pixel column, is a very tall header.
    """
    if not url or not is_shopify_cdn(url):
        return url
    parsed = urlparse(url)
    params = {
        k: v
        for k, v in parse_qsl(parsed.query, keep_blank_values=True)
        if k not in ("width", "height", "crop")
    }
    return urlunparse(parsed._replace(query=urlencode(params)))


def all_media(raw: dict[str, object]) -> list[str]:
    """Every image on a product, in the order the merchant arranged them.

    Uncropped, because these are the pool a hero is chosen from. Shopify
    puts the featured image first, so the rest are the alternate angles and
    the lifestyle shots.
    """
    images = raw.get("images") or []
    out: list[str] = []
    if isinstance(images, list):
        for item in images:
            src = item.get("src") if isinstance(item, dict) else None
            if isinstance(src, str) and src.strip():
                kept = original(src.strip())
                if kept and kept not in out:
                    out.append(kept)
    single = raw.get("image")
    if isinstance(single, dict):
        src = single.get("src")
        if isinstance(src, str) and src.strip():
            kept = original(src.strip())
            if kept and kept not in out:
                out.append(kept)
    return out[:12]
