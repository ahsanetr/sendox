"""Block renderers: one section of an EmailSpec into MJML.

Markup, spacing and the type scale are lifted from `louvera-jul.mjml`, which
the plan names as the quality bar. Where this differs from that file it is
because a value was hard-coded there and has to be a token here.

**No block contains a colour, a font or a size.** Every such value is read
from the kit. That is what makes the same spec render as Louvera or as Bosant
without a second code path, and it is the rule to check first when a block
looks wrong for one brand and right for another.

Everything a recipient sees is escaped on the way in. These strings come from
a language model, and a model that emits an apostrophe inside an attribute
breaks the markup rather than the sentence.
"""

from collections.abc import Callable
from html import escape
from typing import Any, Protocol

from sendox_api.design.kit import BrandKit
from sendox_api.design.spec import (
    AnnouncementBar,
    Button,
    ClosingCta,
    CodeBox,
    DarkBannerCta,
    FeatureTiles,
    FinePrint,
    Footer,
    GroupedProductGrid,
    HeroOverlay,
    HeroText,
    IconUspRow,
    ImageRow,
    LetterText,
    LifestyleImage,
    LogoHeader,
    NumberedSteps,
    OfferRecap,
    PhotoPanel,
    ProductCardStack,
    ProductFeature,
    ProductGrid2,
    ProductGrid3,
    RatingRow,
    Section,
    SectionIntro,
    SwatchStrip,
    UspRow,
)
from sendox_api.services.email_styling import contrast_ratio


class Resolved(Protocol):
    """What the renderer knows about one product at render time.

    Resolved from the synced catalogue, never from the spec: the model names
    an id and the price comes from the database. A price the model retyped is
    a price nobody checked.
    """

    title: str
    url: str
    image_url: str | None
    price: str
    compare_at: str
    swatches: list[tuple[str, str]]  # (hex, variant url)
    colour_names: list[str]


def esc(value: str | None) -> str:
    return escape(value or "", quote=True)


def _px(value: str, default: float = 0.0) -> float:
    try:
        return float(str(value).strip().removesuffix("px"))
    except ValueError:
        return default


def _label_width(label: str, *, size: float, spacing: float, side: float, upper: bool) -> float:
    """About how wide a button is, in pixels. Generous on purpose.

    No font metrics in an email renderer, so this is an average glyph: a
    little over half the font size, more for capitals. It errs wide, because
    the cost of being wrong is asymmetric — a button judged too wide is set a
    little tighter than it needed, one judged to fit wraps onto two lines.
    """
    glyph = size * (0.72 if upper else 0.6)
    return len(label) * (glyph + spacing) + 2 * side


def _fitted(style: Any, label: str, room: int) -> tuple[str, str, str, bool]:
    """The brand's button, set as tightly as it needs to be to stay one line.

    Returns padding, font size, letter-spacing, and whether it fits at all.
    A label in a half-width column has about 240px. "SE ALLE PUTETREKK" in a
    brand's 13px capitals at 2px tracking with 20px either side is wider
    than that, and it wrapped — the one thing that makes a button look like
    a mistake. Tracking goes first, then the padding, then a point of size:
    the order in which nobody notices.
    """
    vertical, _, horizontal = style.inner_padding.partition(" ")
    size, spacing, side = (
        _px(style.font_size, 13),
        _px(style.letter_spacing),
        _px(horizontal or vertical, 20),
    )
    steps = (
        (size, spacing, side),
        (size, min(spacing, 0.5), side),
        (size, min(spacing, 0.5), min(side, 14)),
        (min(size, 12), min(spacing, 0.5), min(side, 12)),
        (min(size, 11), 0.0, min(side, 10)),
    )
    for font, track, pad in steps:
        if _label_width(label, size=font, spacing=track, side=pad, upper=style.uppercase) <= room:
            return f"{vertical} {pad:g}px", f"{font:g}px", f"{track:g}px", True
    return style.inner_padding, style.font_size, style.letter_spacing, False


def _button(
    kit: BrandKit, button: Button, *, pill: bool = False, width: str = "", room: int = 0
) -> str:
    """One call to action, styled entirely by the kit.

    `room` is how many pixels the button has on one line, where that is less
    than the whole email — a column beside a photograph. Given, the button
    is fitted to it and held on one line.
    """
    style = kit.button
    # One shape for every button in the email: the brand's own. `pill` is the
    # closing call to action, which is the same button with more room in it.
    radius = style.radius
    padding = style.closing_inner_padding if pill else style.inner_padding
    size, tracking = style.font_size, style.letter_spacing
    transform = "uppercase" if style.uppercase else "none"
    sizing = f' width="{width}"' if width else ""
    label = esc(button.label)
    if room:
        padding, size, tracking, fits = _fitted(style, button.label, room)
        if fits:
            # Held on one line only where it is known to fit: a label too
            # long for any setting is better wrapped than cut off.
            label = f'<span style="white-space:nowrap">{label}</span>'
    return (
        f'<mj-button href="{esc(button.url)}" css-class="mob-btn"'
        f' background-color="{kit.colors.button_bg}"'
        f' color="{kit.colors.button_text}" border-radius="{radius}"'
        f' inner-padding="{padding}" font-size="{size}"'
        f' font-weight="{style.font_weight}" letter-spacing="{tracking}"'
        f' text-transform="{transform}"{sizing}>{label}</mj-button>'
    )


def _on(kit: BrandKit, ground: str) -> str:
    """The brand colour a label reads best in on this ground.

    A button on the brand's band is the inverse of the band: filled with the
    colour the band's type is set in. Its label was always the brand's text
    colour, which is right for a dark band with white type and unreadable
    for a brand whose band is light: a pink band sets its type near-black,
    so the button was near-black with a black label on it.
    """
    colors = kit.colors
    return max((colors.primary, colors.text, colors.bg), key=lambda c: contrast_ratio(c, ground))


def _eyebrow(kit: BrandKit, text: str, colour: str, padding: str = "0 0 14px") -> str:
    if not text.strip():
        return ""
    return (
        f'<mj-text font-size="{kit.type.eyebrow_size}"'
        f' letter-spacing="{kit.type.eyebrow_tracking}" text-transform="uppercase"'
        f' font-weight="500" color="{colour}" align="center" padding="{padding}">'
        f"{esc(text)}</mj-text>"
    )


def _heading_font(kit: BrandKit) -> str:
    """The headings' own family, as an attribute, when the brand has one.

    Empty for a brand whose headings share the body family, so those emails
    inherit from `mj-all` exactly as before.
    """
    stack = kit.type.heading_stack
    return f' font-family="{esc(stack)}"' if stack else ""


def _heading(kit: BrandKit, text: str, colour: str, padding: str = "0 0 16px") -> str:
    """The section heading. Italic or not is the brand's, never the block's."""
    italic = ' font-style="italic"' if kit.type.heading_italic else ""
    return (
        f'<mj-text font-size="{kit.type.heading_size}"'
        f' line-height="{kit.type.heading_line_height}"{italic}{_heading_font(kit)}'
        f' letter-spacing="{kit.type.heading_tracking}" color="{colour}"'
        f' align="center" padding="{padding}">{esc(text)}</mj-text>'
    )


def on_surface(kit: BrandKit, surface: str) -> BrandKit:
    """The kit as a block should read it when it sits on this surface.

    A block asks for roles — the background, the text, the button — and never
    for a colour, so putting a section on a dark band is a matter of changing
    what those roles answer with, not of teaching twenty blocks a second
    palette. The block renders exactly as it always did; the kit it is handed
    is the one for where it stands.

    Light type is chosen by contrast against the band, not assumed: a brand
    whose accent is a pale yellow needs dark words on it.
    """
    colors = kit.colors
    if surface == "soft":
        # The tint and the page swap, so a product tile still stands apart
        # from the band it is on.
        swapped = colors.model_copy(update={"bg": colors.tile, "tile": colors.bg})
    elif surface == "dark":
        swapped = colors.model_copy(
            update={
                "bg": colors.primary,
                # A card on a dark band is drawn in the band's own colour.
                # The pale tile would sit under light type — which is how the
                # first step cards on a dark surface came out blank.
                "tile": colors.primary,
                "text": colors.on_primary,
                "body": colors.on_primary_muted,
                "muted": colors.on_primary_faint,
                "faint": colors.on_primary_faint,
                "was": colors.on_primary_faint,
                "sale": colors.on_primary,
                "swatch_border": colors.on_primary_faint,
                # Inverted, as on a hero: the brand's button is usually dark,
                # and dark on a dark band is a button nobody finds.
                "button_bg": colors.on_primary,
                "button_text": colors.primary,
            }
        )
    elif surface == "accent":
        # Whichever of the kit's own two inks reads better on it. Not a
        # literal white: no block holds a colour, and that includes this.
        light = contrast_ratio(colors.on_primary, colors.sale) >= contrast_ratio(
            colors.text, colors.sale
        )
        ink = colors.on_primary if light else colors.text
        swapped = colors.model_copy(
            update={
                "bg": colors.sale,
                "tile": colors.sale,
                "text": ink,
                "body": ink,
                "muted": ink,
                "faint": ink,
                "was": ink,
                "sale": ink,
                "swatch_border": ink,
                "button_bg": ink,
                "button_text": colors.sale,
            }
        )
    else:
        return kit
    return kit.model_copy(update={"colors": swapped})


