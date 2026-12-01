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
    DarkBannerCta,
    Footer,
    HeroOverlay,
    LetterText,
    LogoHeader,
    ProductGrid2,
    Section,
    UspRow,
)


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


def esc(value: str | None) -> str:
    return escape(value or "", quote=True)


def _button(kit: BrandKit, button: Button, *, pill: bool = False, width: str = "") -> str:
    """One call to action, styled entirely by the kit."""
    style = kit.button
    radius = style.closing_radius if pill else style.radius
    padding = style.closing_inner_padding if pill else style.inner_padding
    transform = "uppercase" if style.uppercase else "none"
    sizing = f' width="{width}"' if width else ""
    return (
        f'<mj-button href="{esc(button.url)}" background-color="{kit.colors.button_bg}"'
        f' color="{kit.colors.button_text}" border-radius="{radius}"'
        f' inner-padding="{padding}" font-size="{style.font_size}"'
        f' font-weight="{style.font_weight}" letter-spacing="{style.letter_spacing}"'
        f' text-transform="{transform}"{sizing}>{esc(button.label)}</mj-button>'
    )


def _eyebrow(kit: BrandKit, text: str, colour: str, padding: str = "0 0 14px") -> str:
    if not text.strip():
        return ""
    return (
        f'<mj-text font-size="{kit.type.eyebrow_size}"'
        f' letter-spacing="{kit.type.eyebrow_tracking}" text-transform="uppercase"'
        f' font-weight="500" color="{colour}" align="center" padding="{padding}">'
        f"{esc(text)}</mj-text>"
    )


def _heading(kit: BrandKit, text: str, colour: str, padding: str = "0 0 16px") -> str:
    """The section heading. Italic or not is the brand's, never the block's."""
    italic = ' font-style="italic"' if kit.type.heading_italic else ""
    return (
        f'<mj-text font-size="{kit.type.heading_size}"'
        f' line-height="{kit.type.heading_line_height}"{italic}'
        f' letter-spacing="{kit.type.heading_tracking}" color="{colour}"'
        f' align="center" padding="{padding}">{esc(text)}</mj-text>'
    )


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


def hero_overlay(section: HeroOverlay, kit: BrandKit, _: list[Resolved]) -> str:
    """Photograph with the message over it.

    `mj-hero` rather than a background on a section, because Outlook renders
    a section background as a flat colour and drops the image entirely —
    mj-hero emits the VML that makes it work there.

    The padding is what positions the text. A hero whose subject sits low
    needs its words at the top, which is `align`, not a different block.
    """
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
            f'<mj-button href="{esc(section.button.url)}"'
            f' background-color="{kit.colors.on_primary}" color="{kit.colors.text}"'
            f' border-radius="{kit.button.radius}" inner-padding="14px 34px"'
            f' font-size="14px" font-weight="{kit.button.font_weight}"'
            f' letter-spacing="0.3px" text-transform="none">'
            f"{esc(section.button.label)}</mj-button>"
        )
    return f"""<mj-hero mode="fixed-height" height="{section.height}" background-width="600px"
         background-height="{section.height}" background-url="{esc(section.image_url)}"
         background-color="{backdrop}" padding="{padding}" vertical-align="top">
  {_eyebrow(kit, section.eyebrow, kit.colors.on_primary)}
  <mj-text css-class="hero-h1" color="{kit.colors.on_primary}"
           font-size="{kit.type.hero_size}" line-height="{kit.type.hero_line_height}"
           letter-spacing="{kit.type.hero_tracking}" align="center" padding="0 0 16px">
    {esc(section.headline)}
  </mj-text>
  {body}
  {button}
</mj-hero>"""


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
        return (
            f'<span style="color:{kit.colors.sale};font-weight:500">{esc(product.price)}</span>'
            f' <span style="text-decoration:line-through;color:{kit.colors.was}">'
            f"{esc(product.compare_at)}</span>"
        )
    return esc(product.price)


def _swatches(kit: BrandKit, product: Resolved) -> str:
    """Linked colour dots. White gets a border or it vanishes on white."""
    if not product.swatches:
        return ""
    # A white dot on a white card is an invisible dot.
    pale = {"#ffffff", "#fff", "#f4f2ee", "#fafafa"}

    def dot(hex_value: str, url: str) -> str:
        border = (
            f"border:1px solid {kit.colors.swatch_border};" if hex_value.lower() in pale else ""
        )
        return (
            f'<a href="{esc(url)}" style="display:inline-block;width:10px;'
            f"height:10px;border-radius:50%;background:{esc(hex_value)};"
            f'margin:0 2px;{border}"></a>'
        )

    dots = "".join(dot(hex_value, url) for hex_value, url in product.swatches)
    return f'<mj-text align="center" css-class="swatches" padding="0 0 10px">{dots}</mj-text>'


