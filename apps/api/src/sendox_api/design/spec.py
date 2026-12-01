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


Section = Annotated[
    AnnouncementBar
    | LogoHeader
    | HeroOverlay
    | LetterText
    | ProductGrid2
    | DarkBannerCta
    | UspRow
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