# ------------------------------------------------------------------ blocks


def announcement_bar(section: AnnouncementBar, kit: BrandKit, _: list[Resolved]) -> str:
    text = section.text.strip() or kit.announcement
    if not text:
        return ""
    return f"""<mj-section background-color="{kit.colors.primary}" padding="8px 0">
  <mj-column>
    <mj-text font-size="10px" letter-spacing="{kit.type.eyebrow_tracking}"
             text-transform="uppercase" font-weight="500"
             color="{kit.colors.on_primary}" align="center">{esc(text)}</mj-text>
  </mj-column>
</mj-section>"""


def logo_header(_: LogoHeader, kit: BrandKit, __: list[Resolved]) -> str:
    """The logo, or the brand's name set as type when there is no logo.

    A brand with no logo on file is common early, and an empty white band is
    worse than the name in letter-spaced caps.
    """
    if kit.logo_url:
        inner = (
            f'<mj-image src="{esc(kit.logo_url)}" alt="{esc(kit.name)}"'
            f' width="{kit.logo_width}" href="{esc(kit.site_url)}" />'
        )
    else:
        inner = (
            f'<mj-text align="center" color="{kit.colors.text}" font-size="16px"'
            f' letter-spacing="3px" font-weight="600">{esc(kit.name.upper())}</mj-text>'
        )
    return f"""<mj-section background-color="{kit.colors.bg}" padding="18px 0">
  <mj-column>{inner}</mj-column>
</mj-section>"""


def _hero_art(section: HeroOverlay | HeroText, kit: BrandKit) -> str:
    """A hero that was drawn as one picture, shown as that picture.

    The picture is linked to where its button goes and its alt text is the
    hero's own words in reading order, so a client that blocks images shows
    the headline and a link in the brand's colours instead of a hole, and a
    screen reader says what a reader sees. The band behind it is the brand's
    dark colour for the same reason.
    """
    art = section.art
    assert art is not None
    said = [section.eyebrow, section.headline, section.body]
    if section.button:
        said.append(section.button.label)
    alt = " — ".join(part.strip() for part in said if part and part.strip())
    href = f' href="{esc(section.button.url)}"' if section.button else ""
    return f"""<mj-section background-color="{kit.colors.primary}" padding="0" css-class="hero-art">
  <mj-column>
    <mj-image src="{esc(art.url)}" alt="{esc(alt)}"{href} width="{art.width}px"
              padding="0" fluid-on-mobile="true" font-size="20px" />
  </mj-column>
</mj-section>"""


def hero_overlay(section: HeroOverlay, kit: BrandKit, _: list[Resolved]) -> str:
    """Photograph with the message over it.

    `mj-hero` rather than a background on a section, because Outlook renders
    a section background as a flat colour and drops the image entirely —
    mj-hero emits the VML that makes it work there.

    The padding is what positions the text. A hero whose subject sits low
    needs its words at the top, which is `align`, not a different block.
    """
    # No photograph, no hero. `mj-hero` with an empty background renders as
    # 400px of flat colour with the words at the bottom of it, which is
    # exactly the "large empty black block" the first laken email was marked
    # down for. The words are worth more in a band that admits it has no
    # picture than in one pretending to.
    if section.art is not None and section.art.url:
        return _hero_art(section, kit)
    if not section.image_url.strip():
        return hero_text(
            HeroText(
                eyebrow=section.eyebrow,
                headline=section.headline,
                body=section.body,
                button=section.button,
                surface="page",
            ),
            kit,
            [],
        )
    backdrop = section.backdrop or kit.colors.primary
    padding = "40px 40px 40px" if section.align == "top" else "400px 40px 0 40px"
    body = (
        f'<mj-text color="{kit.colors.on_primary}" font-size="{kit.type.body_size}"'
        f' line-height="1.5" align="center" padding="0 0 22px">'
        f"{esc(section.body)}</mj-text>"
        if section.body.strip()
        else ""
    )
    button = ""
    if section.button:
        # Inverted on the photograph: the brand's button colour is usually
        # dark, and dark on a dark photograph is a button nobody finds.
        button = (
            f'<mj-button href="{esc(section.button.url)}" css-class="mob-btn"'
            f' background-color="{kit.colors.on_primary}" color="{_on(kit, kit.colors.on_primary)}"'
            f' border-radius="{kit.button.radius}" inner-padding="14px 34px"'
            f' font-size="14px" font-weight="{kit.button.font_weight}"'
            f' letter-spacing="0.3px" text-transform="none">'
            f"{esc(section.button.label)}</mj-button>"
        )
    return f"""<mj-hero mode="fixed-height" height="{section.height}" background-width="600px"
         background-height="{section.height}" background-url="{esc(section.image_url)}"
         background-color="{backdrop}" padding="{padding}" vertical-align="top">
  {_eyebrow(kit, section.eyebrow, kit.colors.on_primary)}
  <mj-text css-class="hero-h1" color="{kit.colors.on_primary}"{_heading_font(kit)}
           font-size="{kit.type.hero_size}" line-height="{kit.type.hero_line_height}"
           letter-spacing="{kit.type.hero_tracking}" align="center" padding="0 0 16px">
    {esc(section.headline)}
  </mj-text>
  {body}
  {button}
</mj-hero>"""


def hero_text(section: HeroText, kit: BrandKit, _: list[Resolved]) -> str:
    """The opening message in type, on whatever surface it was given.

    Reads the kit's ordinary roles, so the band's colour and the colour of the
    words on it are decided by `on_surface` before this is called.
    """
    if section.art is not None and section.art.url:
        return _hero_art(section, kit)
    align = section.align
    eyebrow = _eyebrow(kit, section.eyebrow, kit.colors.muted).replace(
        'align="center"', f'align="{align}"'
    )
    body = (
        f'<mj-text color="{kit.colors.body}" font-size="{kit.type.body_size}"'
        f' line-height="1.5" align="{align}" padding="0 0 26px">'
        f"{esc(section.body)}</mj-text>"
        if section.body.strip()
        else ""
    )
    button = (
        _button(kit, section.button).replace("<mj-button ", f'<mj-button align="{align}" ', 1)
        if section.button
        else ""
    )
    return f"""<mj-section background-color="{kit.colors.bg}" padding="64px 40px 60px"
             css-class="mob-pad">
  <mj-column>
    {eyebrow}
    <mj-text css-class="hero-h1" color="{kit.colors.text}"{_heading_font(kit)}
             font-size="{kit.type.hero_size}" line-height="{kit.type.hero_line_height}"
             letter-spacing="{kit.type.hero_tracking}" align="{align}" padding="0 0 16px">
      {esc(section.headline)}
    </mj-text>
    {body}
    {button}
  </mj-column>
</mj-section>"""


