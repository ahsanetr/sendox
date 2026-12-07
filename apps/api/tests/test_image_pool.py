"""Which pictures an email is offered, and in what order.

The pool knows a lot about each picture and nothing about the email. Ordered
by source and then width — which is what `assets.usable` returns — a brief
about bed linen was offered the widest photograph the brand owned whatever it
was of, and the design agent chose from a list the relevant pictures might not
be on at all.

So the questions here are about order, not about measurement: does a picture
of the product this email shows beat a bigger picture of something else, does
the brief's own language decide, and is the same photograph twice still one
offer. Measurement is `test_assets.py`.

Nothing is brand-specific. The fixtures are rows, not a brand.
"""

from typing import Any

from sendox_api.models import BrandAsset
from sendox_api.services import image_pool


def _picture(
    name: str,
    *,
    width: int = 1200,
    height: int = 800,
    source: str = "page",
    product_id: str | None = None,
    subject: str | None = None,
    mood: str | None = None,
    phash: str = "",
    shot: str | None = None,
    pinned: bool = False,
    safe: str = "bottom",
    url: str = "",
) -> BrandAsset:
    meta: dict[str, Any] = {}
    if shot:
        meta["shot"] = shot
    if pinned:
        meta["pinned"] = True
    orientation = "landscape" if width > height else ("square" if width == height else "portrait")
    return BrandAsset(
        url=url or f"https://cdn.example/{name}.jpg",
        name=name,
        source=source,
        product_id=product_id,
        sha256=name,
        phash=phash or f"{abs(hash(name)) % (16**16):016x}",
        width=width,
        height=height,
        orientation=orientation,
        subject=subject,
        mood=mood,
        safe_text_area=safe,
        meta=meta,
    )


# --------------------------------------------------------- about this email


def test_a_picture_of_the_product_this_email_shows_leads() -> None:
    """The strongest signal there is: it is a photograph of the thing being
    sold. It used to lose to any wider picture of anything."""
    pool = image_pool.rank(
        [
            _picture("A wide room", width=2400, subject="a bedroom", shot="scene"),
            _picture("Hvitt laken", width=900, product_id="555", shot="product"),
        ],
        product_ids=["555"],
    )

    assert pool.names[0] == "Hvitt laken"
    assert "of a product this email shows" in pool.reasons["Hvitt laken"]


def test_a_picture_named_after_the_product_counts_when_there_is_no_id() -> None:
    """A page image of a product carries its title and not its id."""
    pool = image_pool.rank(
        [_picture("A wide room", width=2400, shot="scene"), _picture("Ullteppe", width=800)],
        product_titles=["Ullteppe"],
    )

    assert pool.names[0] == "Ullteppe"


def test_the_brief_decides_between_pictures_of_nothing_in_particular() -> None:
    pool = image_pool.rank(
        [
            _picture("Towels folded", width=2000, subject="folded towels in a bathroom"),
            _picture("Bed linen", width=1000, subject="white bed linen on a bed"),
        ],
        focus="an email about our bed linen",
    )

    assert pool.names[0] == "Bed linen", "the wider, unrelated picture won"


def test_the_brief_is_matched_in_the_brands_own_language() -> None:
    """The same locale-aware scoring the catalogue is ranked with.

    The discriminating case is not a Norwegian word matching a Norwegian
    caption — that works by accident — but a Norwegian *function* word doing
    it. Against an English stopword list "salget" and "på" are content words,
    so a picture captioned "salget starter i dag" matches a brief about sheets
    as well as the sheets do, and the sheets lose on arrival order.
    """
    pictures = [
        _picture("Kampanje", width=1200, subject="salget starter i dag"),
        _picture("Laken", width=1200, subject="hvitt laken i bomull"),
    ]
    brief = "lag en e-post om salget på laken"

    assert image_pool.rank(pictures, focus=brief, language="nb").names[0] == "Laken"
    # The failure it replaces, kept as the contrast.
    assert image_pool.rank(pictures, focus=brief, language="en").names[0] == "Kampanje"


def test_a_picture_matching_nothing_is_still_offered() -> None:
    """An email with no photograph is worse than one with a loosely relevant
    photograph, so relevance ranks and never filters."""
    pool = image_pool.rank([_picture("Something else")], focus="bed linen")

    assert pool.names == ["Something else"]


# ------------------------------------------------- usable, as the tie-break


def test_what_the_brand_pinned_leads_when_nothing_is_more_relevant() -> None:
    pool = image_pool.rank(
        [_picture("Ordinary", width=2000), _picture("Chosen", width=800, pinned=True)]
    )

    assert pool.names[0] == "Chosen"
    assert "chosen by the brand" in pool.reasons["Chosen"]


