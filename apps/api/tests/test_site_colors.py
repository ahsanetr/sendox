"""What a stylesheet says each colour is for.

Every case here is a pattern seen on more than one real theme, written as the
smallest stylesheet that shows it. None is a copy of a shop's CSS: the rules
are meant to hold for a theme nobody has read yet, and a test that passes only
because it contains one shop's variable names would not say whether they do.
"""

import json
from pathlib import Path

import pytest

from sendox_api.services import site_colors

FIXTURES = Path(__file__).parent / "fixtures"
SNAPSHOTS = Path(__file__).parent.parent / "var" / "brand-eval"


# ------------------------------------------------------------------ buttons


@pytest.mark.parametrize(
    "name",
    [
        "--button-background",
        "--btn-primary-bg",
        "--cta-button-background",
        "--color-button",
        "--button-fill",
    ],
)
def test_a_button_colour_is_read_from_however_the_theme_names_it(name: str) -> None:
    assert site_colors.read(f":root{{{name}: #283455;}}").button_bg == "#283455"


def test_a_button_colour_is_read_from_the_rules_when_nothing_names_it() -> None:
    css = ".btn{background-color:#3f0791;color:#fff} .btn--primary{background:#3f0791}"

    assert site_colors.read(css).button_bg == "#3f0791"


def test_a_variable_is_followed_to_its_value() -> None:
    css = ":root{--ink: 18, 18, 18; --brand: rgb(var(--ink));} button{background:var(--brand)}"

    assert site_colors.read(css).button_bg == "#121212"


def test_a_buttons_other_states_are_not_its_colour() -> None:
    css = """:root{--button-hover-background:#ff0000; --button-disabled-bg:#cccccc;
      --button-secondary-background:#00ff00; --button-background:#101820;}
      .btn:hover{background:#ff0000}"""

    assert site_colors.read(css).button_bg == "#101820"


def test_a_white_button_is_the_outlined_one() -> None:
    """Most themes have a filled button and an outlined one; the fill is the brand's."""
    css = ".btn{background:#ffffff} .btn{background:#ffffff} .btn-primary{background:#1a1a1a}"

    assert site_colors.read(css).button_bg == "#1a1a1a"


def test_a_buttons_text_must_be_readable_on_the_button() -> None:
    css = ":root{--button-background:#111111; --button-text:#222222;}"

    assert site_colors.read(css).button_text is None


def test_a_measurement_with_button_in_its_name_is_not_a_colour() -> None:
    css = ":root{--button-radius: 4px; --button-font-size: 14px; --button-padding: 12px 24px;}"

    assert site_colors.read(css).empty


# ---------------------------------------------- telling a brand from an app


def test_a_colour_the_stylesheet_uses_outweighs_one_it_only_declares() -> None:
    """The defence against an installed app's colours, which needs no list of apps.

    Both variables look like a button colour. The theme's is referenced from
    its rules; the widget's is referenced only by the widget.
    """
    css = (
        ":root{--widget-button-background:#0055ff; --button-background:#262626;}"
        + ".a{background:var(--button-background)}" * 6
    )

    assert site_colors.read(css).button_bg == "#262626"


def test_a_plain_accent_that_is_neutral_means_no_accent() -> None:
    """The theme says its accent is charcoal. A widget's blue is not a better answer."""
    css = ":root{--accent:#262626; --reviews-widget-accent:#0100fc;}"

    assert site_colors.read(css).accent is None


def test_a_muted_accent_is_still_the_brands_accent() -> None:
    """A sage green is nearly grey by the numbers, and is plainly the accent."""
    assert site_colors.read(":root{--color-accent:#9b9f87;}").accent == "#9b9f87"


@pytest.mark.parametrize(
    "declaration",
    [
        "--brand-star:#ff849e",  # a rating star, in the brand's palette
        "--accent-from:#0100fc",  # one end of a gradient
        "--accent-text:#ff0000",  # text set on the accent
        "--color-brand-ocean-blue:#004eba",  # a palette entry, not a role
    ],
)
def test_a_variable_is_named_for_its_last_word(declaration: str) -> None:
    assert site_colors.read(f":root{{{declaration};}}").accent is None


# --------------------------------------------------------------------- sale


def test_a_sale_colour_is_the_one_that_is_a_colour() -> None:
    """A black sale badge with white text is neither of them a sale colour."""
    css = ":root{--color-sale-bg:#000000; --color-sale-text:#fafafa; --on-sale-text:#f83a3a;}"

    assert site_colors.read(css).sale == "#f83a3a"