def image_row(section: ImageRow, kit: BrandKit, _: list[Resolved]) -> str:
    """Photographs side by side, kept side by side on a phone.

    `mj-group` is what stops the columns stacking: two pictures that stack
    are two full-width pictures, which is the slideshow this block exists not
    to be. Four make a 2x2 — two rows of two — because four across on a phone
    is four postage stamps.

    A picture with no address is left out rather than drawn as a hole, and a
    row left with one picture is that picture at full width.
    """
    shown = [one for one in section.images if one.image_url.strip()]
    if not shown:
        return ""
    rows = [shown[:2], shown[2:]] if len(shown) == 4 else [shown]
    out: list[str] = []
    for index, row in enumerate(rows):
        width = f"{100 / len(row):.2f}%"
        columns = "".join(
            f'<mj-column width="{width}" padding="0 4px">'
            f'<mj-image src="{esc(one.image_url)}" alt="{esc(one.alt)}" padding="0" />'
            f"</mj-column>"
            for one in row
        )
        top = "40px" if index == 0 else "8px"
        bottom = "8px" if index < len(rows) - 1 else "40px"
        out.append(
            f'<mj-section background-color="{kit.colors.bg}" padding="{top} 18px {bottom}">'
            f"<mj-group>{columns}</mj-group></mj-section>"
        )
    return "\n".join(out)


def letter_text(section: LetterText, kit: BrandKit, _: list[Resolved]) -> str:
    """Words, with as little around them as possible."""
    align = section.align
    parts: list[str] = []
    if section.eyebrow.strip():
        parts.append(_eyebrow(kit, section.eyebrow, kit.colors.muted, "0 0 8px"))
    if section.heading.strip():
        parts.append(_heading(kit, section.heading, kit.colors.text))
    for paragraph in section.paragraphs:
        parts.append(
            f'<mj-text font-size="{kit.type.body_size}"'
            f' line-height="{kit.type.body_line_height}" color="{kit.colors.body}"'
            f' align="{align}" padding="0 10px 14px">{esc(paragraph)}</mj-text>'
        )
    if section.bullets:
        items = "".join(f'<li style="margin:0 0 6px">{esc(b)}</li>' for b in section.bullets)
        parts.append(
            f'<mj-text font-size="{kit.type.body_size}"'
            f' line-height="{kit.type.body_line_height}" color="{kit.colors.body}"'
            f' align="left" padding="0 10px 14px">'
            f'<ul style="margin:0;padding-left:20px">{items}</ul></mj-text>'
        )
    if section.button:
        parts.append(_button(kit, section.button, pill=True))
    return f"""<mj-section background-color="{kit.colors.bg}" padding="40px 40px 28px"
             css-class="mob-pad">
  <mj-column>{"".join(parts)}</mj-column>
</mj-section>"""


def _price(kit: BrandKit, product: Resolved) -> str:
    """Sale price beside what it was, when there is a was."""
    if product.compare_at:
        # The sale colour is the brand's accent, and an accent is chosen to
        # be looked at, not read: an olive measured 4:1 on white. Where it
        # does not clear the bar for text the price is set in the text
        # colour, a little heavier; the crossed-out figure beside it still
        # says it is reduced.
        reads = contrast_ratio(kit.colors.sale, kit.colors.bg) >= 4.5
        colour = kit.colors.sale if reads else kit.colors.text
        return (
            f'<span style="color:{colour};font-weight:{500 if reads else 600}">'
            f"{esc(product.price)}</span>"
            f' <span style="text-decoration:line-through;color:{kit.colors.was}">'
            f"{esc(product.compare_at)}</span>"
        )
    return esc(product.price)


# The most colour dots under one product. Past this a row of dots is a
# pattern, not a choice, and the rest are counted instead.
MAX_DOTS = 6


# A section that is about the colours shows more of them than a card does.
STRIP_DOTS = 18


def _swatches(
    kit: BrandKit, product: Resolved, *, small: bool = False, most: int = MAX_DOTS
) -> str:
    """Linked colour dots, or the colours' names where a dot would be a guess.

    A colour is read off the photograph of that colourway, and some
    photographs do not answer: a shot of a made bed came back brown for a
    colour the shop calls "Sky". So a dot is drawn only for a colour somebody
    is sure of, at most `MAX_DOTS` of them, and every other colourway is
    counted after them as "+N" — which is honest about how many there are
    without claiming to know what they look like. With no dot to draw the
    colours are named instead, which is still what a customer wants to know.
    """
    names = [name for name in getattr(product, "colour_names", []) if name]
    total = max(len(names), len(product.swatches))
    size = "11px" if small else kit.type.meta_size
    if not product.swatches:
        if len(names) < 2:
            return ""
        shown = " · ".join(names[: 3 if small else most])
        left = len(names) - (3 if small else most)
        more = f" +{left}" if left > 0 else ""
        return (
            f'<mj-text align="center" font-size="{size}"'
            f' color="{kit.colors.muted}" padding="0 0 10px">'
            f"{esc(shown + more)}</mj-text>"
        )
    # A white dot on a white card is an invisible dot.
    pale = {"#ffffff", "#fff", "#f4f2ee", "#fafafa"}
    across = 9 if small else 11

    def dot(hex_value: str, url: str) -> str:
        border = (
            f"border:1px solid {kit.colors.swatch_border};" if hex_value.lower() in pale else ""
        )
        return (
            f'<a href="{esc(url)}" style="display:inline-block;width:{across}px;'
            f"height:{across}px;border-radius:50%;background:{esc(hex_value)};"
            f'margin:0 2px;{border}"></a>'
        )

    dots = "".join(dot(hex_value, url) for hex_value, url in product.swatches[:most])
    left = total - min(len(product.swatches), most)
    more = (
        f'<span style="font-size:11px;color:{kit.colors.muted};padding-left:4px;'
        f'vertical-align:1px">+{left}</span>'
        if left > 0
        else ""
    )
    return (
        f'<mj-text align="center" css-class="swatches" padding="0 0 {6 if small else 10}px">'
        f"{dots}{more}</mj-text>"
    )


def _badge_pill(kit: BrandKit, text: str, align: str = "left", padding: str = "0 0 6px") -> str:
    """The badge as a small label, where it could not be drawn on the picture."""
    if not text.strip():
        return ""
    return (
        f'<mj-text align="{align}" padding="{padding}">'
        f'<span style="display:inline-block;background:{kit.colors.sale};'
        f"color:{kit.colors.button_text};padding:3px 8px;font-size:11px;"
        f'font-weight:600;letter-spacing:0.3px">{esc(text)}</span></mj-text>'
    )


def _tile_image(
    kit: BrandKit, product: Resolved, padding: str = "0 0 14px", badge: str = ""
) -> str:
    """The product photograph on the brand's tile colour, or nothing.

    `container-background-color` rather than a background on the column: the
    tile has to stop at the photograph, and the column now carries the card's
    words too.

    Nothing when the product has no photograph we could load. An image tag
    with no source is a grey box with a broken-picture mark in it; a card
    that is a name, a price and a button is still a card.

    The badge is drawn on the photograph itself when the email is built (see
    `services/image_guard.py`), because no mail client will position one
    thing over another. Where that could not be done there is no badge: a
    label floating over a card, attached to nothing, was worse than none.
    """
    if not (product.image_url or "").strip():
        return ""
    return (
        f'<mj-image css-class="product-img" container-background-color="{kit.colors.tile}"'
        f' src="{esc(product.image_url or "")}" alt="{esc(product.title)}"'
        f' href="{esc(product.url)}" padding="{padding}" />'
    )


def product_grid_2(section: ProductGrid2, kit: BrandKit, products: list[Resolved]) -> str:
    """Two products in a row, or one on its own — and one under the other
    on a phone.

    Each product is a single column holding its photograph, name, price and
    button, which is the only arrangement that survives stacking. Images in
    one row and details in another reads correctly at 600px and becomes
    image, image, name, name on a 375px screen.

    So: no `mj-group`. A group is precisely the instruction not to stack, and
    two 50% columns at 375px leave a button 167px wide to set `HANDLE NÅ` in,
    which it does one letter per line.
    """
    if not products:
        return ""
    single = len(products) == 1
    joined = bool(section.joiner.strip()) and len(products) == 2
    # A joiner needs a column of its own to sit in, and takes its width from
    # the two either side of it.
    width = "100%" if single else ("46%" if joined else "50%")

    cells: list[str] = []
    for index, p in enumerate(products):
        if joined and index == 1:
            cells.append(
                f'<mj-column width="8%" vertical-align="middle">'
                f'<mj-text align="center" font-size="22px"'
                f' color="{kit.colors.muted}" padding="0">'
                f"{esc(section.joiner)}</mj-text></mj-column>"
            )
        cells.append(
            f'<mj-column width="{width}" padding="0 8px">'
            f"{_tile_image(kit, p, badge=section.badge)}"
            f'<mj-text font-size="18px" line-height="1.3" letter-spacing="-0.3px"'
            f' color="{kit.colors.text}" align="center" padding="0 0 10px"'
            f' css-class="card-name" height="47px">{esc(p.title)}</mj-text>'
            f"{_swatches(kit, p) if section.products[0].show_swatches else ''}"
            f'<mj-text align="center" font-size="14px" color="{kit.colors.text}"'
            f' padding="0 0 20px">{_price(kit, p)}</mj-text>'
            f"{_action(kit, Button(label=section.button_label, url=p.url), CARD_ROOM)}"
            f"</mj-column>"
        )

    return f"""<mj-section background-color="{kit.colors.bg}" padding="24px 30px 0"
             css-class="mob-pad">
{"".join(cells)}
</mj-section>"""