def test_a_described_scene_beats_a_picture_nobody_has_looked_at() -> None:
    """A design can place a described picture on purpose. An undescribed page
    image is a guess, and the guess is wrong for every sale banner."""
    pool = image_pool.rank(
        [_picture("Unknown", width=2000), _picture("A bedroom", width=1200, subject="a bedroom")]
    )

    assert pool.names[0] == "A bedroom"


def test_a_graphic_is_offered_last_because_it_carries_its_own_lettering() -> None:
    pool = image_pool.rank(
        [
            _picture("Sale banner", width=2000, subject="20% off in red type", shot="graphic"),
            _picture("A bedroom", width=1000, subject="a bedroom", shot="scene"),
        ]
    )

    assert pool.names == ["A bedroom", "Sale banner"]


def test_a_very_tall_picture_is_penalised_rather_than_hidden() -> None:
    """A hero built on a 2:5 packshot is a long way to scroll, but it is still
    a picture of the product."""
    tall = _picture("Pillowcase", width=600, height=1600, subject="a pillowcase")
    wide = _picture("A bedroom", width=1200, height=800, subject="a bedroom")

    assert image_pool.rank([tall, wide]).names == ["A bedroom", "Pillowcase"]


# ------------------------------------------------------------ one offer each


def test_the_same_photograph_twice_is_one_offer() -> None:
    """A CDN serving the same picture at two sizes is two rows with one
    perceptual hash between them, and offering both spends two of the few
    slots a prompt has on one picture."""
    big = _picture("Bedroom large", width=2000, phash="ffff0000ffff0000")
    small = _picture("Bedroom small", width=800, phash="ffff0000ffff0001")

    pool = image_pool.rank([big, small])

    assert pool.names == ["Bedroom large"], "the smaller copy was offered too"
    assert len(pool.duplicates) == 1
    assert "Bedroom large" in pool.duplicates[0]


def test_two_different_pictures_of_one_room_are_both_offered() -> None:
    pool = image_pool.rank(
        [
            _picture("Bedroom one", phash="ffff0000ffff0000"),
            _picture("Bedroom two", phash="00ff00ff00ff00ff"),
        ]
    )

    assert len(pool.names) == 2


def test_one_product_cannot_crowd_out_the_catalogue() -> None:
    """Six angles on one duvet cover is six slots spent on one product."""
    pool = image_pool.rank(
        [_picture(f"Duvet {n}", product_id="1", subject=f"angle {n}") for n in range(6)]
        + [_picture("A bedroom", subject="a bedroom", shot="scene")],
        per_product=2,
    )

    assert len([name for name in pool.names if name.startswith("Duvet")]) == 2
    assert "A bedroom" in pool.names


def test_only_so_many_are_offered_and_the_rest_are_counted() -> None:
    pool = image_pool.rank([_picture(f"Picture {n}") for n in range(20)], limit=5)

    assert len(pool.names) == 5
    assert pool.not_offered == 15


# ---------------------------------------------------------------- the record


def test_the_best_ranked_picture_of_a_name_is_the_one_used() -> None:
    """Two pictures of one product are both called after it, and a dict
    comprehension over the pool keeps the last, which is the worst."""
    pool = image_pool.rank(
        [
            _picture("Laken", width=600, phash="0f0f0f0f0f0f0f0f", url="https://cdn/small.jpg"),
            _picture(
                "Laken",
                width=1800,
                subject="white sheets",
                phash="f0f0f0f0f0f0f0f0",
                url="https://cdn/large.jpg",
            ),
        ]
    )

    assert pool.by_name()["Laken"] == "https://cdn/large.jpg"
    assert pool.images[0].asset.width == 1800


def test_every_offer_says_why_it_is_where_it_is() -> None:
    """When an email uses the wrong photograph the question is whether the
    pool offered the right one, and a score with no reasons cannot answer."""
    pool = image_pool.rank(
        [_picture("Laken", product_id="7", subject="white sheets", pinned=True)],
        product_ids=["7"],
        focus="bed linen",
    )

    reasons = pool.reasons["Laken"]

    assert reasons[0] == "of a product this email shows"
    assert "chosen by the brand" in reasons


def test_whether_there_is_anything_to_build_a_hero_on_is_answerable() -> None:
    """Which decides whether an email with no photograph is a failure or the
    only honest option."""
    nothing = image_pool.rank([_picture("Packshot", width=500, height=500)])
    something = image_pool.rank([_picture("A bedroom", width=1600, subject="a bedroom")])

    assert image_pool.heroes(nothing) == []
    assert [item.name for item in image_pool.heroes(something)] == ["A bedroom"]


def test_an_empty_pool_is_an_empty_pool_rather_than_an_error() -> None:
    pool = image_pool.rank([], focus="anything")

    assert pool.names == []
    assert pool.rows == []
    assert pool.by_name() == {}
    assert image_pool.describe(pool)["offered"] == []
