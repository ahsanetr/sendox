"""The EmailSpec: what the model returns, and the only thing the renderer reads.

**The model never writes MJML.** It names sections and fills their props; code
turns that into markup. Two reasons, and the second is the one that matters
more. An LLM writing MJML produces something that usually compiles and
occasionally does not, and "occasionally" at campaign volume is a broken email
in somebody's inbox. And markup written by a model carries its own colours and
spacing, which is precisely how a brand kit stops meaning anything.

**Props are typed per block, not a loose dict.** The composer loop feeds
validation errors back to the model and retries, so the error has to be
specific enough to act on: "hero_overlay.headline: field required" is a fix,
"invalid spec" is another guess.

Adding a block means adding a props model here and a renderer in `blocks.py`.
Nothing else needs to know.
"""

from typing import Annotated, Literal

from pydantic import BaseModel, Field


class Button(BaseModel):
    """A call to action. Style comes from the kit; only the words and the
    destination are a decision."""

    label: str = Field(..., max_length=60)
    url: str = Field(..., max_length=600)


class ProductRef(BaseModel):
    """A product by id, never by retyped price.

    The model picks *which* product; the renderer resolves title, price,
    compare-at, image and URL from the synced catalogue at render time. A
    price the model typed is a price nobody checked, and the plan is explicit
    that the AI references ids and nothing else.
    """

    product_id: str = Field(..., max_length=64)
    # Optional override when the email is about one colourway.
    variant_id: str | None = Field(default=None, max_length=64)
    # Shown under the name: "40x60, 50x80, 60x110 cm".
    meta: str = Field(default="", max_length=120)
    show_swatches: bool = True


# --------------------------------------------------------------- the blocks


class AnnouncementBar(BaseModel):
    block: Literal["announcement_bar"] = "announcement_bar"
    # Empty falls back to the kit's own announcement.
    text: str = Field(default="", max_length=120)


class LogoHeader(BaseModel):
    block: Literal["logo_header"] = "logo_header"


class HeroOverlay(BaseModel):
    """A photograph with the message set over it.

    The single most load-bearing block in the library: five of the six
    reference designs open with one, and it is the difference between an
    email that looks designed and one that looks generated.
    """

    block: Literal["hero_overlay"] = "hero_overlay"
    image_url: str = Field(..., max_length=600)
    eyebrow: str = Field(default="", max_length=60)
    headline: str = Field(..., max_length=120)
    body: str = Field(default="", max_length=240)
    button: Button | None = None
    # Where the text sits. A hero whose subject is in the lower half needs
    # its words at the top, and vice versa.
    align: Literal["top", "bottom"] = "bottom"
    height: str = Field(default="701px")
    # Behind the photograph while it loads, and in clients that block images.
    backdrop: str | None = None


class LetterText(BaseModel):
    """A letter: greeting, a few lines, an optional list, a sign-off.

    Deliberately plain. The reference it comes from works *because* it is not
    styled — the moment it gets a card border it stops reading as something a
    person wrote.
    """

    block: Literal["letter_text"] = "letter_text"
    eyebrow: str = Field(default="", max_length=60)
    heading: str = Field(default="", max_length=120)
    paragraphs: list[str] = Field(default_factory=list, max_length=6)
    bullets: list[str] = Field(default_factory=list, max_length=8)
    button: Button | None = None
    align: Literal["left", "center"] = "center"


class ProductGrid2(BaseModel):
    """Two products side by side, stacking on a phone.

    Also the bundle pair: `joiner` puts a "+" between them, which is the only
    difference between "choose one" and "take both".
    """

    block: Literal["product_grid_2"] = "product_grid_2"
    products: list[ProductRef] = Field(..., min_length=1, max_length=2)
    joiner: str = Field(default="", max_length=3)
    button_label: str = Field(default="Shop now", max_length=40)


class DarkBannerCta(BaseModel):
    """The closing band, in the brand's dark colour.

    Last thing before the footer in four of the six references, and the one
    place the offer is allowed to be repeated.
    """

    block: Literal["dark_banner_cta"] = "dark_banner_cta"
    eyebrow: str = Field(default="", max_length=60)
    headline: str = Field(..., max_length=120)
    body: str = Field(default="", max_length=240)
    button: Button | None = None
    code: str = Field(default="", max_length=32)
    pill: bool = True


class UspRow(BaseModel):
    block: Literal["usp_row"] = "usp_row"


class Footer(BaseModel):
    block: Literal["footer"] = "footer"


class OfferRecap(BaseModel):
    """The offer, restated quietly under the hero.

    A hero that carries the offer and nothing else leaves a reader who
    scrolled past it with no idea what the email is for. This is the second
    chance, in two lines.
    """

    block: Literal["offer_recap"] = "offer_recap"
    eyebrow: str = Field(default="", max_length=60)
    detail: str = Field(default="", max_length=120)


class SectionIntro(BaseModel):
    """A heading and a paragraph introducing what follows.

    The heading is optional because a body-only intro is a real shape — the
    note explaining which colours are being discontinued sits under a call to
    action with no heading of its own, and forcing one there would mean
    inventing a line of copy to satisfy a schema.
    """

    block: Literal["section_intro"] = "section_intro"
    eyebrow: str = Field(default="", max_length=60)
    heading: str = Field(default="", max_length=120)
    body: str = Field(default="", max_length=400)


class ProductGrid3(BaseModel):
    """Three across, stacking on a phone."""

    block: Literal["product_grid_3"] = "product_grid_3"
    products: list[ProductRef] = Field(..., min_length=2, max_length=3)
    button_label: str = Field(default="Shop now", max_length=40)


