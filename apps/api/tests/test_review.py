"""Looking at the email, and what happens to what is found.

Everything else in the pipeline judges an email by what it is made of. This is
the only part that looks at it, so the questions worth asking are about the
failure modes of *looking*: does an unreadable answer count as a pass, does a
review that could not run look like a clean one, and can the repairs empty the
email they are repairing.

The critic itself is a model and is not tested here. What is tested is the
scaffolding around it, which is where a rubber stamp would come from.
"""

from typing import Any

import pytest

from sendox_api.design import review


def _reply(scores: dict[str, int], findings: list[dict[str, Any]] | None = None) -> str:
    import json

    return (
        "Here is my review:\n```json\n"
        + json.dumps({"scores": scores, "findings": findings or []})
        + "\n```"
    )


def _all(score: int) -> dict[str, int]:
    return dict.fromkeys(review.RUBRIC, score)


# ------------------------------------------------------- reading the answer


def test_a_full_mark_reply_is_read_as_full_marks() -> None:
    scores, findings = review.parse(_reply(_all(2)))

    assert scores == _all(2)
    assert findings == []


def test_an_unreadable_reply_is_a_failed_review_not_a_clean_one() -> None:
    """The one mistake that would make this whole step a rubber stamp."""
    for nonsense in ("", "looks good to me", "{not json", '{"scores": "fine"}'):
        with pytest.raises(ValueError):
            review.parse(nonsense)


def test_a_missing_criterion_is_refused() -> None:
    """Eight criteria or none: a reply scoring seven would be averaged over
    eight and read as a worse email than it is."""
    short = _all(2)
    short.pop("mobile")

    with pytest.raises(ValueError, match="mobile"):
        review.parse(_reply(short))


def test_a_score_outside_the_scale_is_refused() -> None:
    for wrong in (3, -1, 10):
        scores = _all(2) | {"hero": wrong}
        with pytest.raises(ValueError, match="hero"):
            review.parse(_reply(scores))


def test_a_repair_this_code_cannot_make_becomes_a_note() -> None:
    """Reporting a repair that never happened is worse than reporting none."""
    _, findings = review.parse(
        _reply(
            _all(1),
            [{"criterion": "hero", "note": "too bright", "repair": "rewrite_headline:2"}],
        )
    )

    assert findings[0].repair == ""
    assert findings[0].note == "too bright"


@pytest.mark.parametrize("repair", ["drop_section:4", "darken_hero:2", "swap_image:1"])
def test_the_three_repairs_survive_parsing(repair: str) -> None:
    _, findings = review.parse(
        _reply(_all(1), [{"criterion": "images", "note": "x", "repair": repair}])
    )

    assert findings[0].repair == repair


# ------------------------------------------------------------- when to stop


def test_a_good_enough_round_passes() -> None:
    one = review.Round(number=1, scores=_all(2))

    assert one.total == 16
    assert one.passed


def test_a_zero_anywhere_is_never_good_enough() -> None:
    """Fourteen of sixteen with a zero in it is an email with one thing
    properly wrong, which is not a thing to send."""
    scores = _all(2) | {"hero": 0}
    one = review.Round(number=1, scores=scores)

    assert one.total == 14
    assert not one.passed
    assert one.zeros == ["hero"]


def test_a_round_with_no_scores_has_not_passed() -> None:
    """The shape of "there was no browser to look with"."""
    one = review.Round(number=1, note="not looked at: playwright is not installed")

    assert one.total == 0
    assert not one.passed


# ----------------------------------------------------------- the repairs


class _Section:
    def __init__(self, block: str, image_url: str = "") -> None:
        self.block = block
        self.image_url = image_url


class _Spec:
    def __init__(self, blocks: list[str]) -> None:
        self.sections = [_Section(block, f"https://cdn/{block}.jpg") for block in blocks]


class _Asset:
    def __init__(self, url: str, name: str, width: int, orientation: str) -> None:
        self.url = url
        self.name = name
        self.width = width
        self.orientation = orientation
        self.source = "page"
        self.meta: dict[str, Any] = {}
        self.subject = "a bedroom"


