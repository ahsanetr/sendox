"""An email that is sent carries our copy of every picture in it.

The picture pool is addresses and measurements: the photographs stay on the
merchant's own CDN, and that is right for a pool of a hundred and twenty
pictures of which an email uses six. It is wrong for the six. An email is read
for weeks after it is sent, and in that time the merchant renames a product,
replaces a hero, or moves shop — and every copy of the email already delivered
shows a broken image where the photograph was, with nothing anybody can do.

So at the moment a send is planned, and not before, each picture the built
email uses is fetched once, stored under the workspace's own prefix, and the
email is rewritten to point at the copy. A draft that is never sent copies
nothing. A picture used by three emails is stored once, because the name is a
hash of its contents.

**The fetch is deliberately dull.** Images only — the content type is checked
and anything else is left alone. No cookies, a neutral user agent, a size cap,
a timeout, and a short redirect limit. It asks for JPEG, PNG or GIF ahead of
WebP, because a CDN that negotiates formats will otherwise hand over a WebP
that desktop Outlook cannot draw.

**A picture that cannot be copied stops the send.** It is already broken or
about to be, and "sent with a hole in it" is not recoverable; "not sent, and
here is which picture" is.
"""

from __future__ import annotations

import hashlib
import io
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from html import unescape

import httpx
import structlog

from sendox_api.config import Settings
from sendox_api.models import EmailRender
from sendox_api.services import asset_store

log = structlog.get_logger(__name__)

MAX_BYTES = 12_000_000
TIMEOUT = httpx.Timeout(20.0, connect=8.0)
MAX_REDIRECTS = 3
# An email column is 600px; twice that is a sharp picture on any screen, and
# a 2,800px hero is three megabytes of detail nobody can see.
MAX_WIDTH = 1400

HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; image-fetch)",
    "Accept": "image/jpeg,image/png,image/gif;q=0.9,image/*;q=0.5",
}
EXTENSIONS = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/gif": ".gif",
    "image/webp": ".webp",
}

# Every place a built email names a picture: an image tag, the VML Outlook
# reads for a hero, a table background, and a CSS background. Not `url(` in
# general — a stylesheet's `url(` is as likely to be a font.
_IN_HTML = re.compile(
    r"""<(?:img|v:image|v:fill)\b[^>]*?\bsrc\s*=\s*["']([^"']+)["']"""
    r"""|\bbackground\s*=\s*["']([^"']+)["']"""
    r"""|background(?:-image)?\s*:[^;"'{}]*?url\(\s*["']?([^"')\s]+)["']?\s*\)""",
    re.IGNORECASE,
)

Fetch = Callable[[str], tuple[bytes, str] | None]


class CannotHost(RuntimeError):
    """A picture in the email could not be copied, and which one."""


@dataclass
class Hosted:
    copied: int = 0
    already_ours: int = 0
    skipped: str = ""
    urls: dict[str, str] = field(default_factory=dict)


def pictures_in(html: str) -> list[str]:
    """Every remote picture address in the email, as written, once each."""
    found: list[str] = []
    for match in _IN_HTML.finditer(html):
        raw = next((group for group in match.groups() if group), "")
        if raw.startswith(("http://", "https://")) and raw not in found:
            found.append(raw)
    return found


def _ours(settings: Settings, url: str) -> bool:
    bases = [asset_store.public_url(settings, "") if asset_store.configured(settings) else ""]
    bases += [settings.tracking_origin.rstrip("/") + "/", settings.api_base_url.rstrip("/") + "/"]
    return any(base and url.startswith(base) for base in bases)


def fetch(url: str) -> tuple[bytes, str] | None:
    """The picture and its type, or nothing. Never raises."""
    try:
        with (
            httpx.Client(
                timeout=TIMEOUT, follow_redirects=True, max_redirects=MAX_REDIRECTS, headers=HEADERS
            ) as client,
            client.stream("GET", url) as response,
        ):
            kind = response.headers.get("content-type", "").split(";")[0].strip().lower()
            if response.status_code != 200 or not kind.startswith("image/"):
                return None
            data = bytearray()
            for chunk in response.iter_bytes():
                data += chunk
                if len(data) > MAX_BYTES:
                    return None
        return bytes(data), kind
    except httpx.HTTPError:
        return None


def fit(data: bytes, kind: str) -> tuple[bytes, str]:
    """The picture at a size an email can use. Unchanged if it already is.

    Animated pictures and anything unreadable are passed through as they are:
    a GIF resized frame by frame is a different and worse GIF.
    """
    from PIL import Image, UnidentifiedImageError

    try:
        image = Image.open(io.BytesIO(data))
        if getattr(image, "is_animated", False) or image.width <= MAX_WIDTH:
            return data, kind
        height = round(image.height * MAX_WIDTH / image.width)
        keeps_alpha = image.mode in ("RGBA", "LA", "P") and kind == "image/png"
        resized = image.convert("RGBA" if keeps_alpha else "RGB").resize((MAX_WIDTH, height))
        out = io.BytesIO()
        if keeps_alpha:
            resized.save(out, format="PNG", optimize=True)
            return out.getvalue(), "image/png"
        resized.save(out, format="JPEG", quality=86, optimize=True)
        return out.getvalue(), "image/jpeg"
    except (UnidentifiedImageError, OSError, ValueError):
        return data, kind


def host(
    settings: Settings,
    tenant_id: uuid.UUID,
    render: EmailRender,
    *,
    fetcher: Fetch = fetch,
) -> Hosted:
    """Copy every picture this email uses and point the email at the copies.

    Idempotent: a second call finds only our own addresses and does nothing.
    """
    done = Hosted()
    wanted = pictures_in(render.html or "")
    if not wanted:
        return done
    if not asset_store.configured(settings):
        if settings.is_production:
            raise CannotHost(
                "image storage is not set up, so this email's pictures cannot be copied "
                "and it would be sent pointing at somebody else's server"
            )
        # A laptop has no bucket and sends nothing real. Said, not hidden.
        done.skipped = "no image storage is configured here, so nothing was copied"
        log.info("image_hosting.skipped", render=str(render.id), reason=done.skipped)
        return done

    html = render.html
    for raw in wanted:
        url = unescape(raw)
        if _ours(settings, url):
            done.already_ours += 1
            continue
        got = fetcher(url)
        if got is None:
            raise CannotHost(
                f"a picture in this email could not be copied: {url[:200]} — it may have "
                "been moved or removed. Choose another picture and build the email again."
            )
        data, kind = fit(*got)
        name = f"used/{hashlib.sha256(data).hexdigest()[:32]}{EXTENSIONS.get(kind, '.img')}"
        copy = asset_store.put(
            settings, asset_store.asset_key(tenant_id, name), data, content_type=kind
        )
        html = html.replace(raw, copy)
        done.urls[url] = copy
        done.copied += 1

    if done.copied:
        render.html = html
        render.html_bytes = len(html.encode())
    log.info(
        "image_hosting.hosted",
        render=str(render.id),
        tenant=str(tenant_id),
        copied=done.copied,
        already_ours=done.already_ours,
    )
    return done
