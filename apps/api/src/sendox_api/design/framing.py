"""Where a crop falls on a photograph.

A picture is cropped in three places — a product tile, a full-width band and
the photograph of a drawn hero — and all three ask the same question: which
part is kept. The answer is the part with the subject in it, and never a part
that cuts through somebody's face.

What is known about a picture comes from when it was looked at: a point the
eye goes to, and the box that holds every head in it. Both are fractions of
the picture's width and height, so they survive resizing.
"""

from __future__ import annotations

from dataclasses import dataclass

# How much room a head is given around the box drawn on it, as a share of the
# box. The box is a model's estimate, and hair and a chin are easy to clip.
HEAD_ROOM = 0.18


@dataclass(frozen=True)
class Marks:
    """What a crop has to respect in one photograph."""

    focus: tuple[float, float] | None = None
    heads: tuple[float, float, float, float] | None = None

    @property
    def key(self) -> str:
        """A short name for these marks, for the name of a stored crop."""
        parts = [*(self.focus or ()), *(self.heads or ())]
        return "-".join(f"{round(value * 100)}" for value in parts)

    def along(self, axis: int) -> tuple[float | None, tuple[float, float] | None]:
        """(the focus, the span that must stay whole) on one axis: 0 across, 1 down."""
        focus = self.focus[axis] if self.focus else None
        if not self.heads:
            return focus, None
        low, high = self.heads[axis], self.heads[axis + 2]
        room = (high - low) * HEAD_ROOM
        return focus, (max(low - room, 0.0), min(high + room, 1.0))


def _fraction(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if 0.0 <= float(value) <= 1.0 else None


def marks_from(meta: object) -> Marks | None:
    """The marks stored with a picture, or None when it has none worth using."""
    if not isinstance(meta, dict):
        return None
    focus: tuple[float, float] | None = None
    heads: tuple[float, float, float, float] | None = None
    raw = meta.get("focus")
    if isinstance(raw, (list, tuple)) and len(raw) == 2:
        across, down = _fraction(raw[0]), _fraction(raw[1])
        if across is not None and down is not None:
            focus = (across, down)
    raw = meta.get("heads")
    if isinstance(raw, (list, tuple)) and len(raw) == 4:
        box = [_fraction(value) for value in raw]
        if all(value is not None for value in box):
            left, top, right, bottom = (float(value or 0.0) for value in box)
            if right > left and bottom > top:
                heads = (left, top, right, bottom)
    if focus is None and heads is None:
        return None
    return Marks(focus=focus, heads=heads)


def window(keep: float, centre: float = 0.5, whole: tuple[float, float] | None = None) -> float:
    """Where a window `keep` long starts on a side of length 1.

    Centred on `centre`, then moved as far as it must be to hold `whole`
    inside it. Where `whole` is longer than the window nothing can hold it,
    and the window is centred on it instead: the middle of a face rather
    than its forehead.
    """
    keep = min(max(keep, 0.0), 1.0)
    start = centre - keep / 2
    if whole is not None:
        low, high = whole
        if high - low <= keep:
            start = max(min(start, low), high - keep)
        else:
            start = (low + high) / 2 - keep / 2
    return min(max(start, 0.0), 1.0 - keep)


def position(marks: Marks | None, ratio: float, box_width: float, box_height: float) -> str:
    """CSS `object-position` for a picture of `ratio` covering a box.

    `ratio` is the picture's height over its width. Empty when there is
    nothing to say, which leaves the browser's own centred crop.
    """
    if marks is None or ratio <= 0 or box_width <= 0 or box_height <= 0:
        return ""
    box = box_height / box_width
    across, down = 50.0, 50.0
    if ratio > box:
        # Taller than the box: the width fits and a band of the height shows.
        keep = box / ratio
        focus, whole = marks.along(1)
        if keep < 1:
            down = 100 * window(keep, 0.5 if focus is None else focus, whole) / (1 - keep)
    elif ratio < box:
        keep = ratio / box
        focus, whole = marks.along(0)
        if keep < 1:
            across = 100 * window(keep, 0.5 if focus is None else focus, whole) / (1 - keep)
    return f"object-position:{across:.0f}% {down:.0f}%"