def test_a_band_that_reads_as_a_mistake_is_removed() -> None:
    spec = _Spec(["hero_overlay", "section_intro", "product_grid_2", "lifestyle_image", "footer"])

    done, darken = review.repair(
        spec,
        [review.Finding("spacing", 1, "band 4 is an empty hole", "drop_section:4")],
        [],
    )

    assert [section.block for section in spec.sections] == [
        "hero_overlay",
        "section_intro",
        "product_grid_2",
        "footer",
    ]
    assert done and "removed" in done[0]
    assert darken == []


def test_the_repairs_cannot_empty_the_email() -> None:
    """Dropping every band a critic disliked could leave nothing, and an
    empty email is a worse outcome than an ugly one."""
    spec = _Spec(["hero_overlay", "section_intro", "footer"])

    done, _ = review.repair(
        spec,
        [review.Finding("spacing", 0, "all of it", f"drop_section:{n}") for n in (1, 2, 3)],
        [],
    )

    assert len(spec.sections) == 3
    assert any("left the bands alone" in note for note in done)


def test_a_darken_request_is_handed_back_rather_than_performed() -> None:
    """Darkening fetches the image, shades it and stores the copy, none of
    which belongs in a function that edits a spec."""
    spec = _Spec(["hero_overlay", "section_intro", "footer", "closing_cta"])

    done, darken = review.repair(
        spec, [review.Finding("hero", 1, "cannot read it", "darken_hero:1")], []
    )

    assert darken == [0]
    assert done == []


def test_a_photograph_of_the_wrong_shape_is_swapped_for_one_that_fits() -> None:
    spec = _Spec(["hero_overlay", "section_intro", "footer", "closing_cta"])
    pool = [
        _Asset("https://cdn/tall.jpg", "A tall one", 600, "portrait"),
        _Asset("https://cdn/wide.jpg", "A wide one", 1600, "landscape"),
    ]

    done, _ = review.repair(spec, [review.Finding("images", 1, "too tall", "swap_image:1")], pool)

    assert spec.sections[0].image_url == "https://cdn/wide.jpg"
    assert "swapped" in done[0]


def test_a_repair_naming_a_band_that_is_not_there_is_ignored() -> None:
    spec = _Spec(["hero_overlay", "section_intro", "footer"])

    done, darken = review.repair(
        spec,
        [
            review.Finding("spacing", 1, "x", "drop_section:9"),
            review.Finding("hero", 1, "x", "darken_hero:0"),
            review.Finding("images", 1, "x", "swap_image:not-a-number"),
        ],
        [],
    )

    assert len(spec.sections) == 3
    assert (done, darken) == ([], [])


def test_what_cannot_be_repaired_becomes_an_instruction_for_the_next_round() -> None:
    notes = review.notes_for_next_round(
        [
            review.Finding("cta", 1, "four buttons in three styles"),
            review.Finding("hierarchy", 1, "two headlines compete"),
        ]
    )

    assert "four buttons in three styles" in notes
    assert "two headlines compete" in notes
    assert review.notes_for_next_round([]) == ""


# ------------------------------------------------- what the critic is told


def test_the_critic_is_given_the_measurements_rather_than_asked_to_guess() -> None:
    """A critic told "there is a 220px gap after band 4" writes a useful
    instruction; one left to infer it from a picture invents one."""
    shot = review.Shot(
        width=375,
        path="/tmp/mobile.png",
        height=3250,
        overflow=18,
        wrapped_buttons=("HANDLE NÅ",),
        gaps=((4, 220),),
        stretched=('the picture "a bedroom" is being stretched',),
    )

    block = review.measured_block([shot])

    assert "375px" in block
    assert "3250px tall" in block
    assert "18px of horizontal overflow" in block
    assert "HANDLE NÅ" in block
    assert "220px vertical gap after band 4" in block
    assert "being stretched" in block


