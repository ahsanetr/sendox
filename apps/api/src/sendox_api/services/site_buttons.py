"""How a storefront's own button is shaped, read from its stylesheet.

An email's button was the system's: square, capitals, tracked wide, with a
pill for the closing call to action — on every brand, whatever its site
looked like. A reference email could change that shape too, which made a
brand's button somebody else's. A brand's button is the one on its site.

Read the way its colours are (see `site_colors`): from what a variable is
called and what a rule is applied to, with an explicit statement about the
*primary* button outranking one about buttons in general, and evidence
weighted by how much the stylesheet uses it. Four things are read — corner
radius, case, weight and tracking — and anything the stylesheet does not say
is left unsaid, so the caller keeps what it had.

No list of shops or themes is consulted.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from sendox_api.services.site_colors import (
    _BUTTON_NAME,
    _BUTTON_SELECTOR,
    _CAMPAIGN,
    _PRIMARY,
    _REFERENCE,
    _RULE,
    _STATE,
    EXPLICIT,
    GENERAL,
    RULE_WEIGHT,
    _selector,
    _Sheet,
)

# The roundest an email's button is drawn. A site's "999px" means "a pill",
# and a pill is whatever is at least half the button's height.
PILL = 50.0
# What a root em is taken to be, for a radius or tracking given in rems.
ROOT = 16.0
# The widest a label is tracked in an email, whatever the site does.
MAX_TRACKING = 3.0

# Somebody else's button on the shop's page: the payment provider's, at the
# checkout. Named for what it does, which is how its own stylesheet names it.
_NOT_THE_SHOPS = re.compile(r"checkout|accelerated|wallet|payment|pay-button", re.I)

_DECLARATION = re.compile(r"(?:^|;)\s*([a-z-]+)\s*:\s*([^;]+)", re.I)
_LENGTH = re.compile(r"^(-?\d*\.?\d+)(px|rem|em|%|vh|vw)?$", re.I)
_WEIGHTS = {"normal": "400", "regular": "400", "medium": "500", "semibold": "600", "bold": "700"}


@dataclass
class Shape:
    """A storefront's primary button, as far as its stylesheet says."""

    radius: str | None = None
    uppercase: bool | None = None
    font_weight: str | None = None
    letter_spacing: str | None = None
    # Where each answer was read from: a variable's name or a rule's selector.
    evidence: dict[str, str] = field(default_factory=dict)

    @property
    def empty(self) -> bool:
        return self.radius is None and self.uppercase is None and self.font_weight is None

    def as_dict(self) -> dict[str, Any]:
        said: dict[str, Any] = {
            key: value
            for key, value in (
                ("radius", self.radius),
                ("uppercase", self.uppercase),
                ("font_weight", self.font_weight),
                ("letter_spacing", self.letter_spacing),
            )
            if value is not None
        }
        if said:
            said["evidence"] = dict(self.evidence)
        return said


class _Votes:
    """One property's candidates. The most explicit wins, then the most used."""

    def __init__(self) -> None:
        self.seen: dict[str, tuple[int, float, str]] = {}

    def add(self, value: str, level: int, weight: float, source: str) -> None:
        had_level, had_weight, had_source = self.seen.get(value, (0, 0.0, source))
        if level > had_level:
            self.seen[value] = (level, weight, source)
        elif level == had_level:
            self.seen[value] = (level, had_weight + weight, had_source)

    def winner(self) -> tuple[str, str] | None:
        if not self.seen:
            return None
        value, (_, _, source) = max(self.seen.items(), key=lambda item: item[1][:2])
        return value, source


def _resolved(sheet: _Sheet, value: str, depth: int = 0) -> str:
    """A declared value with `var()` followed to where it leads."""
    value = value.split("!")[0].strip()
    reference = _REFERENCE.fullmatch(value)
    if reference and depth < 5:
        target = sheet.raw.get(reference.group(1).lower())
        if target is not None:
            return _resolved(sheet, target, depth + 1)
        return _resolved(sheet, reference.group(2) or "", depth + 1)
    return value


def _pixels(value: str, *, em: float = ROOT) -> float | None:
    found = _LENGTH.match(value.strip())
    if not found:
        return None
    number, unit = float(found.group(1)), (found.group(2) or "px").lower()
    if unit == "px":
        return number
    if unit == "rem":
        return number * ROOT
    if unit == "em":
        return number * em
    return None


