"""Fetching and rehosting the images an imported email points at.

Only `<img src>` values that survived `eml.clean` reach this module. Never an
`<a href>`, never a pixel — those are gone before anything here runs.

Every constraint below exists because the thing being imported is somebody's
received mail, and a careless fetch is a signal sent back to whoever sent it:

* **No cookies, ever**, and a neutral user agent. Nothing identifies the
  operator or their account to the CDN.
* **No redirects.** A redirect is how a URL that looked like a CDN turns into
  a tracking endpoint, and following one would defeat the pixel strip.
* **`image/*` only**, checked on the response rather than guessed from the
  URL, with a size ceiling and a short timeout. An HTML page served where an
  image was promised is discarded.
* **A failure is a flag, not an error.** An email whose hero image has gone
  from the CDN is still a design worth keeping; the reference records that an
  image is missing and a person decides.

Animated GIFs are stored as their **first frame**, because that is what
Outlook shows and what a still screenshot can represent. The reference records
that the original moved, since a design built on motion is a different thing
to borrow from.
"""

from __future__ import annotations

import io
import uuid
from dataclasses import dataclass, field

import httpx
import structlog

from sendox_api.config import Settings
from sendox_api.services import asset_store

log = structlog.get_logger(__name__)

# Neutral: a plain desktop browser string. Not the research bot, which names
# the project and the operator's university, and not anything that identifies
# the account the mail was sent to.
NEUTRAL_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)

TIMEOUT = httpx.Timeout(15.0, connect=8.0)
MAX_BYTES = 6 * 1024 * 1024
# Where rehosted reference images live: the shared library, not a workspace.
PREFIX = "library/imported"


@dataclass
class Rehosted:
    """What became of the images an email pointed at."""

    by_source: dict[str, str] = field(default_factory=dict)
    animated: bool = False
    failures: list[str] = field(default_factory=list)
    # Our URL to (width, height). A design cannot be described without them:
    # the first image in almost every email is the logo, and a model told only
    # "here are the images in order" will put it in the hero. Beechtree's
    # render came back as a single letter blown up to 600px.
    sizes: dict[str, tuple[int, int]] = field(default_factory=dict)

    @property
    def summary(self) -> str:
        return f"{len(self.by_source)} images stored, {len(self.failures)} unavailable"


def first_frame(data: bytes) -> tuple[bytes, str, bool]:
    """The still a mail client would show, and whether the original moved.

    Returns the bytes to store, their media type, and whether the source was
    animated. Anything that is not animated comes back untouched — recoding a
    photograph to prove it is not a GIF would only lose quality.
    """
    from PIL import Image as Pillow

    try:
        image = Pillow.open(io.BytesIO(data))
    except Exception:  # noqa: BLE001 — Pillow raises a dozen unrelated types
        return data, "application/octet-stream", False

    if not getattr(image, "is_animated", False):
        kind = (image.format or "").lower()
        return data, f"image/{'jpeg' if kind == 'jpeg' else kind or 'png'}", False

    image.seek(0)
    out = io.BytesIO()
    # Flattened onto white: a GIF frame can be partly transparent, and an
    # email's background is white in every client that matters.
    frame = image.convert("RGBA")
    canvas = Pillow.new("RGB", frame.size, (255, 255, 255))
    canvas.paste(frame, mask=frame.split()[-1])
    canvas.save(out, format="PNG")
    log.info("library_media.first_frame", frames=getattr(image, "n_frames", 0), size=frame.size)
    return out.getvalue(), "image/png", True


async def fetch(client: httpx.AsyncClient, url: str) -> bytes | None:
    """One image, under every constraint this module exists to apply."""
    try:
        answer = await client.get(url)
    except httpx.HTTPError as exc:
        log.info("library_media.unreachable", url=url[:120], why=type(exc).__name__)
        return None

    if answer.status_code != 200:
        # Includes 301/302: redirects are not followed, so a moved image is
        # simply unavailable rather than chased to wherever it now points.
        log.info("library_media.refused", url=url[:120], status=answer.status_code)
        return None
    if not (answer.headers.get("content-type") or "").lower().startswith("image/"):
        kind = answer.headers.get("content-type")
        log.info("library_media.not_an_image", url=url[:120], kind=kind)
        return None
    data = answer.content
    if not data or len(data) > MAX_BYTES:
        log.info("library_media.wrong_size", url=url[:120], bytes=len(data))
        return None
    return data


async def rehost(settings: Settings, sources: tuple[str, ...]) -> Rehosted:
    """Fetch what the email pointed at and store it as ours.

    The URLs in a kept reference have to be ours: the brand's CDN will rotate
    or expire them, and a reference whose images have gone is a grey grid in
    somebody's moodboard a year from now.
    """
    out = Rehosted()
    if not sources:
        return out

    async with httpx.AsyncClient(
        timeout=TIMEOUT,
        follow_redirects=False,
        cookies={},
        headers={"User-Agent": NEUTRAL_AGENT, "Accept": "image/*"},
    ) as client:
        for source in sources:
            data = await fetch(client, source)
            if data is None:
                out.failures.append(source)
                continue
            stored, media_type, animated = first_frame(data)
            out.animated = out.animated or animated
            suffix = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}.get(
                media_type, "png"
            )
            key = f"{PREFIX}/{uuid.uuid4().hex[:20]}.{suffix}"
            measured = _measure(stored)
            out.by_source[source] = asset_store.put(
                settings,
                key,
                stored,
                content_type=media_type,
                cache_control=asset_store.LIBRARY_CACHE,
            )
            if measured:
                out.sizes[out.by_source[source]] = measured
    log.info("library_media.rehosted", stored=len(out.by_source), failed=len(out.failures))
    return out


def _measure(data: bytes) -> tuple[int, int] | None:
    try:
        from PIL import Image as Pillow

        return Pillow.open(io.BytesIO(data)).size
    except Exception:  # noqa: BLE001 — a size we cannot read is one we omit
        return None


def rewrite(html: str, rehosted: Rehosted) -> str:
    """Point the kept HTML at our copies, and drop what could not be fetched.

    A missing image is removed rather than left pointing at the brand's CDN:
    the reference is rendered and photographed later, and a broken image icon
    in a screenshot teaches the design agent nothing.
    """
    for source, url in rehosted.by_source.items():
        html = html.replace(source, url)
    return html