def dark_banner_cta(section: DarkBannerCta, kit: BrandKit, _: list[Resolved]) -> str:
    """The closing band, in the brand's dark colour."""
    parts = [_eyebrow(kit, section.eyebrow, kit.colors.on_primary_muted, "0 0 10px")]
    italic = ' font-style="italic"' if kit.type.heading_italic else ""
    parts.append(
        f'<mj-text font-size="{kit.type.heading_size}"'
        f' line-height="{kit.type.heading_line_height}"{italic}{_heading_font(kit)}'
        f' letter-spacing="{kit.type.heading_tracking}" color="{kit.colors.on_primary}"'
        f' align="center" padding="0 0 14px">{esc(section.headline)}</mj-text>'
    )
    if section.body.strip():
        parts.append(
            f'<mj-text font-size="{kit.type.body_size}" line-height="1.6"'
            f' color="{kit.colors.on_primary_muted}" align="center" padding="0 0 20px">'
            f"{esc(section.body)}</mj-text>"
        )
    if section.code.strip():
        parts.append(
            f'<mj-text align="center" padding="0 0 20px">'
            f'<span style="display:inline-block;background:{kit.colors.bg};'
            f"color:{kit.colors.text};padding:12px 26px;font-size:18px;"
            f'letter-spacing:6px;font-weight:600">{esc(section.code)}</span></mj-text>'
        )
    if section.button:
        # White on the dark band, for the same reason as the hero.
        style = kit.button
        radius = style.radius
        parts.append(
            f'<mj-button href="{esc(section.button.url)}" css-class="mob-btn"'
            f' background-color="{kit.colors.on_primary}" color="{_on(kit, kit.colors.on_primary)}"'
            f' border-radius="{radius}" inner-padding="{style.closing_inner_padding}"'
            f' font-size="{style.font_size}" font-weight="{style.font_weight}"'
            f' letter-spacing="{style.letter_spacing}"'
            f' text-transform="{"uppercase" if style.uppercase else "none"}">'
            f"{esc(section.button.label)}</mj-button>"
        )
    return f"""<mj-section background-color="{kit.colors.primary}" padding="44px 40px 48px"
             css-class="mob-pad">
  <mj-column>{"".join(parts)}</mj-column>
</mj-section>"""


def usp_row(_: UspRow, kit: BrandKit, __: list[Resolved]) -> str:
    if not kit.usps:
        return ""
    width = f"{100 / len(kit.usps):.2f}%"
    columns = "".join(
        f'<mj-column width="{width}"><mj-text font-size="12px" align="center"'
        f' color="{kit.colors.muted}"><strong style="font-weight:600">{esc(u.lead)}</strong>'
        f"<br />{esc(u.detail)}</mj-text></mj-column>"
        for u in kit.usps
    )
    return f"""<mj-section background-color="{kit.colors.tile}" padding="26px 20px">
  <mj-group>{columns}</mj-group>
</mj-section>"""


def _footer_extras(kit: BrandKit) -> str:
    """The categories, the social accounts and the contact line, when known.

    Set as type, like everything else here: an icon set is one more thing to
    host, and a row of five logos nobody can tell apart at 16px is worse than
    the word "Instagram".
    """

    def row(links: list[Any], *, size: str, gap: str, padding: str) -> str:
        joined = gap.join(
            f'<a href="{esc(link.url)}" style="color:{kit.colors.on_primary};'
            f'text-decoration:none">{esc(link.label)}</a>'
            for link in links
        )
        return (
            f'<mj-text align="center" color="{kit.colors.on_primary}" font-size="{size}"'
            f' line-height="2" padding="{padding}">{joined}</mj-text>'
        )

    parts: list[str] = []
    if kit.footer_nav:
        parts.append(
            row(kit.footer_nav, size="13px", gap=" &nbsp;&nbsp;·&nbsp;&nbsp; ", padding="0 0 12px")
        )
    if kit.socials:
        parts.append(row(kit.socials, size="12px", gap=" &nbsp;·&nbsp; ", padding="0 0 12px"))
    if kit.contact.strip():
        parts.append(
            f'<mj-text align="center" color="{kit.colors.on_primary_muted}" font-size="12px"'
            f' padding="0 0 14px">{esc(kit.contact)}</mj-text>'
        )
    return "".join(parts)


def _footer_palette(kit: BrandKit) -> BrandKit:
    """The kit the footer is drawn with: the band that suits the brand's logo.

    A brand with a mark drawn for dark surfaces gets the dark band and that
    mark. A brand with only its ordinary logo — dark, usually, made for a
    white page — used to get the dark band anyway and the logo on a white
    plate in the middle of it, which read as a sticker. It gets a pale band
    instead, and its logo straight on it: the footer changes colour, not the
    logo.

    Done by handing the block different roles rather than by branching on
    colours inside it, like every other surface.
    """
    if kit.logo_on_dark_url or not kit.logo_url:
        return kit
    colours = kit.colors.model_copy(
        update={
            "primary": kit.colors.tile,
            "on_primary": kit.colors.text,
            "on_primary_muted": kit.colors.muted,
            "on_primary_faint": kit.colors.faint,
        }
    )
    return kit.model_copy(update={"colors": colours})


def footer(section: Footer, kit: BrandKit, __: list[Resolved]) -> str:
    kit = _footer_palette(kit)
    extras = _footer_extras(kit) if section.style == "full" else ""
    links = ""
    if kit.footer_links:
        joined = " &nbsp;·&nbsp; ".join(
            f'<a href="{esc(link.url)}" style="color:{kit.colors.on_primary_muted};'
            f'text-decoration:none">{esc(link.label)}</a>'
            for link in kit.footer_links
        )
        links = (
            f'<mj-text align="center" color="{kit.colors.on_primary_muted}"'
            f' font-size="12px" padding="0 0 14px">{joined}</mj-text>'
        )
    # The brand's own mark when it has one drawn for a dark surface. Failing
    # that, its ordinary mark on a band pale enough to read it on — see
    # `_footer_palette`, which has already chosen that band by this point.
    #
    # The name as type is the last resort rather than the second, which is a
    # change: it was the fallback for every brand without a monochrome mark,
    # which is most of them.
    if kit.logo_on_dark_url:
        mark = (
            f'<mj-image src="{esc(kit.logo_on_dark_url)}" alt="{esc(kit.name)}"'
            f' width="{kit.logo_width}" href="{esc(kit.site_url)}"'
            f' padding="0 0 14px" />'
        )
    elif kit.logo_url:
        mark = (
            f'<mj-image src="{esc(kit.logo_url)}" alt="{esc(kit.name)}"'
            f' width="{kit.logo_width}" href="{esc(kit.site_url)}"'
            f' padding="0 0 14px" />'
        )
    else:
        mark = (
            f'<mj-text align="center" color="{kit.colors.on_primary}" font-size="15px"'
            f' letter-spacing="3px" padding="0 0 14px">{esc(kit.name.upper())}</mj-text>'
        )
    return f"""<mj-section background-color="{kit.colors.primary}" padding="34px 40px">
  <mj-column>
    {mark}
    {extras}
    {links}
    <mj-text align="center" color="{kit.colors.on_primary_faint}" font-size="11px"
             line-height="1.6">
      {esc(kit.footer_note)}<br />
      <a href="{{unsubscribe_url}}" style="color:{kit.colors.on_primary_faint}">Unsubscribe</a>
      · <a href="{{view_in_browser_url}}"
           style="color:{kit.colors.on_primary_faint}">View in browser</a><br />{esc(kit.legal)}
    </mj-text>
  </mj-column>
</mj-section>"""


