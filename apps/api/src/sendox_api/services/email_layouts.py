"""The MJML layout library (scope M11 FE-1, FE-4).

Three layouts, not the twelve to fifteen the scope eventually wants. The
BUILD-PLAN narrows phase 1.8 to three deliberately: a layout is only worth
having if it is a genuinely different *shape*, and twelve shapes is a design
exercise that can follow once one of them has been through a real inbox. The
three here are the three the copy can actually fill — no products, one product,
several products — and a fourth would be a restyling of one of them.

Layouts are versioned exactly like prompt templates, for the same reason: when
an email renders wrong the question is which layout at which version produced
it, and the stored render answers that because the id and version travel with
it.

Four rules every layout in here obeys, and the tests enforce them:

**Copy is escaped, URLs are checked.** The copy comes from a language model and
the product titles come from a merchant's catalogue; both can contain `&`, `<`
and quotes, and an unescaped one silently breaks the markup around it. URLs get
the stronger treatment — a scheme that is not http(s) is dropped, because a
model that invents `javascript:` in a CTA should not have it compiled into
something people click.

**No web fonts, no CSS tricks, no background images.** Outlook renders with
Word and ignores all three. See `email_styling` for the typography argument.

**Mobile comes from stacking, not media queries.** MJML's columns stack below
its breakpoint on their own, which works in clients that drop `@media`
entirely. A layout that needs a media query to be readable on a phone is a
layout that is unreadable on a phone in Outlook.

**The footer is structural.** Every layout ends with the brand name and an
unsubscribe link, because an email without one is a complaint rather than a
campaign. The link's href is `{unsubscribe_url}` — a placeholder the send
pipeline fills per recipient (M16/M18). It is left visible in the markup rather
than omitted so the shape is complete and `designer.check` can prove it is
there; a render that still contains the placeholder is by definition not
sendable, which is also true for every other reason right now.
"""

from __future__ import annotations

import html
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import urlparse

from sendox_api.services.email_styling import Styling

# Filled per recipient by the send pipeline, not by this module. Named here so
# both the layouts and the checker agree on the spelling.
UNSUBSCRIBE_PLACEHOLDER = "{unsubscribe_url}"

# Below this, MJML stacks columns. 480px is the conventional phone cut-off.
BREAKPOINT = "480px"


def esc(text: str | None) -> str:
    """Copy, safe to put between tags."""
    return html.escape(str(text or ""), quote=True)


def safe_url(url: str | None) -> str | None:
    """An http(s) URL, or nothing.

    A relative URL is also rejected: an email has no base to resolve it
    against, so `/collections/winter` in an inbox is a broken link, and a
    broken link that looks fine in the preview pane is the worst kind.
    """
    if not url:
        return None
    candidate = str(url).strip()
    parsed = urlparse(candidate)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return None
    return candidate


@dataclass(frozen=True, slots=True)
class Copy:
    """The copy a layout renders, already resolved and ready to escape.

    Personalisation tokens are resolved to their fallbacks before this is
    built, so what is stored is the version a reader with nothing on file
    receives. Per-recipient rendering belongs to the send pipeline, which will
    rebuild from the same layout and the same message — there is no second
    source of truth, just a step that does not exist yet.
    """

    subject: str
    preheader: str
    hook: str
    value: str
    proof: str
    close: str
    cta_label: str
    cta_url: str | None

    @property
    def paragraphs(self) -> list[str]:
        """Body copy in reading order, with the empty parts dropped.

        The hook is a paragraph, not a heading — see `_headline`. `proof` is
        empty whenever the context gave the agent nothing honest to cite, which
        is a correct outcome and must not render as a gap.
        """
        return [part for part in (self.hook, self.value, self.proof, self.close) if part.strip()]


@dataclass(frozen=True, slots=True)
class ProductBlock:
    """One product, as an email shows it (FE-4).

    Built from the Shopify tables rather than from the copy. A price the model
    retyped is a price nobody checked.
    """

    title: str
    price: str
    url: str | None
    image_url: str | None
    description: str = ""