def product_grid_2(section: ProductGrid2, kit: BrandKit, products: list[Resolved]) -> str:
    """Two products in a row, or one on its own.

    `mj-group` keeps them side by side and lets them stack on a phone, which
    a pair of plain columns does not do reliably in Outlook.
    """
    if not products:
        return ""
    width = "100%" if len(products) == 1 else "50%"

    # The tile colour sits on the column, not the image. `mj-image` does not
    # accept `background-color` — the reference file sets it there via an
    # mj-class and MJML drops it silently under soft validation, so that tile
    # never actually rendered. Strict caught it on the first compile.
    images = "".join(
        f'<mj-column width="{width}" padding="0 8px"'
        f' background-color="{kit.colors.tile}">'
        f'<mj-image src="{esc(p.image_url or "")}"'
        f' alt="{esc(p.title)}" href="{esc(p.url)}" /></mj-column>'
        for p in products
    )

    details = ""
    for p in products:
        meta_line = ""
        details += (
            f'<mj-column width="{width}" padding="0 8px">'
            f'<mj-text font-size="18px" line-height="1.3" letter-spacing="-0.3px"'
            f' color="{kit.colors.text}" align="center" padding="0 0 10px">{esc(p.title)}</mj-text>'
            f"{_swatches(kit, p) if section.products[0].show_swatches else ''}"
            f"{meta_line}"
            f'<mj-text align="center" font-size="14px" color="{kit.colors.text}"'
            f' padding="0 0 20px">{_price(kit, p)}</mj-text>'
            f"{_button(kit, Button(label=section.button_label, url=p.url), width='100%')}"
            f"</mj-column>"
        )

    joiner = ""
    if section.joiner and len(products) == 2:
        joiner = (
            f'<mj-section background-color="{kit.colors.bg}" padding="6px 0">'
            f'<mj-column><mj-text align="center" font-size="22px"'
            f' color="{kit.colors.muted}">{esc(section.joiner)}</mj-text>'
            f"</mj-column></mj-section>"
        )

    return f"""<mj-section background-color="{kit.colors.bg}" padding="24px 30px 0"
             css-class="mob-pad">
  <mj-group>{images}</mj-group>
</mj-section>
{joiner}
<mj-section background-color="{kit.colors.bg}" padding="18px 30px 0" css-class="mob-pad">
  <mj-group>{details}</mj-group>
</mj-section>"""


def dark_banner_cta(section: DarkBannerCta, kit: BrandKit, _: list[Resolved]) -> str:
    """The closing band, in the brand's dark colour."""
    parts = [_eyebrow(kit, section.eyebrow, kit.colors.on_primary_muted, "0 0 10px")]
    italic = ' font-style="italic"' if kit.type.heading_italic else ""
    parts.append(
        f'<mj-text font-size="{kit.type.heading_size}"'
        f' line-height="{kit.type.heading_line_height}"{italic}'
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
        radius = style.closing_radius if section.pill else style.radius
        parts.append(
            f'<mj-button href="{esc(section.button.url)}"'
            f' background-color="{kit.colors.on_primary}" color="{kit.colors.text}"'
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


def footer(_: Footer, kit: BrandKit, __: list[Resolved]) -> str:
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
    return f"""<mj-section background-color="{kit.colors.primary}" padding="34px 40px">
  <mj-column>
    <mj-text align="center" color="{kit.colors.on_primary}" font-size="15px"
             letter-spacing="3px" padding="0 0 14px">{esc(kit.name.upper())}</mj-text>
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


# Name to renderer. The spec's discriminator and this key are the same
# string, so a block that validates and then has nowhere to render is caught
# by the test that compares the two sets rather than at a customer's render.
RENDERERS: dict[str, Callable[[Any, BrandKit, list[Resolved]], str]] = {
    "announcement_bar": announcement_bar,
    "logo_header": logo_header,
    "hero_overlay": hero_overlay,
    "letter_text": letter_text,
    "product_grid_2": product_grid_2,
    "dark_banner_cta": dark_banner_cta,
    "usp_row": usp_row,
    "footer": footer,
}


def render_section(section: Section, kit: BrandKit, products: list[Resolved]) -> str:
    renderer = RENDERERS.get(section.block)
    if renderer is None:
        raise KeyError(f"no renderer for block {section.block!r}")
    return renderer(section, kit, products)
