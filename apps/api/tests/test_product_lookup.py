"""Finding the products a brief is about, without a shop to ask.

The network half is two public Shopify endpoints and is checked against a real
store by hand; what is pinned here are the judgements around it — what in a
brief is worth searching for, which product is the closer match, and what a
reduced price is recorded as.
"""

from types import SimpleNamespace

from sendox_api.services import product_lookup, public_brand

SHOP = "https://shop.example"


def _product(title: str, kind: str = "", tags: list[str] | None = None) -> SimpleNamespace:
    return SimpleNamespace(title=title, product_type=kind, tags=tags or [])


# ------------------------------------------------------- what to search for


def test_the_instruction_is_not_what_the_brief_is_about() -> None:
    """Searching a shop for "create an email" finds a product with an email in it."""
    goal = "create an email for the current sale at the shadow  stix vault"

    assert product_lookup.subject_of(goal) == "shadow stix vault"


def test_a_link_in_the_brief_is_not_searched_for_as_words() -> None:
    goal = f"promote {SHOP}/products/neutral-swipe-shadow-stix-set this weekend"

    assert product_lookup.subject_of(goal) == ""
    assert product_lookup.handles_in(goal, SHOP) == ["neutral-swipe-shadow-stix-set"]


def test_a_link_to_someone_elses_shop_is_not_followed() -> None:
    goal = "something like https://rival.example/products/their-palette please"

    assert product_lookup.handles_in(goal, SHOP) == []


def test_www_is_the_same_shop() -> None:
    goal = "feature https://www.shop.example/products/parka"

    assert product_lookup.handles_in(goal, SHOP) == ["parka"]


# ------------------------------------------------------- which is closest


def test_a_product_can_match_by_what_it_is_rather_than_what_it_is_called() -> None:
    """ColourPop's set is titled "Neutral Swipe"; its type is "Shadow Stix"."""
    goal = "sale on the shadow stix vault"
    products = [
        _product("Aquaphor Lip Repair", "Lip care"),
        _product("Neutral Swipe", "Shadow Stix", ["category:Set", "Eyeshadow"]),
        _product("Brow Boss Pencil", "Brows"),
    ]

    assert product_lookup.most_relevant(products, goal, 1)[0].title == "Neutral Swipe"  # type: ignore[arg-type]


def test_products_that_match_nothing_keep_their_order() -> None:
    """Every caller showed them alphabetically before; that must not shuffle."""
    products = [_product("Alpha"), _product("Beta"), _product("Gamma")]

    chosen = product_lookup.most_relevant(products, "an email about our returns policy", 3)  # type: ignore[arg-type]

    assert [p.title for p in chosen] == ["Alpha", "Beta", "Gamma"]


def test_a_title_match_outranks_a_tag_match() -> None:
    goal = "launch email for the ridgeline parka"

    assert product_lookup.score(goal, "Ridgeline Parka") > product_lookup.score(
        goal, "Field Beanie", "Hats", ["goes-with:ridgeline", "goes-with:parka"]
    )


# ------------------------------------------------------------- sale prices


def test_a_reduced_price_is_recorded_with_what_it_was() -> None:
    """Without this "the sale on X" can never be written truthfully."""
    item = {"variants": [{"price": "77.00", "compare_at_price": "90.00"}]}

    assert public_brand.sale_note(item) == "On sale: 77.00 (was 90.00, 14% off)."
    assert product_lookup.on_sale(item) is True


def test_a_product_at_full_price_claims_no_sale() -> None:
    for variant in (
        {"price": "12.00", "compare_at_price": None},
        {"price": "12.00", "compare_at_price": "0.00"},
        {"price": "12.00", "compare_at_price": "12.00"},
        {"price": "12.00", "compare_at_price": ""},
    ):
        item = {"variants": [variant]}
        assert public_brand.sale_note(item) == ""
        assert product_lookup.on_sale(item) is False


def test_the_sale_is_the_first_thing_in_the_description() -> None:
    """The writer is shown the start of a description, and the checker reads all of it."""
    item = {
        "body_html": "<p>Six creamy shadow sticks in everyday neutrals.</p>",
        "variants": [{"price": "77.00", "compare_at_price": "90.00"}],
    }

    assert public_brand._description(item) == (
        "On sale: 77.00 (was 90.00, 14% off). Six creamy shadow sticks in everyday neutrals."
    )