def _radius(value: str) -> str | None:
    """A corner radius an email can draw, or None where it is not one number."""
    corners = value.split("/")[0].split()
    if not corners or len(set(corners)) != 1:
        return None
    corner = corners[0]
    if corner.endswith("%"):
        try:
            return f"{PILL:g}px" if float(corner[:-1]) >= 50 else None
        except ValueError:
            return None
    # A font's own em: a button's label is about thirteen pixels.
    pixels = _pixels(corner, em=13.0)
    if pixels is None or pixels < 0:
        return None
    return f"{min(round(pixels), PILL):g}px"


def _weight(value: str) -> str | None:
    value = value.strip().lower()
    if value in _WEIGHTS:
        return _WEIGHTS[value]
    if value.isdigit() and 100 <= int(value) <= 900:
        return value
    return None


def _tracking(value: str) -> str | None:
    value = value.strip().lower()
    if value == "normal":
        return "0px"
    pixels = _pixels(value, em=13.0)
    if pixels is None:
        return None
    return f"{min(max(round(pixels, 1), 0.0), MAX_TRACKING):g}px"


def _case(value: str) -> str | None:
    value = value.strip().lower()
    if value == "uppercase":
        return "upper"
    if value in ("none", "capitalize", "lowercase", "initial", "unset"):
        return "as written"
    return None


_READERS = (
    ("radius", re.compile(r"radius", re.I), ("border-radius",), _radius),
    (
        "case",
        re.compile(r"transform|uppercase|(?:^|-)case(?:-|$)", re.I),
        ("text-transform",),
        _case,
    ),
    ("weight", re.compile(r"weight", re.I), ("font-weight",), _weight),
    (
        "tracking",
        re.compile(r"letter-spacing|tracking|(?:^|-)spacing(?:-|$)", re.I),
        ("letter-spacing",),
        _tracking,
    ),
)


def read(css: str) -> Shape:
    """The shape of the storefront's primary button, with where each part was read."""
    sheet = _Sheet(css)
    votes = {name: _Votes() for name, *_ in _READERS}

    # --- what variables are called
    for name, value in sheet.raw.items():
        if not _BUTTON_NAME.search(name) or _STATE.search(name) or _CAMPAIGN.search(name):
            continue
        if _NOT_THE_SHOPS.search(name):
            continue
        level = EXPLICIT if _PRIMARY.search(name) else GENERAL
        for prop, named, _, parse in _READERS:
            if not named.search(name):
                continue
            parsed = parse(_resolved(sheet, value))
            if parsed is not None:
                votes[prop].add(parsed, level, sheet.weight(name), name)
            break

    # --- what rules are applied to
    for raw_selector, body in _RULE.findall(css):
        if raw_selector.lstrip().startswith("@"):
            continue
        parts = [_selector(part) for part in raw_selector.split(",")]
        buttons = [
            part
            for part in parts
            if part
            and _BUTTON_SELECTOR.search(part)
            and not _STATE.search(part)
            and not _CAMPAIGN.search(part)
            and not _NOT_THE_SHOPS.search(part)
            # One button in one form, named by its id, is not the shop's button.
            and "#" not in part
        ]
        if not buttons:
            continue
        primary = [part for part in buttons if _PRIMARY.search(part)]
        level = EXPLICIT if primary else GENERAL
        # The plainest selector speaks for the most buttons: `.button` over
        # `.warranty-form .button`.
        shown = min(primary or buttons, key=lambda part: len(part.split()))
        weight = RULE_WEIGHT / len(shown.split())
        declared = {prop.lower(): value for prop, value in _DECLARATION.findall(body)}
        for prop, _, properties, parse in _READERS:
            for css_property in properties:
                if css_property in declared:
                    parsed = parse(_resolved(sheet, declared[css_property]))
                    if parsed is not None:
                        votes[prop].add(parsed, level, weight, shown)

    shape = Shape()
    if (won := votes["radius"].winner()) is not None:
        shape.radius, shape.evidence["radius"] = won
    if (won := votes["weight"].winner()) is not None:
        shape.font_weight, shape.evidence["font_weight"] = won
    if (won := votes["case"].winner()) is not None:
        shape.uppercase, shape.evidence["uppercase"] = won[0] == "upper", won[1]
    elif not shape.empty:
        # A stylesheet that styles its buttons and never asks for capitals
        # sets them as written: that is what a browser does with no rule.
        shape.uppercase = False
        shape.evidence["uppercase"] = "no rule asks for capitals"
    if (won := votes["tracking"].winner()) is not None:
        shape.letter_spacing, shape.evidence["letter_spacing"] = won
    elif shape.uppercase is False:
        shape.letter_spacing = "0px"
    return shape
