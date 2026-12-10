"""The brand kit: every value a block is allowed to read.

**Blocks contain no colours, fonts or sizes of their own.** That is the rule
the whole system rests on. Louvera is a sans-serif brand with italic headings
and square black buttons; Bosant is a serif brand with its own palette; and
the difference between the two emails has to come from this object alone,
never from a forked block. The moment one block says `#1f3a2e`, a second
brand needs a second block, and the library stops being able to lay out
anybody's email but Louvera's.

A document rather than forty columns. It is read whole on every render and
queried on never, which is exactly the shape JSONB is for — and it lets a new
token be added without a migration, which matters while the block library is
still growing.

Values and spacing are taken from `louvera-jul.mjml`, which is the reference
build the plan names as the quality bar.
"""

import re

from pydantic import BaseModel, Field, field_validator

_HEX = re.compile(r"#?([0-9a-fA-F]{3}|[0-9a-fA-F]{6})")


class Palette(BaseModel):
    """Colours, named by role rather than by hue.

    `primary` is the brand's dark furniture — top bar, footer, bands. A block
    asks for the role it needs, so a brand that is green and one that is
    charcoal both work without the block knowing which.
    """

    primary: str = "#1f3a2e"
    on_primary: str = "#ffffff"
    # Muted text *on* the primary surface: footer links, small print.
    on_primary_muted: str = "#cfd8d2"
    on_primary_faint: str = "#9fb0a6"

    text: str = "#111111"
    body: str = "#222222"
    muted: str = "#555555"
    faint: str = "#666666"

    bg: str = "#ffffff"
    # Behind the email, visible either side of the 600px column.
    canvas: str = "#f1f1ef"
    # Product tiles and quiet bands.
    tile: str = "#f5f3ee"

    sale: str = "#b4402a"
    was: str = "#8a8a8a"
    # Outline for a pale swatch dot, which is otherwise invisible on white.
    swatch_border: str = "#d6d3cc"

    button_bg: str = "#000000"
    button_text: str = "#ffffff"

    @field_validator("*", mode="before")
    @classmethod
    def _hex(cls, value: object) -> object:
        """Every colour is a six-digit hex, and anything else is refused.

        These values are written straight into MJML attributes. `red` or
        `rgb(…)` compiles in some clients and not in Outlook, and a typo such
        as `#12345` compiles nowhere and is silently dropped — so an email
        goes out with one band missing its colour and nothing says why. A
        guidelines form is exactly where a half-typed value comes from.
        """
        if not isinstance(value, str):
            return value
        match = _HEX.fullmatch(value.strip())
        if not match:
            raise ValueError(f"{value!r} is not a hex colour like #1f3a2e")
        digits = match.group(1).lower()
        if len(digits) == 3:
            digits = "".join(ch * 2 for ch in digits)
        return f"#{digits}"


class Typography(BaseModel):
    """One family, one scale.

    `fallback` is not decoration. A web font cannot be relied on in email —
    Outlook ignores `@font-face` entirely — so the stack after it is what most
    recipients actually see, and a serif brand whose fallback is Arial is a
    sans-serif brand to half its list.
    """

    family: str = "Inter"
    fallback: str = "'Helvetica Neue', Helvetica, Arial, sans-serif"
    google_href: str | None = (
        "https://fonts.googleapis.com/css2?family=Inter:ital,wght@0,400;0,500;0,600;1,400;1,500"
        "&display=swap"
    )

    # A second family for headings, for the brand that sets a serif headline
    # over sans body copy. None means "the same as the body", which is what
    # every kit was before this existed and what the reference designs use.
    heading_family: str | None = None
    heading_fallback: str | None = None
    heading_google_href: str | None = None

    # Headings in italic is Louvera's signature and Bosant's opposite, so it
    # is a token rather than a choice a block makes.
    heading_italic: bool = True
    heading_tracking: str = "-1px"

    hero_size: str = "40px"
    hero_size_mobile: str = "32px"
    hero_line_height: str = "1.08"
    hero_tracking: str = "-1.5px"

    heading_size: str = "30px"
    heading_line_height: str = "1.15"

    body_size: str = "15px"
    body_line_height: str = "1.6"

    meta_size: str = "13px"

    eyebrow_size: str = "12px"
    eyebrow_tracking: str = "2.5px"

    @property
    def stack(self) -> str:
        return f"{self.family}, {self.fallback}"

    @property
    def heading_stack(self) -> str | None:
        """The headings' own stack, or None when they share the body's.

        None rather than a copy of `stack`, so a block adds no attribute at
        all for the common case and the markup stays what it always was.
        """
        if not self.heading_family or self.heading_family == self.family:
            return None
        return f"{self.heading_family}, {self.heading_fallback or self.fallback}"