@dataclass(frozen=True, slots=True)
class EmailLayout:
    id: str
    version: int
    purpose: str
    # The one-line description the Design Agent is given when it chooses. It is
    # written for a reader deciding between three options, not as documentation.
    suits: str
    product_slots: int
    builder: Callable[[Copy, Styling, list[ProductBlock]], str]

    def build(self, copy: Copy, styling: Styling, products: list[ProductBlock]) -> str:
        """Render MJML, using only as many products as this layout has room for."""
        return self.builder(copy, styling, products[: self.product_slots])


# ----------------------------------------------------------- shared components


def _head(copy: Copy, styling: Styling) -> str:
    """`mj-preview` is what an inbox shows after the subject — the preheader.

    Worth noting because it is easy to put the preheader in the body as hidden
    text instead, which Gmail's preview sometimes picks up and sometimes does
    not. `mj-preview` compiles to the hidden div every client agrees on.
    """
    return f"""  <mj-head>
    <mj-title>{esc(copy.subject)}</mj-title>
    <mj-preview>{esc(copy.preheader)}</mj-preview>
    <mj-breakpoint width="{BREAKPOINT}" />
    <mj-attributes>
      <mj-all font-family="{esc(styling.font_stack)}" />
      <mj-text font-size="16px" line-height="1.55" color="{styling.text}" />
      <mj-button background-color="{styling.primary}" color="{styling.primary_text}"
                 font-size="16px" font-weight="bold" border-radius="8px"
                 inner-padding="14px 28px" />
      <mj-section background-color="{styling.card}" padding="0px" />
    </mj-attributes>
  </mj-head>"""


def _masthead(styling: Styling) -> str:
    """The logo, or the brand's name set as type when there is no logo.

    `alt` is the brand name either way: a reader with images blocked — which is
    Outlook's default — still needs to know who this is from.
    """
    if styling.logo_url:
        return f"""    <mj-section padding="28px 24px 8px">
      <mj-column>
        <mj-image src="{esc(styling.logo_url)}" alt="{esc(styling.brand_name)}"
                  width="140px" align="left" padding="0px" />
      </mj-column>
    </mj-section>"""
    return f"""    <mj-section padding="28px 24px 8px">
      <mj-column>
        <mj-text font-size="18px" font-weight="bold" letter-spacing="-0.01em" padding="0px">
          {esc(styling.brand_name)}
        </mj-text>
      </mj-column>
    </mj-section>"""


def _headline(copy: Copy, styling: Styling) -> str:
    """The subject, set as the headline. Not the hook.

    Setting the hook here was the first version and the first real render
    showed why it is wrong: the copywriter's schema asks for "one or two
    sentences that earn the next line", so the hook is prose, and prose at
    24px bold is three lines of shouting where a headline should be.

    The subject is the right text for it. It is already written to be the one
    line that makes someone open the email, it is capped at 60 characters, and
    repeating it at the top is what almost every marketing email does — the
    reader has just read it in their inbox and the echo confirms they opened
    the right thing.
    """
    return f"""    <mj-section padding="12px 24px 0px">
      <mj-column>
        <mj-text font-size="24px" font-weight="bold" line-height="1.3"
                 letter-spacing="-0.02em" color="{styling.text}" padding="0px">
          {esc(copy.subject)}
        </mj-text>
      </mj-column>
    </mj-section>"""


def _paragraphs(parts: list[str], styling: Styling) -> str:
    if not parts:
        return ""
    body = "\n".join(
        f'        <mj-text padding="0px 0px 14px">{esc(part)}</mj-text>' for part in parts
    )
    return f"""    <mj-section padding="16px 24px 0px">
      <mj-column>
{body}
      </mj-column>
    </mj-section>"""


def _cta(copy: Copy, styling: Styling) -> str:
    """The button, or nothing.

    A button with no destination is rendered as plain emphasis rather than as a
    control that does nothing when tapped. The missing URL is a warning the
    merchant sees; it is not something to paper over with `href="#"`.
    """
    if not copy.cta_label.strip():
        return ""
    url = safe_url(copy.cta_url)
    if url is None:
        return f"""    <mj-section padding="20px 24px 8px">
      <mj-column>
        <mj-text font-weight="bold" color="{styling.primary}" padding="0px">
          {esc(copy.cta_label)}
        </mj-text>
      </mj-column>
    </mj-section>"""
    return f"""    <mj-section padding="20px 24px 8px">
      <mj-column>
        <mj-button href="{esc(url)}" align="left">{esc(copy.cta_label)}</mj-button>
      </mj-column>
    </mj-section>"""


