"""Turn a saved email into something safe to keep and safe to render.

An operator exports an email they received and uploads it. That file is not a
design asset yet — it is a message addressed to a person, carrying a tracking
pixel aimed at their inbox, links that identify them, and their own address in
the footer. All of that comes out before anything is stored, and before
anything is fetched.

The order matters and it is the whole point of this module:

1. **Pixels are removed before any request is made.** Importing an email must
   never register as an open on the operator's address. A 1x1 image, an image
   hidden with `display:none`, and anything whose URL looks like an ESP's open
   endpoint are all stripped while the document is still inert. Only what
   survives that is ever fetched.
2. **Links are defused, not followed.** `href` is removed, so the rendered
   screenshot cannot navigate and nothing can resolve a redirect. The original
   target is parked in `data-sendox-href` as inert text, because knowing where
   a reference's buttons pointed is useful and visiting them is not.
3. **Addresses are scrubbed from everything**, including URL query strings,
   where unsubscribe links usually carry the recipient. Brand addresses go too.
   A design reference loses nothing by not knowing who support@ is.
4. **Scripts never survive.** The cleaned HTML is rendered in a real browser to
   photograph it, so `<script>`, `<iframe>`, `<object>` and every `on*`
   handler are removed rather than trusted.

Images embedded in the file as attachments come back as `inline_images` and
need no network at all. Only genuinely remote `<img src>` values are returned
for fetching, and never an `<a href>`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from email import policy
from email.parser import BytesParser
from typing import Any

import structlog
from selectolax.lexbor import LexborHTMLParser, LexborNode

log = structlog.get_logger(__name__)

# An image this small is a pixel, whatever it calls itself.
PIXEL_MAX = 3

# Paths and names ESPs use for open tracking. Matched case-insensitively
# against the whole URL, before any request is made.
#
# `/op/` is dengage's, which is how the operator's own newsletters arrive;
# the rest are the common ones. This list does not have to be exhaustive to
# be worth having — the size and visibility checks catch the generic case,
# and this catches the ones that arrive at a plausible size.
TRACKER_HINTS = (
    "/op/",
    "/o/",
    "/oo/",
    "open.aspx",
    "opentracking",
    "/track/open",
    "track/open.php",
    "wf/open",
    "/e/o/",
    "__ptq.gif",
    "/pixel",
    "pixel.gif",
    "pixel.png",
    "spacer.gif",
    "/beacon",
    "utm_medium=email&utm_open",
    "/q/",
)

# Tags that must never reach a browser.
DANGEROUS = ("script", "iframe", "object", "embed", "noscript", "link", "meta", "base")

ADDRESS = re.compile(r"[\w.!#$%&'*+/=?^`{|}~-]+@[\w-]+(?:\.[\w-]+)+")

# `email=`, `em=`, `e=`, `recipient=`, `subscriber_id=` and friends, with
# whatever follows up to the next separator.
ADDRESS_PARAM = re.compile(
    r"([?&](?:email|em|e|addr|address|recipient|rcpt|subscriber|sid|uid|contact)=)[^&\"'\s>]*",
    re.IGNORECASE,
)

REMOVED = "[address removed]"


@dataclass(frozen=True)
class Inline:
    """An image the file carried with it, so no request is needed."""

    cid: str
    data: bytes
    media_type: str


@dataclass(frozen=True)
class Cleaned:
    html: str
    subject: str
    # Remote `<img src>` values that survived the pixel strip. Nothing else is
    # ever a candidate for fetching.
    remote_images: tuple[str, ...]
    inline_images: tuple[Inline, ...]
    pixels_removed: int
    links_defused: int
    addresses_removed: int

    @property
    def summary(self) -> str:
        return (
            f"{self.pixels_removed} pixels removed, {self.links_defused} links defused, "
            f"{self.addresses_removed} addresses scrubbed"
        )


class CannotRead(ValueError):
    """The file is not an email we can take an HTML part from."""


def _style_of(node: LexborNode) -> str:
    return (node.attributes.get("style") or "").lower().replace(" ", "")


def _dimension(node: LexborNode, name: str) -> int | None:
    """A width or height in pixels, from the attribute or the style."""
    raw = (node.attributes.get(name) or "").strip().lower().removesuffix("px")
    if raw.isdigit():
        return int(raw)
    found = re.search(rf"{name}:(\d+)px", _style_of(node))
    return int(found.group(1)) if found else None


def is_pixel(node: LexborNode) -> bool:
    """Whether this image exists to report that the email was opened.

    Three independent tests, because a tracker only has to fail one of them
    to get through: how big it says it is, whether it is meant to be seen, and
    what its URL looks like.
    """
    source = (node.attributes.get("src") or "").lower()
    if any(hint in source for hint in TRACKER_HINTS):
        return True

    style = _style_of(node)
    if "display:none" in style or "visibility:hidden" in style or "opacity:0" in style:
        return True

    width, height = _dimension(node, "width"), _dimension(node, "height")
    # Both small is a pixel. One small and one unset is also a pixel: a 1px
    # wide image is not a photograph whatever its height says.
    if width is not None and width <= PIXEL_MAX and (height is None or height <= PIXEL_MAX):
        return True
    return bool(height is not None and height <= PIXEL_MAX and width is None)


def _html_part(message: Any) -> tuple[str, tuple[Inline, ...]]:
    """The richest HTML part, and whatever images travelled with it."""
    html = ""
    inline: list[Inline] = []
    for part in message.walk():
        kind = part.get_content_type()
        if kind == "text/html":
            try:
                body = part.get_content()
            except (LookupError, UnicodeDecodeError):
                payload = part.get_payload(decode=True) or b""
                body = payload.decode("utf-8", "replace")
            if len(body) > len(html):
                html = body
        elif kind.startswith("image/"):
            cid = (part.get("Content-ID") or "").strip("<>")
            payload = part.get_payload(decode=True)
            if cid and payload:
                inline.append(Inline(cid=cid, data=payload, media_type=kind))
    if not html:
        raise CannotRead("the file has no HTML part, so there is no design in it to keep")
    return html, tuple(inline)


def scrub_addresses(text: str) -> tuple[str, int]:
    """Every address out, including the ones hiding in query strings."""
    text, params = ADDRESS_PARAM.subn(r"\1removed", text)
    text, plain = ADDRESS.subn(REMOVED, text)
    return text, params + plain


def clean(raw: bytes) -> Cleaned:
    """Everything above, in order. Raises `CannotRead` if there is no HTML."""
    message = BytesParser(policy=policy.default).parsebytes(raw)
    html, inline = _html_part(message)

    subject = str(message.get("Subject") or "").strip()
    subject, _ = scrub_addresses(subject)

    tree = LexborHTMLParser(html)

    for tag in DANGEROUS:
        for node in tree.css(tag):
            node.decompose()

    pixels = 0
    remote: list[str] = []
    for node in tree.css("img"):
        if is_pixel(node):
            node.decompose()
            pixels += 1
            continue
        source = (node.attributes.get("src") or "").strip()
        if source.lower().startswith(("http://", "https://")):
            remote.append(source)
        elif not source.lower().startswith("cid:"):
            # A `data:` URI, a relative path with no base, or something
            # stranger. Nothing to fetch and nothing to render.
            node.decompose()

    defused = 0
    for node in tree.css("a"):
        target = node.attributes.get("href")
        if target is None:
            continue
        # Parked, not kept live: no href means the screenshot cannot
        # navigate and no redirect can be resolved from this document.
        node.attrs["data-sendox-href"] = target
        del node.attrs["href"]
        defused += 1

    # Inline handlers, after the tag sweep: `onerror` on a surviving image is
    # the obvious way back in.
    for node in tree.css("*"):
        for name in list(node.attributes):
            if name.lower().startswith("on"):
                del node.attrs[name]

    cleaned = tree.html or ""
    cleaned, addresses = scrub_addresses(cleaned)

    log.info(
        "eml.cleaned",
        pixels=pixels,
        links=defused,
        addresses=addresses,
        remote_images=len(remote),
        inline_images=len(inline),
    )
    return Cleaned(
        html=cleaned,
        subject=subject[:300],
        remote_images=tuple(dict.fromkeys(remote)),
        inline_images=inline,
        pixels_removed=pixels,
        links_defused=defused,
        addresses_removed=addresses,
    )