class ButtonStyle(BaseModel):
    """Square and shouting, or a soft pill. Both are one brand's whole voice.

    One style for every button in an email, read from the brand's own site
    where it has been (`site_buttons`). A reference email shapes a layout and
    never a button.
    """

    radius: str = "0"
    inner_padding: str = "16px 20px"
    font_size: str = "13px"
    font_weight: str = "600"
    letter_spacing: str = "2px"
    uppercase: bool = True
    # Kept for kits stored before a brand had one button: nothing reads it.
    # The closing call to action is the same button as every other, larger.
    closing_radius: str = "30px"
    closing_inner_padding: str = "18px 48px"


class Rating(BaseModel):
    """The rating the shop itself publishes, exactly as it publishes it.

    Read off its pages (`site_proof`) and never written by a model or
    rounded. `subject` is empty for the shop's own rating and a product's
    name where the figure belongs to one product.
    """

    value: float
    count: int
    best: float = 5.0
    subject: str = ""
    source: str = ""


class Usp(BaseModel):
    """One claim in the reassurance row. Two lines, the first emphasised."""

    lead: str
    detail: str = ""
    # A single character the brand already uses — a star, a leaf, a checkmark.
    # Left empty the row draws a short rule instead, which reads as deliberate
    # where a fallback bullet reads as a stray list marker.
    glyph: str = Field(default="", max_length=2)


class FooterLink(BaseModel):
    label: str
    url: str


class BrandKit(BaseModel):
    """Everything a render needs to look like this brand and no other."""

    name: str
    # The artwork must read against `colors.bg`, because that is the only
    # surface a logo image is placed on. The footer sits on `colors.primary`
    # and always sets the name as type instead, so one URL is enough — but a
    # brand whose only mark is white-on-transparent must leave this None and
    # take the wordmark, or it renders invisible.
    logo_url: str | None = None
    # The same mark drawn for a dark surface. The footer sits on
    # `colors.primary`, where the light-surface mark would be invisible, so
    # without this the footer can only set the name as type.
    logo_on_dark_url: str | None = None
    logo_width: str = "120px"
    site_url: str = ""

    colors: Palette = Field(default_factory=Palette)
    type: Typography = Field(default_factory=Typography)
    button: ButtonStyle = Field(default_factory=ButtonStyle)

    # The strip above the logo. Empty means the block is simply not rendered,
    # which is a brand decision rather than a layout one.
    announcement: str = ""

    usps: list[Usp] = Field(default_factory=list)
    # None for a shop that publishes no exact rating, and then no block shows one.
    rating: Rating | None = None
    footer_links: list[FooterLink] = Field(default_factory=list)
    # What a shop's own footer carries beyond its help pages, each read off
    # the brand's site and none of them written by a model: the categories it
    # sells, its social accounts by name, and one line on how to reach it.
    # All empty for a brand whose site gave us none, and then the footer is
    # what it always was.
    footer_nav: list[FooterLink] = Field(default_factory=list)
    socials: list[FooterLink] = Field(default_factory=list)
    contact: str = ""
    footer_note: str = ""
    legal: str = ""

    # Colour name to hex, for swatch dots. Shopify gives variants a colour
    # name and no hex, so this is the only place the mapping can live.
    swatch_map: dict[str, str] = Field(default_factory=dict)

    # The language the brand writes in, as a code: decides how a product
    # title typed in capitals is set, and nothing else here.
    language: str = "en"

    # Steers the copy agent, not the renderer. Kept here so one object is the
    # whole answer to "what is this brand".
    voice: str = ""

    def swatch(self, colour_name: str) -> str | None:
        """Hex for a variant colour, matched case-insensitively."""
        lowered = {k.lower(): v for k, v in self.swatch_map.items()}
        return lowered.get(colour_name.strip().lower())