def test_a_stylesheet_that_says_nothing_yields_nothing() -> None:
    """None means "not said". It must never be a guess."""
    roles = site_colors.read("body{margin:0} .hero{background:url(x.jpg)} p{color:#333}")

    assert roles.empty
    assert roles.as_dict() == dict.fromkeys(site_colors.ROLES)
    assert roles.evidence == {}


def test_the_same_stylesheet_always_gives_the_same_answer() -> None:
    """Two colours with equal evidence must not swap between runs."""
    css = ":root{--button-background:#222222;} .btn{background:#111111} "

    assert len({site_colors.read(css).button_bg for _ in range(5)}) == 1


# ---------------------------------------------------- explicit beats general


def test_the_primary_buttons_own_rule_outranks_variables_about_buttons() -> None:
    """The bug: a shop whose stylesheet says its primary button is pink got black.

    Two variables with "button" in their names, each used a dozen times, do
    not outvote a rule that names the primary button. How often something is
    used only decides between things that are equally explicit.
    """
    css = (
        ":root{--cta-button-background:#000000; --menu-button-fill:#000000;}"
        + ".x{background:var(--cta-button-background)}" * 12
        + ".y{background:var(--menu-button-fill)}" * 12
        + ".btn[variant=primary]{background-color:#ff849e;color:#fff}"
    )
    roles = site_colors.read(css)

    assert roles.button_bg == "#ff849e"
    assert roles.evidence["button_bg"].source == ".btn[variant=primary]"
    assert roles.evidence["button_bg"].method == "rule"


def test_a_utility_frameworks_escaped_selector_is_the_same_button() -> None:
    """Tailwind writes the important form of `.btn` as `.\\!btn`."""
    css = ".\\!btn[variant=primary]{background-color:#ff849e!important;color:#fff!important}"

    assert site_colors.read(css).button_bg == "#ff849e"


def test_a_buttons_own_label_is_kept_even_when_it_is_hard_to_read() -> None:
    """White on pale pink is under the contrast line and is what the brand ships.

    The Guidelines screen flags it and offers a fix. Dropping it here would
    make that decision for the merchant without telling them.
    """
    roles = site_colors.read(".btn--primary{background:#ff849e;color:#ffffff}")

    assert (roles.button_bg, roles.button_text) == ("#ff849e", "#ffffff")


def test_a_buttons_border_is_not_its_fill() -> None:
    css = ":root{--btn-primary-border:#ff0000; --btn-primary-bg:#1a1a1a;}"

    assert site_colors.read(css).button_bg == "#1a1a1a"


def test_a_chosen_option_is_not_the_button() -> None:
    """A size picker's selected state is styled like a button and is not one."""
    assert site_colors.read(".btn-size.btn-size--selected{background:#212121}").button_bg is None


# ------------------------------------------------------- seasonal styling


def test_a_campaigns_styling_is_not_the_brands() -> None:
    """Guidelines read in December are still in use in March."""
    css = (
        "body.black-friday-sale footer.site-footer{background:#69181f}"
        ":root{--holiday-button-background:#c8102e; --christmas-accent:#0a7d3b;}"
    )

    assert site_colors.read(css).empty


def test_a_sale_price_colour_is_not_a_campaign() -> None:
    """`--on-sale-text` is how a reduced price always looks, all year."""
    assert site_colors.read(":root{--on-sale-text:#f83a3a;}").sale == "#f83a3a"


# ------------------------------------------------- the page's own colours


def test_text_and_background_are_read_from_the_page_itself() -> None:
    roles = site_colors.read("body{margin:0;color:#3f0791;background-color:#fdf6ee}")

    assert (roles.text, roles.background) == ("#3f0791", "#fdf6ee")
    assert roles.evidence["text"].source == "body"


@pytest.mark.parametrize(
    ("name", "role"),
    [
        ("--color-text", "text"),
        ("--text-color", "text"),
        ("--color-base-text", "text"),
        ("--color-foreground", "text"),
        ("--color-text-secondary", "muted"),
        ("--text-muted", "muted"),
        ("--color-heading", "heading"),
        ("--color-background", "background"),
        ("--color-background-secondary", "background_secondary"),
        ("--color-border", "border"),
    ],
)
def test_a_pages_colours_are_recognised_however_the_theme_orders_the_words(
    name: str, role: str
) -> None:
    assert site_colors._page_role(name) == role


@pytest.mark.parametrize(
    "name",
    ["--footer-text", "--button-text", "--header-background", "--badge-text", "--card-border"],
)
def test_one_parts_colour_is_not_the_pages(name: str) -> None:
    assert site_colors._page_role(name) is None


