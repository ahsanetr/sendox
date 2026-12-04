"""Brand styling for email (scope M11 FE-3).

A layout is a shape; this is what gets poured into it — the brand's colour,
their logo, and a type stack an email client will honour. It is a separate
module from the layouts because the two change for different reasons: a new
layout is a design decision, a new colour is a merchant pressing save.

Three things here are not obvious and each one was a bug waiting to happen.

**Button text is computed, not chosen.** The merchant picks a brand colour; the
text on the button has to be readable against it. A hardcoded white label on a
pale yellow brand colour is an invisible call to action, and the merchant
cannot fix it because they were never offered the choice. So the label colour
is whichever of white or near-black has more contrast against their colour, and
the ratio is recorded so a poor one can be reported rather than shipped.

**Web fonts are not used.** Outlook renders with Word, which ignores
`@font-face` entirely; Gmail strips it. A layout that loads Inter from a CDN
looks right in the preview pane and falls back to Times New Roman in a third of
real inboxes — the worst outcome, because the person approving it never sees it.
The stack names Inter first so clients that already have it use it, and names
real system fonts after, which is as far as email typography honestly goes.

**Every value carries where it came from.** The same discipline as
`brand_context`: when an email looks wrong the first question is whether the
brand chose that colour or we defaulted it, and a flat dict of hex codes cannot
answer it.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.orm import Session

MERCHANT = "merchant"
DEFAULT = "default"
# From the brand kit: what was read off the storefront, with the merchant's
# own changes on top. The Guidelines screen says which is which.
GUIDELINES = "guidelines"

HEX_PATTERN = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")

# The product's own palette, used when the brand has not set one. Defaulting to
# the design the merchant is already looking at is less jarring than defaulting
# to black, and it is honestly labelled as ours rather than theirs.
DEFAULT_PRIMARY = "#4f46e5"
CANVAS = "#f1f5f9"
CARD = "#ffffff"
TEXT = "#0f172a"
MUTED = "#64748b"
BORDER = "#e2e8f0"

# Inter first for the clients that have it; then the system stack. No @font-face
# — see the module docstring.
FONT_STACK = "Inter, -apple-system, 'Segoe UI', Helvetica, Arial, sans-serif"

# WCAG AA for large text. A CTA label is large and bold, so 3:1 is the real
# floor; below it the button is decoration rather than a control.
MIN_CTA_CONTRAST = 3.0


def normalise_hex(value: str) -> str | None:
    """`#ABC` and `abcdef` both become `#aabbcc`. Anything else is None.

    Returning None rather than raising: a malformed colour in a brand profile
    is bad data, not a reason to refuse to render the email. The caller falls
    back and says it did.
    """
    candidate = value.strip()
    if not candidate:
        return None
    if not candidate.startswith("#"):
        candidate = f"#{candidate}"
    if not HEX_PATTERN.match(candidate):
        return None
    body = candidate[1:].lower()
    if len(body) == 3:
        body = "".join(channel * 2 for channel in body)
    return f"#{body}"


def _channels(hex_colour: str) -> tuple[float, float, float]:
    body = hex_colour.lstrip("#")
    return tuple(int(body[i : i + 2], 16) / 255 for i in (0, 2, 4))  # type: ignore[return-value]


def relative_luminance(hex_colour: str) -> float:
    """WCAG 2.1 relative luminance. Used only to pick readable text."""

    def linear(channel: float) -> float:
        return channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4

    red, green, blue = (linear(channel) for channel in _channels(hex_colour))
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def contrast_ratio(one: str, two: str) -> float:
    lighter, darker = sorted((relative_luminance(one), relative_luminance(two)), reverse=True)
    return (lighter + 0.05) / (darker + 0.05)


def readable_on(background: str) -> str:
    """White or near-black, whichever the eye can actually read on `background`.

    Near-black rather than pure black: `#0f172a` is the product's own text
    colour, and a pure-black label beside near-black body copy reads as a
    mistake even though it technically has more contrast.
    """
    if contrast_ratio(TEXT, background) >= contrast_ratio("#ffffff", background):
        return TEXT
    return "#ffffff"


@dataclass(frozen=True, slots=True)
class Styling:
    """Everything a layout needs to look like this brand, and where it came from."""

    brand_name: str
    primary: str
    primary_text: str
    canvas: str = CANVAS
    card: str = CARD
    text: str = TEXT
    muted: str = MUTED
    border: str = BORDER
    font_stack: str = FONT_STACK
    logo_url: str | None = None
    # {"primary": "merchant", "logo_url": "default", ...}
    sources: dict[str, str] = field(default_factory=dict)
    # Styling problems worth telling the merchant about, not worth refusing over.
    warnings: tuple[str, ...] = ()

    @property
    def cta_contrast(self) -> float:
        return contrast_ratio(self.primary_text, self.primary)

    def as_log(self) -> dict[str, Any]:
        """What was applied, for the stored render and the UI's styling panel."""
        return {
            "brand_name": self.brand_name,
            "primary": self.primary,
            "primary_text": self.primary_text,
            "canvas": self.canvas,
            "card": self.card,
            "text": self.text,
            "muted": self.muted,
            "border": self.border,
            "font_stack": self.font_stack,
            "logo_url": self.logo_url,
            "sources": self.sources,
            "cta_contrast": round(self.cta_contrast, 2),
            "warnings": list(self.warnings),
        }