def _action(kit: BrandKit, button: Button, room: int, *, align: str = "center") -> str:
    """A button where its label fits on one line in `room` pixels, a link where not.

    A card a third of the email wide has about 150 pixels for its button, and
    "SE HOTELLPUTETREKKET" in a brand's tracked capitals does not fit in them
    at any setting: it broke across three lines on a phone, mid-word. A
    label that cannot be a one-line button is an underlined link, which
    wraps like the sentence it is.
    """
    *_, fits = _fitted(kit.button, button.label, room)
    if fits:
        return _button(kit, button, width="100%", room=room)
    return (
        f'<mj-text align="{align}" font-size="13px" padding="0 0 4px">'
        f'<a href="{esc(button.url)}" style="color:{kit.colors.text};'
        f'text-decoration:underline">{esc(button.label)}</a></mj-text>'
    )


# What a card's button has to fit in, by how many cards share the row.
CARD_ROOM = 230
COMPACT_CARD_ROOM = 150
FEATURE_ROOM = 200


def _card(kit: BrandKit, product: Resolved, label: str, *, compact: bool = False) -> str:
    """Name, swatches, price, button — the unit every grid is made of.

    The name is held at two lines' height whether it needs one or two. Email
    columns size to their own content, so without it a one-word product sits
    beside a two-line one and their buttons land at different heights — the
    single thing that most makes a grid look unfinished.
    """
    name_size = "15px" if compact else "18px"
    two_lines = "39px" if compact else "47px"
    return (
        f'<mj-text font-size="{name_size}" line-height="1.3" letter-spacing="-0.3px"'
        f' color="{kit.colors.text}" align="center" padding="0 0 8px"'
        f' css-class="card-name" height="{two_lines}">'
        f"{esc(product.title)}</mj-text>"
        f"{_swatches(kit, product)}"
        f'<mj-text align="center" font-size="14px" color="{kit.colors.text}"'
        f' padding="0 0 16px">{_price(kit, product)}</mj-text>'
        + _action(
            kit,
            Button(label=label, url=product.url),
            COMPACT_CARD_ROOM if compact else CARD_ROOM,
        )
    )


def offer_recap(section: OfferRecap, kit: BrandKit, _: list[Resolved]) -> str:
    """The offer restated quietly under the hero.

    A reader who scrolled past the hero has no idea what the email is for.
    """
    return f"""<mj-section background-color="{kit.colors.bg}" padding="34px 40px 0"
             css-class="mob-pad">
  <mj-column>
    {_eyebrow(kit, section.eyebrow, kit.colors.text, "0 0 8px")}
    <mj-text align="center" color="{kit.colors.faint}" font-size="16px"
             padding="0 0 6px">{esc(section.detail)}</mj-text>
  </mj-column>
</mj-section>"""


def section_intro(section: SectionIntro, kit: BrandKit, _: list[Resolved]) -> str:
    body = (
        f'<mj-text font-size="{kit.type.body_size}"'
        f' line-height="{kit.type.body_line_height}" color="{kit.colors.body}"'
        f' align="center" padding="0 10px">{esc(section.body)}</mj-text>'
        if section.body.strip()
        else ""
    )
    return f"""<mj-section background-color="{kit.colors.bg}" padding="56px 30px 8px"
             css-class="mob-pad">
  <mj-column>
    {_eyebrow(kit, section.eyebrow, kit.colors.muted, "0 0 8px")}
    {_heading(kit, section.heading, kit.colors.text) if section.heading.strip() else ""}
    {body}
  </mj-column>
</mj-section>"""


def product_grid_3(section: ProductGrid3, kit: BrandKit, products: list[Resolved]) -> str:
    """Three across at 600px, three down on a phone. See `product_grid_2`."""
    if not products:
        return ""
    width = f"{100 / len(products):.2f}%"
    cells = "".join(
        f'<mj-column width="{width}" padding="0 6px">'
        f"{_tile_image(kit, p, '0 0 12px', section.badge)}"
        f"{_card(kit, p, section.button_label, compact=True)}</mj-column>"
        for p in products
    )
    return f"""<mj-section background-color="{kit.colors.bg}" padding="20px 26px 0"
             css-class="mob-pad">
{cells}
</mj-section>"""


def _beside(section: Any, image: str, words: str) -> tuple[tuple[str, str], str]:
    """Two halves in the order a phone stacks them, and how a desktop lays them out.

    A phone shows the columns one under another in the order they are
    written, so that order is the design's `mobile_order`. Which side the
    picture sits on at full width is a separate choice, and where the two
    disagree the row is laid out right to left — each column still reads
    left to right. A client that ignores the direction shows the phone's
    order side by side, which is a layout, not a fault.
    """
    first_is_image = getattr(section, "mobile_order", "image") == "image"
    order = (image, words) if first_is_image else (words, image)
    image_on_left = section.image_side == "left"
    return order, "" if first_is_image == image_on_left else ' direction="rtl"'


def product_feature(section: ProductFeature, kit: BrandKit, products: list[Resolved]) -> str:
    """Image one side, words the other.

    Alternating the side down a long email is most of what stops a sequence
    of product sections reading as a spreadsheet, so it is a prop.
    """
    if not products:
        return ""
    product = products[0]
    if not (product.image_url or "").strip():
        # Half a band of nothing beside the words is the grey box by another
        # name. Without its photograph this is a card, so it is drawn as one.
        return f"""<mj-section background-color="{kit.colors.bg}" padding="24px 40px 0"
             css-class="mob-pad">
  <mj-column>{_card(kit, product, section.button_label)}</mj-column>
</mj-section>"""
    image = (
        f'<mj-column width="52%" vertical-align="middle"'
        f' background-color="{kit.colors.tile}">'
        f'<mj-image css-class="product-img" src="{esc(product.image_url or "")}"'
        f' alt="{esc(product.title)}" href="{esc(product.url)}" /></mj-column>'
    )
    pad = "0 0 0 24px" if section.image_side == "left" else "0 24px 0 0"
    italic = ' font-style="italic"' if kit.type.heading_italic else ""
    words = (
        f'<mj-column width="48%" vertical-align="middle" padding="{pad}">'
        f'<mj-text font-size="22px"{italic}{_heading_font(kit)} letter-spacing="-0.6px"'
        f' color="{kit.colors.text}" align="left" padding="16px 0 10px">'
        f"{esc(section.heading or product.title)}</mj-text>"
        f'<mj-text font-size="{kit.type.meta_size}" color="{kit.colors.muted}"'
        f' align="left" padding="0 0 10px">{esc(section.body)}</mj-text>'
        f'<mj-text align="left" font-size="14px" color="{kit.colors.text}"'
        f' padding="0 0 18px">{_price(kit, product)}</mj-text>'
        + _action(
            kit, Button(label=section.button_label, url=product.url), FEATURE_ROOM, align="left"
        ).replace("<mj-button ", '<mj-button align="left" padding="0" ', 1)
        + "</mj-column>"
    )
    order, direction = _beside(section, image, words)
    return (
        f'<mj-section background-color="{kit.colors.bg}" padding="10px 38px 0"{direction}'
        f' css-class="mob-pad">{"".join(order)}</mj-section>'
    )


def photo_panel(section: PhotoPanel, kit: BrandKit, _: list[Resolved]) -> str:
    """A photograph one side, a message the other. Nothing without the photograph."""
    if not section.image_url.strip():
        return ""
    image = (
        f'<mj-column width="50%" vertical-align="middle">'
        f'<mj-image src="{esc(section.image_url)}" alt="{esc(section.heading)}" padding="0" />'
        f"</mj-column>"
    )
    pad = "0 0 0 26px" if section.image_side == "left" else "0 26px 0 0"
    italic = ' font-style="italic"' if kit.type.heading_italic else ""
    eyebrow = _eyebrow(kit, section.eyebrow, kit.colors.muted, "14px 0 8px").replace(
        'align="center"', 'align="left"'
    )
    body = (
        f'<mj-text font-size="{kit.type.meta_size}" line-height="{kit.type.body_line_height}"'
        f' color="{kit.colors.body}" align="left" padding="0 0 16px">{esc(section.body)}</mj-text>'
        if section.body.strip()
        else ""
    )
    button = (
        # No side padding: `mj-button` brings 25px of its own, which both
        # took fifty pixels from a narrow column and set the button in from
        # the left edge of the words above it.
        _button(kit, section.button, room=PANEL_BUTTON_ROOM).replace(
            "<mj-button ", '<mj-button align="left" padding="6px 0 0" ', 1
        )
        if section.button
        else ""
    )
    words = (
        f'<mj-column width="50%" vertical-align="middle" padding="{pad}">'
        f"{eyebrow}"
        f'<mj-text font-size="24px"{italic}{_heading_font(kit)} letter-spacing="-0.6px"'
        f' line-height="1.2" color="{kit.colors.text}" align="left" padding="0 0 10px">'
        f"{esc(section.heading)}</mj-text>"
        f"{body}{button}</mj-column>"
    )
    order, direction = _beside(section, image, words)
    return (
        f'<mj-section background-color="{kit.colors.bg}" padding="28px 30px"{direction}'
        f' css-class="mob-pad">{"".join(order)}</mj-section>'
    )