def _footer(styling: Styling) -> str:
    return f"""    <mj-section padding="28px 24px 32px">
      <mj-column>
        <mj-divider border-width="1px" border-color="{styling.border}" padding="0px 0px 16px" />
        <mj-text font-size="12px" color="{styling.muted}" padding="0px">
          {esc(styling.brand_name)}<br />
          <a href="{UNSUBSCRIBE_PLACEHOLDER}" style="color:{styling.muted}">Unsubscribe</a>
        </mj-text>
      </mj-column>
    </mj-section>"""


def _product_card(product: ProductBlock, styling: Styling, *, wide: bool) -> str:
    """One product in a column. `wide` means it has the row to itself.

    The image carries the product title as its `alt` rather than something like
    "product image": with images off, "Ridgeline Parka" is information and
    "product image" is noise.

    The column's own 12px padding is half the page gutter, and the grid section
    supplies the other half — so a card's left edge lines up with the body copy
    above it, and two cards side by side are 24px apart. Getting this wrong is
    not subtle once the columns stack on a phone: the products sit at a
    different margin from every paragraph around them.

    The bottom padding is what separates stacked cards. Without it the next
    card's image starts immediately under the previous card's link, which on a
    phone reads as one long list rather than three products.
    """
    image = (
        f"""        <mj-image src="{esc(product.image_url)}" alt="{esc(product.title)}"
                  padding="0px 0px 12px" border-radius="8px" />"""
        if product.image_url
        else ""
    )
    description = (
        f"""        <mj-text font-size="14px" color="{styling.muted}" padding="0px 0px 8px">
          {esc(product.description)}
        </mj-text>"""
        if wide and product.description
        else ""
    )
    url = safe_url(product.url)
    link = (
        f"""        <mj-text font-size="14px" padding="0px">
          <a href="{esc(url)}" style="color:{styling.primary};font-weight:bold">View</a>
        </mj-text>"""
        if url
        else ""
    )
    # The title is a link too, and it is the first one in the card. Three cards
    # with a lone "View" each is a screen reader announcing "View, View, View"
    # with nothing to distinguish them, and — once M17 is counting clicks — a
    # report with three identical rows. A link whose text is the product name
    # fixes both, and it is also what people instinctively click.
    title = (
        f'<a href="{esc(url)}" style="color:inherit;text-decoration:none">{esc(product.title)}</a>'
        if url
        else esc(product.title)
    )
    return f"""      <mj-column padding="0px 12px 24px">
{image}
        <mj-text font-size="16px" font-weight="bold" padding="0px 0px 4px">
          {title}
        </mj-text>
        <mj-text font-size="14px" color="{styling.muted}" padding="0px 0px 8px">
          {esc(product.price)}
        </mj-text>
{description}
{link}
      </mj-column>"""


def _wrap(copy: Copy, styling: Styling, sections: list[str]) -> str:
    """One document. `mj-wrapper` keeps the card on the canvas in Outlook too."""
    body = "\n".join(section for section in sections if section)
    return f"""<mjml>
{_head(copy, styling)}
  <mj-body background-color="{styling.canvas}" width="600px">
    <mj-wrapper background-color="{styling.card}" padding="0px"
                border="1px solid {styling.border}">
{body}
    </mj-wrapper>
  </mj-body>
</mjml>"""


# ----------------------------------------------------------------- the layouts


def _announcement(copy: Copy, styling: Styling, products: list[ProductBlock]) -> str:
    return _wrap(
        copy,
        styling,
        [
            _masthead(styling),
            _headline(copy, styling),
            _paragraphs(copy.paragraphs, styling),
            _cta(copy, styling),
            _footer(styling),
        ],
    )