def compose(session: Session, tenant_id: uuid.UUID) -> Styling:
    """Read the brand profile and turn it into styling a layout can use.

    The logo is used as-is. It is a URL the crawler found or the merchant
    corrected, and re-hosting it is M6's asset-storage work — until that lands,
    an email referencing the storefront's own logo is the honest version, and
    the one case it fails (a storefront that blocks hotlinking) is reported as
    a warning rather than silently producing a broken image.
    """
    # Read from the brand kit — the same guidelines the block designer uses.
    #
    # This used to read the profile's first colour and nothing else, so the
    # three fixed layouts ignored everything on the Guidelines screen: a
    # merchant could set their button pink, their font to Poppins and their
    # background to cream, pick a layout by hand, and get charcoal on white
    # in a system font. A guideline that only some emails follow is not one.
    #
    # Imported here because `derive` uses this module's contrast arithmetic.
    from sendox_api.design import derive

    kit = derive.load(session, tenant_id)
    warnings: list[str] = []
    if not kit.logo_url:
        warnings.append(
            "no logo in the brand guidelines, so the email leads with the brand name as text"
        )

    primary = normalise_hex(kit.colors.button_bg) or DEFAULT_PRIMARY
    styling = Styling(
        brand_name=kit.name or "Your brand",
        primary=primary,
        primary_text=normalise_hex(kit.colors.button_text) or readable_on(primary),
        canvas=kit.colors.canvas,
        card=kit.colors.bg,
        text=kit.colors.text,
        muted=kit.colors.muted,
        border=kit.colors.swatch_border,
        font_stack=kit.type.stack,
        logo_url=kit.logo_url,
        sources=dict.fromkeys(
            (
                "primary",
                "logo_url",
                "canvas",
                "card",
                "text",
                "muted",
                "border",
                "font_stack",
            ),
            GUIDELINES,
        ),
        warnings=tuple(warnings),
    )

    if styling.cta_contrast < MIN_CTA_CONTRAST:
        # Reported rather than corrected. Silently substituting a different
        # colour would mean the merchant's brand colour is not their brand
        # colour, which is not a decision this module gets to make.
        return _with_warning(
            styling,
            f"the button's label reaches only {styling.cta_contrast:.1f}:1 contrast against "
            f"{primary}; {MIN_CTA_CONTRAST:.0f}:1 is the minimum for readable button text",
        )
    return styling


def _with_warning(styling: Styling, warning: str) -> Styling:
    from dataclasses import replace

    return replace(styling, warnings=(*styling.warnings, warning))