# The words' half of a photo panel: 600 wide, 30 either side, two columns,
# 26 between the picture and the words.
PANEL_BUTTON_ROOM = 244

# What each mark is drawn as. Characters every mail client's own fonts carry.
_TILE_MARKS = {"check": "\u2713", "star": "\u2605", "heart": "\u2665", "spark": "\u2726"}


def feature_tiles(section: FeatureTiles, kit: BrandKit, _: list[Resolved]) -> str:
    """Facts under marks: across one row, or as cards two by two."""
    titles = [title for title in section.titles if title.strip()]
    if len(titles) < 2:
        return ""
    details = [*section.details, "", "", "", ""]

    def mark(index: int) -> str:
        if section.mark == "none":
            return ""
        glyph = f"{index + 1:02d}" if section.mark == "number" else _TILE_MARKS[section.mark]
        return _roundel(glyph, kit.colors.text)

    def tile(index: int, title: str) -> str:
        detail = (
            f'<mj-text align="center" font-size="12px" line-height="1.5"'
            f' color="{kit.colors.muted}" padding="0 6px">{esc(details[index])}</mj-text>'
            if details[index].strip()
            else ""
        )
        return (
            f"{mark(index)}"
            f'<mj-text align="center" font-size="14px" color="{kit.colors.text}"'
            f' padding="0 6px 4px"><strong style="font-weight:600">{esc(title)}</strong>'
            f"</mj-text>{detail}"
        )

    heading = (
        f'<mj-section background-color="{kit.colors.bg}" padding="40px 30px 0"'
        f' css-class="mob-pad"><mj-column>'
        f"{_heading(kit, section.heading, kit.colors.text, '0 0 6px')}</mj-column></mj-section>"
        if section.heading.strip()
        else ""
    )
    if section.layout == "grid":
        rows: list[str] = []
        for start in range(0, len(titles), 2):
            cells = "".join(
                f'<mj-column width="50%" padding="6px"'
                f' inner-background-color="{kit.colors.tile}" inner-border-radius="10px">'
                f'<mj-spacer height="18px" />{tile(start + offset, title)}'
                f'<mj-spacer height="18px" /></mj-column>'
                for offset, title in enumerate(titles[start : start + 2])
            )
            rows.append(
                f'<mj-section background-color="{kit.colors.bg}" padding="0 24px"'
                f' css-class="mob-pad"><mj-group>{cells}</mj-group></mj-section>'
            )
        pad = f'<mj-section background-color="{kit.colors.bg}" padding="12px 0"></mj-section>'
        return heading + pad + "".join(rows) + pad
    width = f"{100 / len(titles):.2f}%"
    columns = "".join(
        f'<mj-column width="{width}" padding="0 4px">{tile(index, title)}</mj-column>'
        for index, title in enumerate(titles)
    )
    # Two stay side by side on a phone. Three do not fit there: a third of
    # 375 pixels broke "Bambusviskose" across two lines mid-word, so three or
    # more are one under another on a phone and a row everywhere else.
    held = f"<mj-group>{columns}</mj-group>" if len(titles) <= 2 else columns
    return (
        f"{heading}"
        f'<mj-section background-color="{kit.colors.bg}" padding="28px 20px 32px">'
        f"{held}</mj-section>"
    )


def lifestyle_image(section: LifestyleImage, kit: BrandKit, _: list[Resolved]) -> str:
    """A photograph on its own, or nothing at all.

    Nothing at all when there is no photograph: an `mj-image` with an empty
    `src` renders as a coloured rectangle the height of its padding, and the
    design critic read one of those as "the centre tile is an empty beige
    block, so the grid reads as a mistake". A band that cannot show its
    picture has no reason to exist, and dropping it is better than a hole —
    the rest of the email still reads.
    """
    if not section.image_url.strip():
        return ""
    href = f' href="{esc(section.url)}"' if section.url else ""
    return f"""<mj-section background-color="{kit.colors.bg}" padding="56px 22px 0"
             css-class="mob-pad">
  <mj-column>
    <mj-image src="{esc(section.image_url)}" alt="{esc(section.alt)}"{href} />
  </mj-column>
</mj-section>"""


def _code_markup(kit: BrandKit, code: str, on_dark: bool) -> str:
    """The code, set large enough to read aloud down a phone."""
    bg = kit.colors.bg if on_dark else kit.colors.tile
    return (
        f'<mj-text align="center" padding="0 0 20px">'
        f'<span style="display:inline-block;background:{bg};color:{kit.colors.text};'
        f'padding:12px 26px;font-size:18px;letter-spacing:6px;font-weight:600">'
        f"{esc(code)}</span></mj-text>"
    )


def code_box(section: CodeBox, kit: BrandKit, _: list[Resolved]) -> str:
    surface = kit.colors.primary if section.on_dark else kit.colors.bg
    label_colour = kit.colors.on_primary_muted if section.on_dark else kit.colors.muted
    label = (
        f'<mj-text align="center" font-size="{kit.type.meta_size}"'
        f' color="{label_colour}" padding="0 0 10px">{esc(section.label)}</mj-text>'
        if section.label.strip()
        else ""
    )
    return f"""<mj-section background-color="{surface}" padding="24px 40px 4px"
             css-class="mob-pad">
  <mj-column>{label}{_code_markup(kit, section.code, section.on_dark)}</mj-column>
</mj-section>"""


def numbered_steps(section: NumberedSteps, kit: BrandKit, _: list[Resolved]) -> str:
    """Stacked on the page, or circles across a dark band.

    Both shapes appear in the references and they are not interchangeable:
    the band is a mechanic being explained, the list is an instruction.
    """
    if section.style == "band":
        width = f"{100 / len(section.steps):.2f}%"
        columns = "".join(
            f'<mj-column width="{width}">'
            f'<mj-text align="center" color="{kit.colors.on_primary}" padding="0 0 8px">'
            f'<span style="display:inline-block;width:30px;height:30px;line-height:30px;'
            f"border-radius:50%;border:1px solid {kit.colors.on_primary_muted};"
            f'font-size:12px">{index + 1:02d}</span></mj-text>'
            f'<mj-text align="center" font-size="12px"'
            f' color="{kit.colors.on_primary_muted}" line-height="1.5">'
            f"{esc(step)}</mj-text></mj-column>"
            for index, step in enumerate(section.steps)
        )
        heading = (
            _heading(kit, section.heading, kit.colors.on_primary, "0 0 22px")
            if section.heading.strip()
            else ""
        )
        return f"""<mj-section background-color="{kit.colors.primary}" padding="40px 30px 0">
  <mj-column>{heading}</mj-column>
</mj-section>
<mj-section background-color="{kit.colors.primary}" padding="0 30px 44px">
  <mj-group>{columns}</mj-group>
</mj-section>"""

    if section.style == "cards":
        titles = [*section.titles, "", "", "", ""]
        heading = (
            f'<mj-section background-color="{kit.colors.bg}" padding="40px 30px 6px"'
            f' css-class="mob-pad"><mj-column>'
            f"{_heading(kit, section.heading, kit.colors.text, '0 0 6px')}"
            f"</mj-column></mj-section>"
            if section.heading.strip()
            else ""
        )
        cards = "".join(
            f'<mj-section background-color="{kit.colors.bg}" padding="6px 24px"'
            f' css-class="mob-pad"><mj-column inner-background-color="{kit.colors.tile}"'
            f' inner-border-radius="10px" padding="0">'
            f'<mj-text align="left" color="{kit.colors.text}" padding="22px 26px 6px">'
            f'<span style="font-size:30px;letter-spacing:-1px">{index + 1:02d}</span>'
            + (
                f'&nbsp;&nbsp;<span style="font-size:12px;letter-spacing:1.5px;'
                f'text-transform:uppercase">{esc(titles[index])}</span>'
                if titles[index].strip()
                else ""
            )
            + f"</mj-text>"
            f'<mj-text align="left" color="{kit.colors.body}" font-size="{kit.type.body_size}"'
            f' line-height="{kit.type.body_line_height}" padding="0 26px 24px">'
            f"{esc(step)}</mj-text></mj-column></mj-section>"
            for index, step in enumerate(section.steps)
        )
        end = f'<mj-section background-color="{kit.colors.bg}" padding="14px 0"></mj-section>'
        return heading + cards + end

    # Centred, like the heading over them and the email around them: a
    # ragged-left list under a centred headline is two layouts in one band.
    rows = "".join(
        f'<mj-text align="center" color="{kit.colors.body}"'
        f' font-size="{kit.type.body_size}" padding="0 0 12px">'
        f'<span style="display:inline-block;width:22px;height:22px;line-height:22px;'
        f"border-radius:50%;background:{kit.colors.text};color:{kit.colors.bg};"
        f'text-align:center;font-size:11px;margin-right:10px">{index + 1}</span>'
        f"{esc(step)}</mj-text>"
        for index, step in enumerate(section.steps)
    )
    heading = _heading(kit, section.heading, kit.colors.text) if section.heading.strip() else ""
    return f"""<mj-section background-color="{kit.colors.bg}" padding="34px 44px 10px"
             css-class="mob-pad">
  <mj-column>{heading}{rows}</mj-column>
</mj-section>"""