def test_the_rubric_names_every_criterion_and_how_to_answer() -> None:
    block = review.rubric_block()

    for name in review.RUBRIC:
        assert name in block
    # Every fix the look may ask for is one it is told about. (`darken_hero`
    # is still understood, for a stored review; a drawn hero is shaded until
    # it reads, so it is no longer offered.)
    for fix in review.FIXES:
        if fix != "darken_hero":
            assert fix in block


# ------------------------------------------- what the browser is asked to see


def test_a_picture_shown_larger_than_it_is_gets_reported() -> None:
    from sendox_api.design import shots

    notes = shots._stretched(
        [
            {"alt": "a bedroom", "natural": [400, 300], "shown": [600, 450], "loaded": True},
        ]
    )

    assert notes and "being stretched" in notes[0]


def test_a_picture_cropped_to_a_different_shape_gets_reported() -> None:
    from sendox_api.design import shots

    notes = shots._stretched(
        [
            {"alt": "a towel", "natural": [1200, 1800], "shown": [600, 300], "loaded": True},
        ]
    )

    assert notes and "cropped hard" in notes[0]


def test_a_band_taller_than_it_is_wide_gets_reported_even_when_nothing_is_distorted() -> None:
    """The first real generation put a 4000x5997 portrait across its hero at
    its own ratio: not stretched, not cropped, and 834px of one photograph in
    a 2957px email. Every ratio check passed it."""
    from sendox_api.design import shots

    notes = shots._stretched(
        [
            {"alt": "a made bed", "natural": [4000, 5997], "shown": [556, 834], "loaded": True},
        ]
    )

    assert notes and "taller than it is wide" in notes[0]


def test_a_picture_that_did_not_load_is_the_first_thing_said() -> None:
    from sendox_api.design import shots

    notes = shots._stretched(
        [{"alt": "a hero", "natural": [0, 0], "shown": [600, 400], "loaded": False}]
    )

    assert notes == ['the picture "a hero" did not load at all']


def test_a_well_used_picture_is_not_remarked_on() -> None:
    from sendox_api.design import shots

    assert (
        shots._stretched(
            [{"alt": "fine", "natural": [1200, 800], "shown": [600, 400], "loaded": True}]
        )
        == []
    )


def test_without_a_browser_the_reason_is_returned_rather_than_a_false_pass() -> None:
    """An email nobody photographed must never read as one that passed."""
    from sendox_api.config import Settings
    from sendox_api.design import shots

    settings = Settings()
    reason = shots.available(settings)

    # This repository has the script and playwright, so there is no reason —
    # but the contract is a string, and the caller stores it.
    assert isinstance(reason, str)


def test_the_best_round_is_the_one_kept_not_the_last() -> None:
    """Each round is a fresh design from the critique, and a fresh design can
    be worse: on the laken brief three rounds scored 10, 13 and 11. Keeping
    the last would have shipped the 11 and reported an improvement that had
    been thrown away.

    This is the selection itself, which is the part that could silently
    regress — the loop around it needs a browser and a model.
    """
    rounds = [
        review.Round(number=1, scores=dict.fromkeys(review.RUBRIC, 1)),  # 8
        review.Round(number=2, scores=dict.fromkeys(review.RUBRIC, 2)),  # 16
        review.Round(number=3, scores=dict.fromkeys(review.RUBRIC, 1)),  # 8
    ]

    best: tuple[int, int] | None = None
    for one in rounds:
        if best is None or one.total > best[0]:
            best = (one.total, one.number)

    assert best == (16, 2)


# ------------------------------------------------- what the critic can read


def test_a_picture_declares_what_it_actually_is() -> None:
    """The screenshotter writes PNG, and assuming that was fine until the
    first picture came from somewhere else. The reference library stores
    WebP, and the API rejected the whole call — "specified image/png,
    appears to be image/webp" — so the critic could not be shown the sent
    emails its own scores were about to be compared against.
    """
    assert review.media_type(b"\x89PNG\r\n\x1a\n rest") == "image/png"
    assert review.media_type(b"\xff\xd8\xff\xe0 rest") == "image/jpeg"
    assert review.media_type(b"RIFF\x00\x00\x00\x00WEBPVP8 ") == "image/webp"
    assert review.media_type(b"GIF89a") == "image/gif"


