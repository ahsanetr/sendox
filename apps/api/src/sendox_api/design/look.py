"""What a design's named choices mean in pixels, and where they stop.

A design chooses `compact` or `airy`, `small` or `large`, a tile shape. It
never chooses a number, because a model given a number picks 7px of padding
for a hero and 61px headlines. The steps are here, with their limits, and
nothing in this file is about any one brand: every size starts from the
brand kit and is moved a step from there.

The limits are the ones that keep an email an email: type a phone can read,
bands that do not touch, bands that are not holes.
"""

from __future__ import annotations

import re
from typing import Any

from sendox_api.design.kit import BrandKit

# How far each step moves the vertical padding of every band.
DENSITY = {"compact": 0.72, "regular": 1.0, "airy": 1.2}
# Padding under this is structure, not rhythm — the gap between a photograph
# and its caption — and is left alone.
RHYTHM_FROM = 18
PADDING_LIMITS = (12, 76)

TYPE_SCALE = {"small": 0.9, "regular": 1.0, "large": 1.12}
# Smallest and largest each size may become, whatever the kit and the step.
HERO_LIMITS = (30, 50)
HERO_MOBILE_LIMITS = (26, 36)
HEADING_LIMITS = (22, 34)

# Height over width of a product photograph, by name.
TILE_RATIO = {"square": 1.0, "portrait": 1.25, "landscape": 0.75}

_SECTION = re.compile(r'(<mj-section\b[^>]*?\spadding=")([^"]+)(")')


def _px(value: str) -> float | None:
    text = value.strip()
    if not text.endswith("px") and text != "0":
        return None
    try:
        return float(text.removesuffix("px"))
    except ValueError:
        return None


def _stepped(value: str, factor: float, limits: tuple[int, int]) -> str:
    size = _px(value)
    if size is None:
        return value
    low, high = limits
    return f"{round(min(high, max(low, size * factor)))}px"


def kit_for(kit: BrandKit, look: Any) -> BrandKit:
    """The brand kit, with its type moved by the design's chosen step."""
    if look is None:
        return kit
    factor = TYPE_SCALE.get(getattr(look, "type_scale", "regular"), 1.0)
    update: dict[str, Any] = {}
    if factor != 1.0:
        update["type"] = kit.type.model_copy(
            update={
                "hero_size": _stepped(kit.type.hero_size, factor, HERO_LIMITS),
                "hero_size_mobile": _stepped(kit.type.hero_size_mobile, factor, HERO_MOBILE_LIMITS),
                "heading_size": _stepped(kit.type.heading_size, factor, HEADING_LIMITS),
            }
        )
    if getattr(look, "tight_buttons", False):
        vertical, _, horizontal = kit.button.inner_padding.partition(" ")
        side = min(_px(horizontal or vertical) or 20.0, 14.0)
        tracking = min(_px(kit.button.letter_spacing) or 0.0, 0.5)
        size = min(_px(kit.button.font_size) or 13.0, 12.0)
        update["button"] = kit.button.model_copy(
            update={
                "inner_padding": f"{vertical} {side:g}px",
                "letter_spacing": f"{tracking:g}px",
                "font_size": f"{size:g}px",
            }
        )
    return kit.model_copy(update=update) if update else kit


def respaced(markup: str, look: Any) -> str:
    """One band's markup, with its vertical padding moved by the density step.

    Only the padding of the band itself, only top and bottom, and only where
    it is rhythm: the sides are what keep words off the edge of a phone.
    """
    factor = DENSITY.get(getattr(look, "density", "regular"), 1.0) if look is not None else 1.0
    if factor == 1.0:
        return markup

    def moved(match: re.Match[str]) -> str:
        parts = match.group(2).split()
        if len(parts) == 1:
            parts = parts * 4
        elif len(parts) == 2:
            parts = [parts[0], parts[1], parts[0], parts[1]]
        elif len(parts) == 3:
            parts = [parts[0], parts[1], parts[2], parts[1]]
        for index in (0, 2):
            size = _px(parts[index])
            if size is not None and size >= RHYTHM_FROM:
                parts[index] = _stepped(parts[index], factor, PADDING_LIMITS)
        return f"{match.group(1)}{' '.join(parts)}{match.group(3)}"

    return _SECTION.sub(moved, markup)