def swatch_strip(section: SwatchStrip, kit: BrandKit, products: list[Resolved]) -> str:
    if not products:
        return ""
    body = (
        f'<mj-text align="center" font-size="{kit.type.meta_size}"'
        f' color="{kit.colors.muted}" padding="0 0 14px">{esc(section.body)}</mj-text>'
        if section.body.strip()
        else ""
    )
    heading = (
        _heading(kit, section.heading, kit.colors.text, "0 0 10px")
        if section.heading.strip()
        else ""
    )
    # The colours are the block. With none to show — a product in one colour,
    # or colours nobody could read off a photograph or name — what is left is
    # a heading promising a range over an empty band, which the design critic
    # read, correctly, as content that failed to load.
    colours = _swatches(kit, products[0], most=STRIP_DOTS)
    if not colours:
        return ""
    return f"""<mj-section background-color="{kit.colors.tile}" padding="34px 40px"
             css-class="mob-pad">
  <mj-column>{heading}{body}{colours}</mj-column>
</mj-section>"""


def product_card_stack(section: ProductCardStack, kit: BrandKit, products: list[Resolved]) -> str:
    """One product per row: photograph one side, name, price and link the other.

    A sale needs every price legible, and three columns of struck-through
    numbers is not legible. It does not need a screen per product either,
    which is what a full-width photograph over its caption cost on a phone:
    the picture and the words share the row, kept side by side at any width.
    """
    out: list[str] = []
    for product in products:
        words = (
            f"{_badge_pill(kit, section.badge, 'left', '0 0 8px')}"
            f'<mj-text align="left" font-size="16px" line-height="1.3" letter-spacing="-0.2px"'
            f' color="{kit.colors.text}" padding="0 0 6px">{esc(product.title)}</mj-text>'
            f"{_swatches(kit, product).replace('align="center"', 'align="left"')}"
            f'<mj-text align="left" font-size="14px" color="{kit.colors.text}"'
            f' padding="0 0 10px">{_price(kit, product)}</mj-text>'
            f'<mj-text align="left" font-size="12px" letter-spacing="1.2px"'
            f' text-transform="uppercase" padding="0">'
            f'<a href="{esc(product.url)}" style="color:{kit.colors.text}">'
            f"{esc(section.link_label)} &#8594;</a></mj-text>"
        )
        if (product.image_url or "").strip():
            cells = (
                f'<mj-column width="42%" vertical-align="middle">'
                f'<mj-image css-class="product-img"'
                f' container-background-color="{kit.colors.tile}"'
                f' src="{esc(product.image_url)}" alt="{esc(product.title)}"'
                f' href="{esc(product.url)}" padding="0" /></mj-column>'
                f'<mj-column width="58%" vertical-align="middle" padding="0 0 0 18px">'
                f"{words}</mj-column>"
            )
            body = f"<mj-group>{cells}</mj-group>"
        else:
            body = f"<mj-column>{words}</mj-column>"
        out.append(
            f'<mj-section background-color="{kit.colors.bg}" padding="14px 30px 0"'
            f' css-class="mob-pad">{body}</mj-section>'
        )
    if out:
        out.append(f'<mj-section background-color="{kit.colors.bg}" padding="10px 0"></mj-section>')
    return "\n".join(out)


# A card in a two-across grid on a phone: 375 wide, 20 either side, two
# columns, 6 either side of each card.
def grouped_product_grid(
    section: GroupedProductGrid, kit: BrandKit, products: list[Resolved]
) -> str:
    """Small cards two across, on a phone as well, under a heading per group.

    Turns a wall of near-identical products into a few short decisions,
    which is the only thing that makes a sixty-SKU clearance readable.

    `mj-group` holds the pair together at 375px. Without it six products were
    six screens: each card took the full width of the phone and its
    photograph with it. A card is half a screen wide and says three things —
    what, how much, and a quiet link; the email's one button is elsewhere.

    Products arrive flat in group order and are sliced back out here, so a
    block that takes groups needs no second resolution path.
    """
    label = section.button_label.strip()
    out: list[str] = []
    cursor = 0

    def action(product: Resolved) -> str:
        """A small link, never a button.

        Six cards with a filled button each were six calls to action shouting
        over the one the email is built around. The card itself is the thing
        to press — its photograph and its name both go to the product — and
        what is left is a quiet line saying so.
        """
        if not label:
            return ""
        return (
            f'<mj-text align="center" font-size="12px" padding="0">'
            f'<a href="{esc(product.url)}" style="color:{kit.colors.muted};'
            f'text-decoration:underline">{esc(label)}</a></mj-text>'
        )

    def card(product: Resolved, width: str = "50%") -> str:
        return (
            f'<mj-column width="{width}" padding="0 6px 18px" vertical-align="top">'
            f"{_tile_image(kit, product, '0', section.badge)}"
            f'<mj-text align="center" font-size="13px" line-height="1.3"'
            f' color="{kit.colors.text}" padding="8px 2px 3px">'
            f'<a href="{esc(product.url)}" style="color:{kit.colors.text};'
            f'text-decoration:none">{esc(product.title)}</a></mj-text>'
            f"{_swatches(kit, product, small=True)}"
            f'<mj-text align="center" font-size="13px" padding="0 0 6px">'
            f"{_price(kit, product)}</mj-text>"
            f"{action(product)}</mj-column>"
        )

    # One card size for the whole grid. Three across only when every group
    # divides into threes; a row of three small cards over rows of two large
    # ones is two grids that happen to touch.
    sizes = [len(group.products) for group in section.groups if group.products]
    threes = bool(sizes) and all(size % 3 == 0 for size in sizes) and len(products) == sum(sizes)

    for group in section.groups:
        taken = products[cursor : cursor + len(group.products)]
        cursor += len(group.products)
        if not taken:
            continue
        # A group with no heading is a continuation of the one above it —
        # the fifth and sixth of six — and gets no empty band over it.
        if group.heading.strip():
            out.append(
                f'<mj-section background-color="{kit.colors.bg}" padding="36px 30px 14px"'
                f' css-class="mob-pad"><mj-column>'
                f"{_heading(kit, group.heading, kit.colors.text, '0 0 4px')}"
                f"</mj-column></mj-section>"
            )
        if threes:
            # Rows of three, on a phone as well: two and one left over reads
            # as a card that went missing.
            for start in range(0, len(taken), 3):
                cells = "".join(card(product, "33.33%") for product in taken[start : start + 3])
                out.append(
                    f'<mj-section background-color="{kit.colors.bg}" padding="0 24px"'
                    f' css-class="mob-grid"><mj-group>{cells}</mj-group></mj-section>'
                )
            continue
        for start in range(0, len(taken), 2):
            pair = taken[start : start + 2]
            cells = "".join(card(product) for product in pair)
            if len(pair) == 1:
                # Half a row, held at half width and set in the middle: on
                # its own it would be one card the size of two, and against
                # the left edge it reads as a card that went missing.
                gap = '<mj-column width="25%"><mj-spacer height="1px" /></mj-column>'
                cells = gap + cells + gap
            out.append(
                f'<mj-section background-color="{kit.colors.bg}" padding="0 24px"'
                f' css-class="mob-grid"><mj-group>{cells}</mj-group></mj-section>'
            )
    return "\n".join(out)