def test_one_headings_colour_in_one_form_is_not_the_pages_heading_colour() -> None:
    css = ".warranty-form #instructions h2{color:#283455} h1{color:#101010}"
    roles = site_colors.read(css)

    assert roles.heading == "#101010"


def test_text_that_cannot_be_read_on_its_background_is_not_believed() -> None:
    """They were read from different places; the default is known to work."""
    roles = site_colors.read(":root{--color-text:#f4f4f4; --color-background:#ffffff;}")

    assert roles.text is None


def test_a_heavy_border_is_left_out() -> None:
    """`--border-color: #000` is the edge of an input field, not a hairline."""
    assert (
        site_colors.read(
            ":root{--border-color:#000000;}" + ".a{border:1px solid var(--border-color)}" * 5
        ).border
        is None
    )
    assert (
        site_colors.read(
            ":root{--color-border:#e7e0cf;}" + ".a{border-color:var(--color-border)}" * 5
        ).border
        == "#e7e0cf"
    )


# ----------------------------------------------------------- the evidence


def test_every_answer_says_where_it_came_from() -> None:
    css = (
        ":root{--button-background-primary:#262626;}"
        + ".a{background:var(--button-background-primary)}" * 6
    )
    evidence = site_colors.read(css).evidence["button_bg"]

    assert evidence.as_dict() == {
        "hex": "#262626",
        "role": "button_bg",
        "method": "variable",
        "source": "--button-background-primary",
        "occurrences": 6,
        "confidence": 0.95,
        "status": "observed",
    }


def test_a_stylesheet_that_argues_with_itself_is_less_sure() -> None:
    agreed = site_colors.read(".btn{background:#111111}").evidence["button_bg"]
    split = site_colors.read(".btn{background:#111111} .button{background:#aa0000}").evidence[
        "button_bg"
    ]

    assert split.confidence < agreed.confidence


def test_general_evidence_is_never_as_sure_as_explicit() -> None:
    general = site_colors.read(".btn{background:#111111}").evidence["button_bg"]
    explicit = site_colors.read(".btn--primary{background:#111111}").evidence["button_bg"]

    assert general.confidence < explicit.confidence


def test_the_kit_says_which_colours_were_read_worked_out_or_ours() -> None:
    from types import SimpleNamespace

    from sendox_api.design import derive

    roles = site_colors.read(".btn--primary{background:#ff849e;color:#fff} body{color:#101010}")
    profile = SimpleNamespace(
        brand_colors=["#ff849e"],
        site_facts={"color_roles": roles.as_dict(), "color_evidence": roles.evidence_dict()},
    )

    class _Session:
        def scalars(self, _statement: object) -> SimpleNamespace:
            return SimpleNamespace(one_or_none=lambda: profile)

    sources = derive.provenance(_Session())  # type: ignore[arg-type]

    assert sources["button_bg"]["status"] == "observed"
    assert sources["button_bg"]["source"] == ".btn--primary"
    assert sources["body"]["status"] == "observed"
    # Not on the site anywhere: worked out, and it says from what.
    assert sources["on_primary"]["status"] == "inferred"
    # The site said nothing about small print, so that one is ours.
    assert sources["muted"]["status"] == "default"


# ------------------------------------------------ the real shops, all at once


def _expectations() -> dict[str, dict[str, object]]:
    data = json.loads((FIXTURES / "brand_expectations.json").read_text(encoding="utf-8"))
    return {shop: fields for shop, fields in data.items() if not shop.startswith("_")}


@pytest.mark.parametrize("shop", sorted(_expectations()))
def test_every_saved_shop_still_reads_the_way_a_person_said_it_should(shop: str) -> None:
    """A fix for one theme that breaks another fails here.

    Skipped where the snapshots have not been made — they are other
    companies' pages and are not kept in git. `scripts/brand_eval.py snapshot`
    makes them.
    """
    folder = SNAPSHOTS / shop
    if not (folder / "home.html").exists():
        pytest.skip(f"no snapshot of {shop}; run scripts/brand_eval.py snapshot")

    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "brand_eval", Path(__file__).parent.parent / "scripts" / "brand_eval.py"
    )
    assert spec and spec.loader
    brand_eval = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(brand_eval)

    found = brand_eval.detect(folder)
    wrong = {
        field: (found.get(field), expected)
        for field, expected in _expectations()[shop].items()
        if found.get(field) != expected
    }
    assert not wrong, f"{shop}: (found, expected) {wrong}"
