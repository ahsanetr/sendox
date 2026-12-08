"""Can the words on this photograph be read?

Not an opinion. The contrast between type and what is behind it is a ratio
defined by WCAG, computed from two luminances, and either it clears the bar or
it does not. The design critic was being asked for a judgement on something
arithmetic — and it was lenient: the first production laken email set white
type over a pale cream wall with no scrim and scored 15 of 16, with "hero" the
only mark dropped. A reader with that email on a phone in daylight does not
experience a 1.

So the ratio is computed here and acted on before anybody is asked for an
opinion, in the order a designer would try:

1. **Move the words.** A photograph is rarely uniformly bright; the dark third
   is usually somewhere. Moving the type costs nothing and changes no pixel.
2. **Darken behind them.** A gradient burned into a copy of the image, which
   is what `assets.darken` already makes.
3. **Give up and say so.** A hero that cannot carry type is a design fault
   worth reporting, not one to render and hope nobody notices.

The one thing it will not do is leave unreadable type on a photograph because
a model said the email looked fine.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import structlog

from sendox_api.services import assets

log = structlog.get_logger(__name__)

# WCAG AA for text that is not large. The hero's body copy is ordinary size,
# and it is the line that fails first.
MIN_CONTRAST = 4.5

# Where a hero may put its words. `hero_overlay` renders `top` as padding at
# the top and anything else as the bottom, so these are the two it can
# actually honour — "middle" exists in the measurements and not in the block.
PLACES = ("top", "bottom")


@dataclass(frozen=True)
class Reading:
    """What a measurement says about one photograph and one colour of type."""

    area: str
    contrast: float
    luminance: float

    @property
    def readable(self) -> bool:
        return self.contrast >= MIN_CONTRAST


def luminance_of(hex_colour: str) -> float:
    """The relative luminance of a hex colour, as WCAG defines it."""
    value = hex_colour.strip().lstrip("#")
    if len(value) == 3:
        value = "".join(channel * 2 for channel in value)
    if len(value) != 6:
        # An unreadable colour is treated as white, which is what the block
        # sets by default and the harder case to clear.
        return 1.0
    try:
        red, green, blue = (int(value[i : i + 2], 16) / 255 for i in (0, 2, 4))
    except ValueError:
        return 1.0
    return assets._relative_luminance(red, green, blue)


def _band(asset: Any, area: str) -> float:
    """The measured luminance of one third of a picture."""
    if area == "top":
        return float(getattr(asset, "luminance_top", 0.0) or 0.0)
    if area == "middle":
        return float(getattr(asset, "luminance_middle", 0.0) or 0.0)
    return float(getattr(asset, "luminance_bottom", 0.0) or 0.0)


def read(asset: Any, area: str, text_colour: str) -> Reading:
    """How legible this colour of type is over that part of this picture."""
    behind = _band(asset, area)
    return Reading(
        area=area,
        contrast=assets.contrast(luminance_of(text_colour), behind),
        luminance=behind,
    )


def best_place(asset: Any, text_colour: str) -> Reading:
    """Where on this picture the words read best."""
    return max(
        (read(asset, area, text_colour) for area in PLACES),
        key=lambda found: found.contrast,
    )