def closing_cta(section: ClosingCta, kit: BrandKit, _: list[Resolved]) -> str:
    """The last ask, on the page background rather than a dark band."""
    parts = [_heading(kit, section.heading, kit.colors.text, "0 0 14px")]
    if section.body.strip():
        parts.append(
            f'<mj-text font-size="{kit.type.body_size}"'
            f' line-height="{kit.type.body_line_height}" color="{kit.colors.body}"'
            f' align="center" padding="0 0 22px">{esc(section.body)}</mj-text>'
        )
    if section.code.strip():
        parts.append(_code_markup(kit, section.code, on_dark=False))
    if section.button:
        parts.append(_button(kit, section.button, pill=section.pill))
    return f"""<mj-section background-color="{kit.colors.bg}" padding="34px 40px 56px"
             css-class="mob-pad">
  <mj-column>{"".join(parts)}</mj-column>
</mj-section>"""


def _roundel(glyph: str, color: str) -> str:
    """A mark set in a ring, so it reads as an icon and not as a stray character.

    A bare tick over a line of type floated: nothing held it to the words
    under it, and at 18px it was a typo. A ring the size of a fingertip gives
    it a shape of its own, in the one colour it is given.
    """
    return (
        f'<mj-text align="center" color="{color}" padding="0 0 10px">'
        f'<span style="display:inline-block;width:34px;height:34px;line-height:34px;'
        f"border-radius:50%;border:1px solid {color};font-size:14px;"
        f'text-align:center">{glyph}</span></mj-text>'
    )


def _mark(glyph: str, color: str) -> str:
    """The brand's character if it has one, otherwise a hairline rule."""
    if glyph.strip():
        return _roundel(esc(glyph), color)
    return (
        f'<mj-divider border-width="1px" border-color="{color}" width="22px"'
        f' padding="4px 0 12px" />'
    )


def icon_usp_row(section: IconUspRow, kit: BrandKit, _: list[Resolved]) -> str:
    """The reassurance row with a mark above each claim.

    The mark is type or a rule, never an image. An icon set would be one more
    asset to source per brand, and a row of broken images is worse than none.
    """
    if not kit.usps:
        return ""
    surface = kit.colors.primary if section.on_dark else kit.colors.tile
    lead = kit.colors.on_primary if section.on_dark else kit.colors.text
    detail = kit.colors.on_primary_muted if section.on_dark else kit.colors.muted
    width = f"{100 / len(kit.usps):.2f}%"
    columns = "".join(
        f'<mj-column width="{width}">'
        f"{_mark(u.glyph, detail)}"
        f'<mj-text align="center" font-size="12px" color="{lead}" padding="0 0 2px">'
        f'<strong style="font-weight:600">{esc(u.lead)}</strong></mj-text>'
        f'<mj-text align="center" font-size="11px" color="{detail}">'
        f"{esc(u.detail)}</mj-text></mj-column>"
        for u in kit.usps
    )
    return f"""<mj-section background-color="{surface}" padding="30px 20px">
  <mj-group>{columns}</mj-group>
</mj-section>"""


def _figure(value: float, language: str) -> str:
    """A score as the shop's own language writes a decimal. Never rounded."""
    text = f"{value:g}"
    return text if language.lower().startswith("en") else text.replace(".", ",")


def _counted(count: int, language: str) -> str:
    grouped = f"{count:,}"
    return grouped if language.lower().startswith("en") else grouped.replace(",", "\xa0")


def rating_row(section: RatingRow, kit: BrandKit, _: list[Resolved]) -> str:
    """The shop's published rating, as proof. Nothing where it publishes none.

    Both figures are the kit's, read off the shop's own pages; the section
    carries only the words round them. A rating that belongs to one product
    says which.
    """
    rating = kit.rating
    if rating is None or rating.count <= 0:
        return ""
    on = on_surface(kit, section.surface)
    ground = on.colors.bg
    link = esc(rating.source or kit.site_url)
    score = (
        '<span style="font-size:15px;vertical-align:6px;padding-right:6px">&#9733;</span>'
        f"{_figure(rating.value, kit.language)}"
        f'<span style="font-size:15px;color:{on.colors.muted}"> / {rating.best:g}</span>'
    )
    caption = " ".join(
        [_counted(rating.count, kit.language), section.word_for_reviews.strip()]
    ).strip()
    note = (
        f'<mj-text align="center" font-size="{kit.type.body_size}" color="{on.colors.body}"'
        f' padding="12px 20px 0">{esc(section.note)}</mj-text>'
        if section.note.strip()
        else ""
    )
    subject = (
        f'<mj-text align="center" font-size="12px" color="{on.colors.muted}" padding="4px 0 0">'
        f"{esc(rating.subject)}</mj-text>"
        if rating.subject
        else ""
    )
    heading = (
        _eyebrow(on, section.eyebrow, on.colors.muted, "0 0 10px")
        if section.eyebrow.strip()
        else ""
    )
    return f"""<mj-section background-color="{ground}" padding="30px 30px" css-class="mob-pad">
  <mj-column>
    {heading}
    <mj-text align="center" font-size="34px" line-height="1.1" color="{on.colors.text}"
             padding="0 0 6px"><a href="{link}"
             style="color:{on.colors.text};text-decoration:none">{score}</a></mj-text>
    <mj-text align="center" font-size="{kit.type.meta_size}" color="{on.colors.body}"
             padding="0">{esc(caption)}</mj-text>
    {subject}
    {note}
  </mj-column>
</mj-section>"""


def fine_print(section: FinePrint, kit: BrandKit, _: list[Resolved]) -> str:
    """Conditions, small, at the end of the email.

    Under the last call to action and above the footer, which is where a
    reader looks for them and where they do not sit between the offer and
    the products it is for.
    """
    return f"""<mj-section background-color="{kit.colors.bg}" padding="22px 44px 26px"
             css-class="mob-pad">
  <mj-column>
    <mj-text align="center" font-size="11px" line-height="1.5"
             color="{kit.colors.faint}">{esc(section.text)}</mj-text>
  </mj-column>
</mj-section>"""


# Name to renderer. The spec's discriminator and this key are the same
# string, so a block that validates and then has nowhere to render is caught
# by the test that compares the two sets rather than at a customer's render.
RENDERERS: dict[str, Callable[[Any, BrandKit, list[Resolved]], str]] = {
    "announcement_bar": announcement_bar,
    "logo_header": logo_header,
    "hero_overlay": hero_overlay,
    "hero_text": hero_text,
    "image_row": image_row,
    "letter_text": letter_text,
    "product_grid_2": product_grid_2,
    "dark_banner_cta": dark_banner_cta,
    "offer_recap": offer_recap,
    "section_intro": section_intro,
    "product_grid_3": product_grid_3,
    "product_feature": product_feature,
    "product_card_stack": product_card_stack,
    "grouped_product_grid": grouped_product_grid,
    "swatch_strip": swatch_strip,
    "rating_row": rating_row,
    "lifestyle_image": lifestyle_image,
    "photo_panel": photo_panel,
    "feature_tiles": feature_tiles,
    "numbered_steps": numbered_steps,
    "code_box": code_box,
    "closing_cta": closing_cta,
    "fine_print": fine_print,
    "usp_row": usp_row,
    "icon_usp_row": icon_usp_row,
    "footer": footer,
}


def render_section(section: Section, kit: BrandKit, products: list[Resolved]) -> str:
    renderer = RENDERERS.get(section.block)
    if renderer is None:
        raise KeyError(f"no renderer for block {section.block!r}")
    return renderer(section, on_surface(kit, getattr(section, "surface", "page")), products)
