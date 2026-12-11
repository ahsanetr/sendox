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
    # The photograph as this email shows it: checked, cropped to the email's
    # tile shape, set on a light panel if it was cut out, and stored where we
    # serve it. Written by the image guard when the email is built, never by
    # a model. Empty means the catalogue's own picture.
    image_url: str = Field(default="", max_length=600)
    # Another of the brand's photographs of this product, to show instead of
    # the catalogue's first. Set by QA when two products photographed the
    # same way sit one above the other; never by a model.
    photo: str = Field(default="", max_length=600)
    # True when the band's badge is already drawn on that photograph.
    badged: bool = False
    # True when the product's photograph was asked for and could not be
    # shown. Its card is then drawn without one, never with an empty box.
    image_missing: bool = False


# What a section sits on. A role, never a colour: the kit decides what
# `soft` or `accent` looks like for this brand, so the same spec is a pale
# sand band for one shop and a pale pink one for another.
#
# It exists because the references are not white pages with one dark band at
# the bottom. They alternate — a grey band behind the men's watches, a dark
# one behind the three steps — and a description that could not say so was
# drawn as one long white column, which is most of why a faithful spec still
# compared as "different".
#
#   page    the email's own background (the default)
#   soft    the brand's quiet tint, for setting one group apart from the next
#   dark    the brand's dark colour, with light type
#   accent  the brand's one loud colour, for the band that must be seen
Surface = Literal["page", "soft", "dark", "accent"]


class Picture(BaseModel):
    """One photograph in a row of them."""

    image_url: str = Field(default="", max_length=600)
    alt: str = Field(default="", max_length=160)


class PhotoMarks(BaseModel):
    """What was seen in a photograph that a crop of it has to respect."""

    # Height over width.
    ratio: float = 0.0
    # Where the eye goes, and the box holding every head: fractions of the
    # picture's width and height.
    focus: list[float] = Field(default_factory=list, max_length=2)
    heads: list[float] = Field(default_factory=list, max_length=4)


class HeroArt(BaseModel):
    """A hero drawn as one picture, and what was measured in it.

    Composed in HTML and CSS from the brand's own fonts, colours and
    photograph, photographed at twice its size, and stored. The words are
    still the section's: this is how they were set, not a second copy of
    them, and the email carries them as the picture's alt text and its link.
    """

    url: str = Field(default="", max_length=600)
    width: int = 600
    height: int = 0
    layout: str = Field(default="", max_length=20)
    # The lowest contrast between any line of type and what is behind it.
    contrast: float = 0.0
    # How much the picture varies behind the busiest line: the contrast
    # between the lighter and darker parts of what the words sit on. 1.0 is
    # flat colour; 0 is a hero drawn before this was measured.
    busy: float = 0.0
    # The smallest type in it, in pixels as a 375px phone shows it.
    smallest_on_phone: float = 0.0


# Fields this system writes when an email is built — a stored picture, a
# measurement. Never offered to a model and never taken from one.
SYSTEM_FIELDS = frozenset({"art", "photo", "photo_marks"})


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
    # How the hero is composed when it is drawn as a picture: the photograph
    # full-bleed with the words over it, the words on a band of the brand's
    # colour beside or above the photograph, or the photograph in a frame.
    # The photograph as the design named it, kept when `image_url` is
    # replaced by a darkened or stored copy: the drawn hero starts from this.
    photo: str = Field(default="", max_length=600)
    # What a crop of that photograph must respect — its shape, where the eye
    # goes in it, the box holding every head — as seen when the picture was
    # described. Written when the email is built, never by a model.
    photo_marks: PhotoMarks | None = None
    composition: Literal["overlay", "split", "framed"] = "overlay"
    # A few characters set in a roundel: the offer, in the merchant's words.
    badge: str = Field(default="", max_length=14)
    art: HeroArt | None = None


class HeroText(BaseModel):
    """The opening message set in type on a band of colour, with no photograph.

    For the email whose first screen is words: a launch announced on a
    gradient, a sale announced on the brand's dark colour. Before this the
    only hero was a photograph, so an email with no picture worth a headline
    opened with a small centred paragraph and no button — and a reference
    that opened with type on colour had nothing to be described as.
    """

    block: Literal["hero_text"] = "hero_text"
    eyebrow: str = Field(default="", max_length=60)
    headline: str = Field(..., max_length=120)
    body: str = Field(default="", max_length=240)
    button: Button | None = None
    align: Literal["left", "center"] = "center"
    surface: Surface = "dark"
    badge: str = Field(default="", max_length=14)
    art: HeroArt | None = None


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
    surface: Surface = "page"


class ProductGrid2(BaseModel):
    """Two products side by side, stacking on a phone.

    Also the bundle pair: `joiner` puts a "+" between them, which is the only
    difference between "choose one" and "take both".
    """

    block: Literal["product_grid_2"] = "product_grid_2"
    products: list[ProductRef] = Field(..., min_length=1, max_length=2)
    joiner: str = Field(default="", max_length=3)
    button_label: str = Field(default="Shop now", max_length=40)
    badge: str = Field(default="", max_length=12)
    surface: Surface = "page"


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
    surface: Surface = "page"