def _single_product(copy: Copy, styling: Styling, products: list[ProductBlock]) -> str:
    """A hero product above the copy.

    Falls back to the announcement shape with no product rather than rendering
    an empty hero. The Design Agent is not supposed to choose this layout with
    an empty catalogue, and a layout that renders a hole when it does is a
    layout that will eventually send one.
    """
    if not products:
        return _announcement(copy, styling, products)
    product = products[0]
    hero = (
        f"""    <mj-section padding="20px 24px 0px">
      <mj-column>
        <mj-image src="{esc(product.image_url)}" alt="{esc(product.title)}"
                  border-radius="10px" padding="0px" />
      </mj-column>
    </mj-section>"""
        if product.image_url
        else ""
    )
    detail = f"""    <mj-section padding="16px 24px 0px">
      <mj-column>
        <mj-text font-size="18px" font-weight="bold" padding="0px 0px 4px">
          {esc(product.title)}
        </mj-text>
        <mj-text font-size="15px" color="{styling.muted}" padding="0px">
          {esc(product.price)}
        </mj-text>
      </mj-column>
    </mj-section>"""
    return _wrap(
        copy,
        styling,
        [
            _masthead(styling),
            _headline(copy, styling),
            hero,
            detail,
            _paragraphs(copy.paragraphs, styling),
            _cta(copy, styling),
            _footer(styling),
        ],
    )


def _product_showcase(copy: Copy, styling: Styling, products: list[ProductBlock]) -> str:
    """Up to three products side by side, stacking on a phone."""
    if not products:
        return _announcement(copy, styling, products)
    wide = len(products) == 1
    cards = "\n".join(_product_card(product, styling, wide=wide) for product in products)
    grid = f"""    <mj-section padding="20px 12px 0px">
{cards}
    </mj-section>"""
    lead = [part for part in (copy.hook, copy.value) if part.strip()]
    tail = [part for part in (copy.proof, copy.close) if part.strip()]
    return _wrap(
        copy,
        styling,
        [
            _masthead(styling),
            _headline(copy, styling),
            _paragraphs(lead, styling),
            grid,
            _paragraphs(tail, styling),
            _cta(copy, styling),
            _footer(styling),
        ],
    )


ANNOUNCEMENT = EmailLayout(
    id="announcement",
    version=1,
    purpose="One message, no products: news, a brand story, a season opening",
    suits=(
        "The email is about an idea, a change or a story rather than about "
        "specific things to buy. Use it when the copy would be weakened by a "
        "product grid, or when there is no catalogue to show."
    ),
    product_slots=0,
    builder=_announcement,
)

SINGLE_PRODUCT = EmailLayout(
    id="single-product",
    version=1,
    purpose="One product, shown large: a launch, a restock, a reminder",
    suits=(
        "The email is about one specific product and the reader should see it "
        "before they read anything. Use it for a launch, a restock, or when the "
        "copy names exactly one product."
    ),
    product_slots=1,
    builder=_single_product,
)

PRODUCT_SHOWCASE = EmailLayout(
    id="product-showcase",
    version=1,
    purpose="Two or three products side by side: a collection, a seasonal edit",
    suits=(
        "The email offers a choice between several products — a collection, an "
        "edit, a sale across a range. Use it when the reader's next decision is "
        "which one, not whether."
    ),
    product_slots=3,
    builder=_product_showcase,
)


LIBRARY: dict[str, EmailLayout] = {
    layout.id: layout for layout in (ANNOUNCEMENT, SINGLE_PRODUCT, PRODUCT_SHOWCASE)
}


def get(layout_id: str) -> EmailLayout:
    try:
        return LIBRARY[layout_id]
    except KeyError as exc:
        raise KeyError(
            f"no email layout {layout_id!r}; known: {', '.join(sorted(LIBRARY))}"
        ) from exc


def catalogue() -> list[dict[str, object]]:
    """The library, for the Design Agent's prompt and the UI's layout list."""
    return [
        {
            "id": layout.id,
            "version": layout.version,
            "purpose": layout.purpose,
            "suits": layout.suits,
            "product_slots": layout.product_slots,
        }
        for layout in sorted(LIBRARY.values(), key=lambda layout: layout.id)
    ]


def as_prompt_block() -> str:
    """The choice, written for the agent making it."""
    lines = ["# Layouts you may choose from", ""]
    for layout in sorted(LIBRARY.values(), key=lambda layout: layout.id):
        slots = (
            "no product blocks"
            if layout.product_slots == 0
            else f"up to {layout.product_slots} product block(s)"
        )
        lines += [f"**{layout.id}** ({slots}) — {layout.suits}", ""]
    return "\n".join(lines).strip()