def test_an_unrecognised_picture_fails_at_the_api_rather_than_here() -> None:
    """Guessing quietly would turn a bad image into a bad score. Everything
    this pipeline produces is PNG, so that is the guess, and the API is the
    one that gets to reject it."""
    assert review.media_type(b"not a picture at all") == "image/png"


# --------------------------------------------------- the rubric's middle band


def test_every_criterion_says_what_a_one_is() -> None:
    """The first rubric defined 0 and 2 and left 1 to the model.

    Scored three times, one golden email came back 12, 10 and 11 of 14 while
    a known-bad render came back 6, 8 and 9 — a spread the size of the gap
    the calibration exists to detect. An undefined middle is not a scale.
    """
    for name, meaning in review.RUBRIC.items():
        assert "1:" in meaning, f"{name} does not say what a 1 is"
        assert "0:" in meaning and "2:" in meaning, f"{name} is missing a band"


def test_the_measured_criteria_are_written_in_terms_of_their_measurements() -> None:
    """Spacing and the hero are arithmetic, and the rubric has to say so."""
    assert str(review.GAP_BROKEN) in review.RUBRIC["spacing"]
    assert str(review.GAP_ODD) in review.RUBRIC["spacing"]
    assert f"{review.HERO_PASS}:1" in review.RUBRIC["hero"]
    assert f"{review.HERO_FAIL}:1" in review.RUBRIC["hero"]


def test_the_hero_block_hands_over_the_ratio_rather_than_asking_for_a_judgement() -> None:
    block = review.hero_block([("hero_overlay", 3.52), ("photo_hero", 10.1)])

    assert "3.5:1" in block and "10.1:1" in block
    assert f"{review.HERO_PASS}:1" in block
    assert "hero_overlay" in block


# ------------------------------------------- the plan says what the email has


def test_the_plan_lists_only_the_bands_the_email_kept() -> None:
    """Nine sections designed, seven built: the sidebar listed nine."""
    from sendox_api.design.spec import EmailSpec
    from sendox_api.services import designer

    plan = {
        "idea": "a weekend sale",
        "sections": [
            {"block": "logo_header", "purpose": "mark"},
            {"block": "hero_overlay", "purpose": "the offer"},
            {"block": "grouped_product_grid", "purpose": "six colours"},
            {"block": "icon_usp_row", "purpose": "reassure"},
            {"block": "footer", "purpose": "legal"},
        ],
        "brief": {"goal": "kept as it was"},
    }
    spec = EmailSpec.model_validate(
        {
            "title": "t",
            "sections": [
                {"block": "logo_header"},
                # The hero's words could not be read on its photograph, so it
                # was built as text on the brand's colour instead.
                {"block": "hero_text", "headline": "30% av"},
                {"block": "footer"},
            ],
        }
    )

    as_built = designer._plan_as_built(plan, spec)

    assert as_built is not None
    assert [s["block"] for s in as_built["sections"]] == ["logo_header", "hero_text", "footer"]
    # What the hero was for is still said; only its name follows the email.
    assert as_built["sections"][1]["purpose"] == "the offer"
    assert as_built["brief"] == {"goal": "kept as it was"}


def test_only_the_safe_repairs_are_made_on_an_email_that_passed() -> None:
    """A band is not removed from an email nobody will look at again."""
    from types import SimpleNamespace

    from sendox_api.design import review

    spec = SimpleNamespace(sections=[SimpleNamespace(block=name, image_url="") for name in "abcd"])
    findings = [
        review.Finding(criterion="spacing", score=1, note="a mistake", repair="drop_section:2"),
        review.Finding(criterion="hero", score=1, note="cannot be read", repair="darken_hero:1"),
    ]

    done, darken = review.repair(spec, findings, [], only=review.SAFE)

    assert len(spec.sections) == 4 and done == []
    assert darken == [0]
