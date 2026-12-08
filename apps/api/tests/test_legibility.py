"""Whether the words on a photograph can be read, as arithmetic.

This was a question the design critic was being asked for an opinion on, and
it was lenient about it: the first production laken email set white type over
a pale cream wall with no scrim and scored 15 of 16, dropping one mark. A
reader with that email on a phone in daylight does not experience a 1.

Contrast is a WCAG ratio between two luminances. It is computed, and what
happens when it fails is a fixed order — move the words, darken behind them,
report — so these tests are about the arithmetic and the order, not about
taste.
"""

import pytest

from sendox_api.design import legibility


class _Picture:
    """A measured photograph, as the pool stores one."""

    def __init__(self, top: float, middle: float, bottom: float) -> None:
        self.luminance_top = top
        self.luminance_middle = middle
        self.luminance_bottom = bottom
        self.luminance = (top + middle + bottom) / 3


# ------------------------------------------------------------ the arithmetic


@pytest.mark.parametrize(
    "colour,expected",
    [("#ffffff", 1.0), ("#000000", 0.0), ("#fff", 1.0), ("not a colour", 1.0)],
)
def test_a_colour_becomes_a_luminance(colour: str, expected: float) -> None:
    """An unreadable colour is read as white: it is what the block sets by
    default and the harder case to clear, so a mistake here fails safe."""
    assert round(legibility.luminance_of(colour), 3) == expected


def test_white_type_on_a_pale_photograph_fails() -> None:
    """The case that shipped. A cream wall is around 0.75 luminance, and
    white on it is about 1.3:1 — nowhere near the 4.5:1 bar."""
    pale = _Picture(top=0.75, middle=0.7, bottom=0.72)

    found = legibility.read(pale, "top", "#ffffff")

    assert found.contrast < 2
    assert not found.readable


def test_white_type_on_a_dark_photograph_passes() -> None:
    dark = _Picture(top=0.05, middle=0.1, bottom=0.08)

    found = legibility.read(dark, "top", "#ffffff")

    assert found.contrast > 10
    assert found.readable


def test_dark_type_on_a_pale_photograph_passes() -> None:
    """A brand whose hero type is near-black is reading the same picture the
    other way round, and the check has to be about the colour it sets rather
    than about the picture being bright."""
    pale = _Picture(top=0.8, middle=0.8, bottom=0.8)

    assert legibility.read(pale, "top", "#111111").readable


def test_the_measurement_is_of_the_third_the_words_sit_on() -> None:
    """Not of the whole picture, and not of its best third. The old rule
    asked "is this photograph bright?", which passed a bright picture with
    one dark corner and a headline nowhere near it."""
    mixed = _Picture(top=0.9, middle=0.5, bottom=0.03)

    assert not legibility.read(mixed, "top", "#ffffff").readable
    assert legibility.read(mixed, "bottom", "#ffffff").readable


def test_the_best_place_is_the_one_with_the_most_contrast() -> None:
    mixed = _Picture(top=0.9, middle=0.5, bottom=0.03)

    best = legibility.best_place(mixed, "#ffffff")

    assert best.area == "bottom"
    assert best.readable


def test_the_best_place_is_only_offered_where_the_block_can_honour_it() -> None:
    """`hero_overlay` renders the words at the top or at the bottom. The
    middle exists in the measurements and not in the block, and moving text
    somewhere it cannot go would be a repair that does nothing."""
    middle_is_darkest = _Picture(top=0.9, middle=0.02, bottom=0.85)

    assert legibility.best_place(middle_is_darkest, "#ffffff").area in ("top", "bottom")
    assert legibility.PLACES == ("top", "bottom")


def test_a_picture_with_no_dark_third_cannot_be_fixed_by_moving() -> None:
    """Which is the case that has to reach the scrim, and then the report."""
    uniformly_pale = _Picture(top=0.78, middle=0.8, bottom=0.79)

    assert not legibility.best_place(uniformly_pale, "#ffffff").readable


def test_the_bar_is_the_one_wcag_sets_for_ordinary_text() -> None:
    """The hero's body line is ordinary size and it is what fails first, so
    the large-text allowance of 3:1 would be the wrong bar to hold it to."""
    assert legibility.MIN_CONTRAST == 4.5


# ----------------------------------------------- finding the picture at all


class _Row:
    def __init__(self, url: str) -> None:
        self.url = url


def test_a_photograph_is_found_even_when_the_cdn_resized_it() -> None:
    """This is why the check never fired on the email that needed it. The
    design names a picture, the renderer resolves it, and the address that
    comes back carries a size and a version — `?width=600&v=177…` — while the
    pool stored the address it measured. Same photograph, different string,
    and an exact-match lookup returned nothing, so the hero was never checked.
    """
    from sendox_api.services import designer

    pool = [_Row("https://cdn.example/bed.jpg"), _Row("https://cdn.example/towel.jpg")]

    exact = designer._pool_asset(pool, "https://cdn.example/bed.jpg")
    resized = designer._pool_asset(pool, "https://cdn.example/bed.jpg?width=600&v=17759")

    assert exact is pool[0]
    assert resized is pool[0], "the resized variant is the same photograph"
    assert designer._pool_asset(pool, "https://cdn.example/other.jpg") is None
    assert designer._pool_asset(pool, "") is None


def test_a_photograph_nobody_measured_is_reported_rather_than_passed() -> None:
    """An unmeasured hero is exactly where the old rule passed silently: no
    asset, no opinion, no scrim, unreadable type."""
    from sendox_api.services import designer

    assert designer._pool_asset([], "https://cdn.example/unknown.jpg") is None