class ProductFeature(BaseModel):
    """One product, image on one side and words on the other.

    The side alternates down a long email, which is most of what stops a
    sequence of product sections reading as a spreadsheet.
    """

    block: Literal["product_feature"] = "product_feature"
    product: ProductRef
    heading: str = Field(default="", max_length=120)
    body: str = Field(default="", max_length=300)
    image_side: Literal["left", "right"] = "left"
    button_label: str = Field(default="Shop now", max_length=40)


class LifestyleImage(BaseModel):
    """A full-width photograph, doing nothing but being looked at."""

    block: Literal["lifestyle_image"] = "lifestyle_image"
    image_url: str = Field(..., max_length=600)
    alt: str = Field(default="", max_length=160)
    url: str = Field(default="", max_length=600)


class ClosingCta(BaseModel):
    """The last ask, on the page background rather than a dark band."""

    block: Literal["closing_cta"] = "closing_cta"
    heading: str = Field(..., max_length=120)
    body: str = Field(default="", max_length=240)
    button: Button | None = None
    code: str = Field(default="", max_length=32)
    pill: bool = True


class CodeBox(BaseModel):
    """A discount or access code, set large enough to read aloud.

    Its own block because a code buried in a sentence is a code people get
    wrong, and a support email costs more than the sale.
    """

    block: Literal["code_box"] = "code_box"
    label: str = Field(default="", max_length=60)
    code: str = Field(..., max_length=32)
    on_dark: bool = False


class NumberedSteps(BaseModel):
    """How to use the thing, in three numbered lines.

    `band` puts them in circles across a dark section; `list` sets them
    stacked. Both appear in the references and they are not the same shape.
    """

    block: Literal["numbered_steps"] = "numbered_steps"
    heading: str = Field(default="", max_length=120)
    steps: list[str] = Field(..., min_length=2, max_length=4)
    style: Literal["list", "band"] = "list"


class SwatchStrip(BaseModel):
    """Every colour a product comes in, as a row of dots."""

    block: Literal["swatch_strip"] = "swatch_strip"
    heading: str = Field(default="", max_length=120)
    body: str = Field(default="", max_length=200)
    product: ProductRef


class ProductCardStack(BaseModel):
    """One product per row, full width, with a discount badge.

    What a long sale email is made of. Stacked rather than gridded because a
    sale needs each price legible, and three columns of struck-through
    numbers is not legible.
    """

    block: Literal["product_card_stack"] = "product_card_stack"
    products: list[ProductRef] = Field(..., min_length=1, max_length=6)
    badge: str = Field(default="", max_length=12)
    link_label: str = Field(default="Shop", max_length=40)


class ProductGroup(BaseModel):
    heading: str = Field(..., max_length=60)
    products: list[ProductRef] = Field(..., min_length=1, max_length=4)


class GroupedProductGrid(BaseModel):
    """A heading over a 2x2 of small cards, repeated per group.

    Turns a wall of near-identical products into a few short decisions,
    which is the only thing that makes a sixty-SKU clearance readable.
    """

    block: Literal["grouped_product_grid"] = "grouped_product_grid"
    groups: list[ProductGroup] = Field(..., min_length=1, max_length=6)


class IconUspRow(BaseModel):
    """The reassurance row with small marks above each claim."""

    block: Literal["icon_usp_row"] = "icon_usp_row"
    on_dark: bool = False


class FinePrint(BaseModel):
    """Conditions, directly under the thing they condition.

    An offer with terms at the very bottom produces support email instead of
    orders, so this block exists to be placed next to the CTA.
    """

    block: Literal["fine_print"] = "fine_print"
    text: str = Field(..., max_length=400)


Section = Annotated[
    AnnouncementBar
    | LogoHeader
    | HeroOverlay
    | OfferRecap
    | SectionIntro
    | LetterText
    | ProductGrid2
    | ProductGrid3
    | ProductFeature
    | ProductCardStack
    | GroupedProductGrid
    | SwatchStrip
    | LifestyleImage
    | NumberedSteps
    | CodeBox
    | ClosingCta
    | DarkBannerCta
    | FinePrint
    | UspRow
    | IconUspRow
    | Footer,
    Field(discriminator="block"),
]


class EmailSpec(BaseModel):
    """One email, as a list of sections.

    `title` and `preview` are the subject and the preheader. They live here
    rather than beside the spec because an email is not renderable without
    them: a missing preheader means a mail client quotes the first line of
    the hero, which is usually the eyebrow.
    """

    title: str = Field(..., max_length=200)
    preview: str = Field(default="", max_length=200)
    sections: list[Section] = Field(..., min_length=1, max_length=20)

    @property
    def block_names(self) -> list[str]:
        return [section.block for section in self.sections]


def _by_block() -> dict[str, type[BaseModel]]:
    """Block name to its model, read off the union rather than hand-listed.

    The composer shows a model the blocks it may use, and a hand-kept list is
    a list that goes stale: a block added to the union but not to the list is
    a block the designer can never reach, and one removed from the union but
    left in the list is a design that fails validation after the model has
    already been paid for.
    """
    from typing import get_args

    out: dict[str, type[BaseModel]] = {}
    for model in get_args(get_args(Section)[0]):
        name = model.model_fields["block"].default
        out[str(name)] = model
    return out


BY_BLOCK: dict[str, type[BaseModel]] = _by_block()