class Footer(BaseModel):
    """The brand's sign-off: its mark, its links, and the legal lines.

    `full` adds what a shop's own footer has — the categories it sells, its
    social accounts, how to reach it — read from the brand's site, never
    written by a model. `simple` is the mark, the help links and the
    unsubscribe line. A brand whose site gave us none of the extras renders
    the same either way.
    """

    block: Literal["footer"] = "footer"
    style: Literal["full", "simple"] = "full"


class OfferRecap(BaseModel):
    """The offer, restated quietly under the hero.

    A hero that carries the offer and nothing else leaves a reader who
    scrolled past it with no idea what the email is for. This is the second
    chance, in two lines.
    """

    block: Literal["offer_recap"] = "offer_recap"
    eyebrow: str = Field(default="", max_length=60)
    detail: str = Field(default="", max_length=120)
    surface: Surface = "page"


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
    surface: Surface = "page"


class ProductGrid3(BaseModel):
    """Three across, stacking on a phone."""

    block: Literal["product_grid_3"] = "product_grid_3"
    products: list[ProductRef] = Field(..., min_length=2, max_length=3)
    button_label: str = Field(default="Shop now", max_length=40)
    badge: str = Field(default="", max_length=12)
    surface: Surface = "page"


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
    # Which half a phone shows first, where the two halves become one column.
    # Separate from the side: the picture can sit on the right on a desktop
    # and still come first on a phone, which is where a reader expects it
    # unless the words are what make the picture make sense.
    mobile_order: Literal["image", "text"] = "image"
    button_label: str = Field(default="Shop now", max_length=40)
    surface: Surface = "page"


class LifestyleImage(BaseModel):
    """A full-width photograph, doing nothing but being looked at."""

    block: Literal["lifestyle_image"] = "lifestyle_image"
    image_url: str = Field(..., max_length=600)
    alt: str = Field(default="", max_length=160)
    url: str = Field(default="", max_length=600)
    surface: Surface = "page"


class ImageRow(BaseModel):
    """Two to four photographs side by side: a pair, a row of three, or a 2x2.

    The collage between two sections of a lookbook email, and the pair of
    details under a product. One full-width photograph after another is a
    slideshow; two side by side is a layout.
    """

    block: Literal["image_row"] = "image_row"
    images: list[Picture] = Field(..., min_length=2, max_length=4)
    surface: Surface = "page"


class FeatureTiles(BaseModel):
    """Two to four short facts, each under its own mark, in a row or a 2x2.

    What is in the box, what a subscription gives, what the fabric does. The
    reassurance rows already here read the brand's standing claims from its
    kit, so they say the same three things in every email; this one says
    whatever this email needs said, and the words are the writer's.

    `titles` are the facts and `details` the line under each, in the same
    order. The mark is a character, never an image: an icon set is one more
    thing to host, and a row of broken pictures is worse than none.
    """

    block: Literal["feature_tiles"] = "feature_tiles"
    heading: str = Field(default="", max_length=120)
    titles: list[str] = Field(..., min_length=2, max_length=4)
    details: list[str] = Field(default_factory=list, max_length=4)
    mark: Literal["check", "star", "heart", "spark", "number", "none"] = "check"
    layout: Literal["row", "grid"] = "row"
    surface: Surface = "page"


class PhotoPanel(BaseModel):
    """A photograph on one side and a short message on the other.

    The split panel of a lookbook email — a mood, a colour, a room — with its
    own heading and its own button. `product_feature` is the same shape tied
    to one product and its price; this is for the half of an email that is
    not about a price at all.
    """

    block: Literal["photo_panel"] = "photo_panel"
    image_url: str = Field(..., max_length=600)
    eyebrow: str = Field(default="", max_length=60)
    heading: str = Field(..., max_length=120)
    body: str = Field(default="", max_length=300)
    button: Button | None = None
    image_side: Literal["left", "right"] = "left"
    # Which half a phone shows first, where the two halves become one column.
    # Separate from the side: the picture can sit on the right on a desktop
    # and still come first on a phone, which is where a reader expects it
    # unless the words are what make the picture make sense.
    mobile_order: Literal["image", "text"] = "image"
    surface: Surface = "page"