# ------------------------------------------------ what the shop's search says


def test_a_search_result_is_enough_to_store_a_product() -> None:
    """No second request per product: a shop refused all five of them."""
    hit = {
        "id": 7001,
        "title": "Neutral Swipe",
        "handle": "neutral-swipe-shadow-stix-set",
        "body": "<p>Six shadow sticks.</p>",
        "type": "Shadow Stix",
        "vendor": "ColourPop",
        "tags": ["category:Set"],
        "price": "77.00",
        "compare_at_price_max": "90.00",
        "featured_image": {"url": "//shop.example/cdn/neutral-swipe.jpg"},
    }
    item = product_lookup.from_search_hit(hit)

    assert item is not None
    assert item["product_type"] == "Shadow Stix"
    assert item["images"] == [{"src": "//shop.example/cdn/neutral-swipe.jpg"}]
    assert product_lookup.on_sale(item) is True
    assert public_brand.sale_note(item) == "On sale: 77.00 (was 90.00, 14% off)."


def test_a_search_result_at_full_price_is_not_a_sale() -> None:
    """The search reports "0.00" for a product that was never reduced."""
    item = product_lookup.from_search_hit(
        {"id": 1, "title": "Flareon", "price": "12.00", "compare_at_price_max": "0.00"}
    )

    assert item is not None
    assert product_lookup.on_sale(item) is False


def test_something_that_is_not_a_product_is_ignored() -> None:
    assert product_lookup.from_search_hit({"title": "No id"}) is None
    assert product_lookup.from_search_hit("nonsense") is None


# ------------------------------------------------- briefs in another language


def test_a_norwegian_brief_is_stripped_to_what_it_names() -> None:
    """The failure this fixes. The stopword list was English, so every word of
    "lag en e-post for salget på laken" survived and the shop was searched for
    "lag en post salget laken" — in which "laken", the only word that says
    which product, counted no more than "lag"."""
    goal = "lag en e-post for salget på laken"

    assert product_lookup.subject_of(goal, "nb") == "laken"


def test_a_norwegian_brief_finds_the_product_it_names() -> None:
    products = [
        _product("Dynetrekk i lin", "Sengetøy"),
        _product("Hvitt laken i bomull", "Laken"),
        _product("Pute i dun", "Puter"),
    ]

    chosen = product_lookup.most_relevant(products, "salget på laken", 1, "nb")  # type: ignore[arg-type]

    assert chosen[0].title == "Hvitt laken i bomull"


def test_a_norwegian_brief_is_recognised_as_being_about_a_price_cut() -> None:
    """A brief saying `salget på laken` is saying "the sale on sheets", and the
    reduced sheets are what it means — which is the whole reason this flag
    exists."""
    assert product_lookup.sale_words("nb").search("salget på laken")
    assert product_lookup.sale_words("nb").search("40 % rabatt denne helgen")
    assert not product_lookup.sale_words("nb").search("nye farger i sengetøy")


def test_a_word_is_not_cut_at_its_first_non_ascii_letter() -> None:
    """`[a-z0-9]+` split "sengetøy" into "senget" and "y", so a Norwegian
    brief could not match a Norwegian product title even when both said the
    same word."""
    assert product_lookup._words("Sengetøy og laken") == ["sengetøy", "og", "laken"]
    assert product_lookup.score("nytt sengetøy", "Sengetøy i bomull", language="nb") > 0


def test_an_unknown_language_strips_every_languages_function_words() -> None:
    """A brief arrives before a crawl has read the locale. Over-stripping
    loses a function word; under-stripping searches the shop for "e-post"."""
    assert product_lookup.subject_of("lag en e-post for salget på laken") == "laken"
    assert (
        product_lookup.subject_of("create an email for the current sale at the shadow stix vault")
        == "shadow stix vault"
    )


def test_the_language_changes_what_counts_as_noise() -> None:
    """Proof that the locale is driving this rather than one big list: "spara"
    is Swedish for "save" and is noise in a Swedish brief, while an English
    brief about a product called Spara must keep the word."""
    assert "spara" not in product_lookup.subject_of("skapa en kampanj, spara 200 kr", "sv")
    assert "spara" in product_lookup.subject_of("launch email for the Spara shelf", "en")