class ClosingCta(BaseModel):
    """The last ask, on the page background rather than a dark band."""

    block: Literal["closing_cta"] = "closing_cta"
    heading: str = Field(..., max_length=120)
    body: str = Field(default="", max_length=240)
    button: Button | None = None
    code: str = Field(default="", max_length=32)
    pill: bool = True
    surface: Surface = "page"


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
    stacked; `cards` gives each step its own card with a large number and,
    from `titles`, a name of its own — a routine of three products, a plan in
    three stages. All three appear in the references and they are not the
    same shape.
    """

    block: Literal["numbered_steps"] = "numbered_steps"
    heading: str = Field(default="", max_length=120)
    steps: list[str] = Field(..., min_length=2, max_length=4)
    # One per step, in order: "Cleanse", "Deodorize", "Elevate". Optional,
    # and only drawn by `cards`.
    titles: list[str] = Field(default_factory=list, max_length=4)
    style: Literal["list", "band", "cards"] = "list"
    surface: Surface = "page"


class SwatchStrip(BaseModel):
    """Every colour a product comes in, as a row of dots."""

    block: Literal["swatch_strip"] = "swatch_strip"
    heading: str = Field(default="", max_length=120)
    body: str = Field(default="", max_length=200)
    product: ProductRef
    surface: Surface = "page"


class ProductCardStack(BaseModel):
    """One product per row, full width, with a discount badge.

    For one, two or three products that each deserve a row. Four or more are
    a grid: six of these in a row was six screens of scrolling on a phone,
    one photograph each, and the email is assembled as a two-column grid
    instead whenever a stack is given that many.
    """

    block: Literal["product_card_stack"] = "product_card_stack"
    products: list[ProductRef] = Field(..., min_length=1, max_length=3)
    badge: str = Field(default="", max_length=12)
    link_label: str = Field(default="Shop", max_length=40)
    surface: Surface = "page"


class ProductGroup(BaseModel):
    heading: str = Field(..., max_length=60)
    products: list[ProductRef] = Field(..., min_length=1, max_length=4)


class GroupedProductGrid(BaseModel):
    """Small cards two across — on a phone as well — under a heading per group.

    The default for four products or more. Turns a wall of near-identical
    products into a few short decisions, which is the only thing that makes
    a sixty-SKU clearance readable.
    """

    block: Literal["grouped_product_grid"] = "grouped_product_grid"
    groups: list[ProductGroup] = Field(..., min_length=1, max_length=6)
    # A button under every product, in these words. Empty leaves the cards as
    # a name and a price, which is right for a clearance of sixty and wrong
    # for eight watches each of which is its own decision.
    button_label: str = Field(default="", max_length=40)
    # A few characters on every photograph in the grid: "-30 %", "Nyhet".
    badge: str = Field(default="", max_length=12)
    surface: Surface = "page"


class IconUspRow(BaseModel):
    """The reassurance row with small marks above each claim."""

    block: Literal["icon_usp_row"] = "icon_usp_row"
    on_dark: bool = False


class RatingRow(BaseModel):
    """The shop's published rating, drawn from its site; `word_for_reviews` follows the count.

    Proof a reader can check. The score and the review count are never
    typed: only for a brand whose context states a published rating.
    """

    block: Literal["rating_row"] = "rating_row"
    # A short line above the figure, or nothing.
    eyebrow: str = Field(default="", max_length=40)
    # The brand's language's word for "reviews", as it follows a number:
    # "8,704 reviews", "8 704 anmeldelser". No figures, not a sentence.
    word_for_reviews: str = Field(..., max_length=24)
    # A line under the figures, in the brand's voice, or nothing.
    note: str = Field(default="", max_length=90)
    surface: Surface = "page"


class FinePrint(BaseModel):
    """Conditions the merchant stated for an offer, small, at the end; never one the brief lacks.

    It goes after the last call to action and above the footer — never
    between the hero and the products. Wherever it is written it is moved
    there. An exclusion the merchant did not write ("not valid on…") is an
    invented term of sale, and this is the block that would carry it.
    """

    block: Literal["fine_print"] = "fine_print"
    text: str = Field(..., max_length=400)
    surface: Surface = "page"


Section = Annotated[
    AnnouncementBar
    | LogoHeader
    | HeroOverlay
    | HeroText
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
    | PhotoPanel
    | FeatureTiles
    | ImageRow
    | NumberedSteps
    | CodeBox
    | ClosingCta
    | DarkBannerCta
    | FinePrint
    | UspRow
    | IconUspRow
    | RatingRow
    | Footer,
    Field(discriminator="block"),
]


class Look(BaseModel):
    """The choices a design may make about the whole email, each within limits.

    A design is allowed to be tighter or airier, to set its type a step up
    or down, and to choose the shape of its product photographs. It is not
    allowed a number: every value here is a named step, and what a step
    means in pixels is decided in `design/look.py`, where the limits that
    keep an email working in Gmail and Outlook live.
    """

    density: Literal["compact", "regular", "airy"] = "regular"
    type_scale: Literal["small", "regular", "large"] = "regular"
    # The shape every product photograph is cropped to.
    tile_ratio: Literal["square", "portrait", "landscape"] = "square"
    # Set by QA, never by a design: buttons drawn a step tighter because one
    # was measured wrapping onto two lines.
    tight_buttons: bool = False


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
    look: Look = Field(default_factory=Look)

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
