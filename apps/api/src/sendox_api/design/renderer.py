"""Spec plus kit into MJML, and MJML into HTML.

The head is where the brand kit stops being data and starts being a
stylesheet: fonts, the type scale, the button defaults and the two media
queries that make a 600px email survive a 375px phone. Blocks inherit from it
rather than repeating it, which is why a block can be four lines of markup.

Compilation goes through the existing MJML sidecar at `validationLevel=strict`,
so a block that emits something MJML does not accept fails here rather than in
somebody's inbox.
"""

from dataclasses import dataclass, field
from typing import Any

import structlog

from sendox_api.clients import mjml
from sendox_api.config import Settings
from sendox_api.design import look as look_module
from sendox_api.design import titles
from sendox_api.design.blocks import Resolved, esc, render_section
from sendox_api.design.kit import BrandKit
from sendox_api.design.spec import EmailSpec

log = structlog.get_logger(__name__)

# Gmail clips a message past roughly 102KB and shows "view entire message",
# which hides the unsubscribe link at the bottom. The plan's 90KB ceiling
# leaves room for the tracking rewrite that happens after this.
MAX_HTML_BYTES = 90_000


@dataclass
class Product:
    """A resolved product, as `blocks.Resolved` expects it."""

    title: str
    url: str
    image_url: str | None = None
    price: str = ""
    compare_at: str = ""
    swatches: list[tuple[str, str]] = field(default_factory=list)
    # The colourways this thing comes in, by name. Kept beside the dots
    # rather than derived from them, because a colour whose hex we are not
    # sure of still has a name worth saying: a dot in the wrong colour tells
    # a customer something false, a name tells them the truth.
    colour_names: list[str] = field(default_factory=list)
    # The band's badge is already drawn on `image_url`.
    badged: bool = False
    # Which family of colourways this row belongs to, and which one it is.
    family: str = ""
    own_colour: str = ""


@dataclass(frozen=True)
class Rendered:
    mjml: str
    html: str
    errors: list[str]

    @property
    def bytes(self) -> int:
        return len(self.html.encode())

    @property
    def too_big(self) -> bool:
        return self.bytes > MAX_HTML_BYTES


def head(spec: EmailSpec, kit: BrandKit) -> str:
    """Everything the blocks inherit.

    The mobile rules are not decoration. A 40px hero headline is unreadable
    on a 375px screen, and the 40px side padding that looks generous on
    desktop leaves about twelve characters a line on a phone.
    """
    font = (
        f'<mj-font name="{esc(kit.type.family)}" href="{esc(kit.type.google_href)}" />'
        if kit.type.google_href
        else ""
    )
    if kit.type.heading_stack and kit.type.heading_family and kit.type.heading_google_href:
        font += (
            f'<mj-font name="{esc(kit.type.heading_family)}"'
            f' href="{esc(kit.type.heading_google_href)}" />'
        )
    return f"""<mj-head>
    <mj-title>{esc(spec.title)}</mj-title>
    <mj-preview>{esc(spec.preview)}</mj-preview>
    {font}
    <mj-attributes>
      <mj-all font-family="{esc(kit.type.stack)}" />
      <mj-text color="{kit.colors.text}" font-size="{kit.type.body_size}"
               line-height="1.5" padding="0 0" />
      <mj-section padding="0" />
      <mj-column padding="0" />
      <mj-image padding="0" />
    </mj-attributes>
    <mj-style inline="inline">
      .swatches a {{ text-decoration: none; }}
    </mj-style>
    <mj-style>
      a {{ color: inherit; }}
      @media (max-width: 480px) {{
        .hero-h1 div {{ font-size: {kit.type.hero_size_mobile} !important; }}

        /* A section's padding lives on the td inside it, not on the div the
           css-class lands on. Setting it on the div added twenty pixels a
           side instead of cutting forty down to twenty, so every email was
           coming out *narrower* on a phone than it was meant to. */
        .mob-pad > table > tbody > tr > td {{
          padding-left: 20px !important;
          padding-right: 20px !important;
        }}

        /* Full width, and tighter tracking. A phone has no room for a label
           set at two pixels a letter, and a button the width of its column
           is both easier to hit and the only thing that reliably stops a
           long call to action breaking across lines. */
        /* The card name is held at two lines so that buttons in a row line
           up. Stacked, there is no row to line up with, and the reservation
           is just a gap under every one-line name. */
        .card-name {{ height: auto !important; }}

        /* Two cards across stay two across, so the band's own side padding
           is what there is to give back. */
        .mob-grid > table > tbody > tr > td {{
          padding-left: 14px !important;
          padding-right: 14px !important;
        }}

        .mob-btn table {{ width: 100% !important; }}
        .mob-btn a {{
          display: block !important;
          padding-left: 16px !important;
          padding-right: 16px !important;
          letter-spacing: 1px !important;
        }}
      }}
    </mj-style>
  </mj-head>"""


def _refs(section: object) -> list[Any]:
    """Every product a section names, in the order the block will read them.

    Most blocks hold a flat `products`. A grouped block holds them one list
    per group, and its renderer slices the flat result back out by group
    length — so flattening in group order here is what makes that contract
    hold.
    """
    flat = getattr(section, "products", None)
    if flat is not None:
        return list(flat)
    groups = getattr(section, "groups", None)
    if groups is not None:
        return [ref for group in groups for ref in group.products]
    # `product_feature` and `swatch_strip` name one product, in `product`.
    # This read only the plural, so both were handed an empty list and drew
    # nothing — in every email that used one, since the day they were added.
    single = getattr(section, "product", None)
    if single is not None:
        return [single]
    return []


# Public: the composer asks the same question before a section is kept.
refs = _refs


def _heading_over(section: object) -> str:
    """What the band has already called its cards, if anything."""
    groups = getattr(section, "groups", None)
    if groups:
        return str(next((g.heading for g in groups if g.heading.strip()), ""))
    return str(getattr(section, "heading", "") or "")


def _resolved_for(
    section: object, products: dict[str, Product], *, english: bool = True
) -> list[Resolved]:
    """The products a band shows, as that band shows them.

    The catalogue's row, with two things decided per band: the photograph the
    image guard prepared for it, where there is one, and the name without
    what every card beside it also says.
    """
    from dataclasses import replace

    found = [
        (ref, products[ref.product_id]) for ref in _refs(section) if ref.product_id in products
    ]
    names = titles.for_cards(
        [product.title for _, product in found],
        heading=_heading_over(section),
        english=english,
    )
    # Cards that are the colours of one thing each show their own colour.
    # Seventeen dots under "Hvit" and the same seventeen under "Beige" say
    # nothing a customer can use; one dot beside each name is the range.
    beside: dict[str, int] = {}
    for _, product in found:
        family = getattr(product, "family", "")
        if family:
            beside[family] = beside.get(family, 0) + 1
    out: list[Resolved] = []
    for (ref, listed), name in zip(found, names, strict=True):
        product = listed
        prepared = getattr(ref, "image_url", "") or ""
        missing = bool(getattr(ref, "image_missing", False))
        if beside.get(getattr(product, "family", ""), 0) > 1:
            own = [pair for pair in product.swatches if pair[1] == product.url][:1]
            product = replace(
                product,
                swatches=own,
                colour_names=[product.own_colour] if own and product.own_colour else [],
            )
        out.append(
            replace(
                product,
                title=name,
                image_url=None
                if missing
                else (prepared or getattr(ref, "photo", "") or product.image_url),
                badged=bool(prepared and getattr(ref, "badged", False)),
            )
        )
    return out


def _marked(markup: str, index: int) -> str:
    """This band's markup, with its position written on every stripe of it.

    A band renders as one stripe or as six, and the browser that measures the
    finished email has to be able to say which band a gap, a picture or a
    button belongs to — otherwise a repair is aimed at a number counted off a
    photograph. MJML carries `css-class` through to the HTML.
    """
    import re

    tag = f"sx-{index}"

    def add(match: "re.Match[str]") -> str:
        opening = match.group(0)
        if 'css-class="' in opening:
            return opening.replace('css-class="', f'css-class="{tag} ', 1)
        return opening[:-1] + f' css-class="{tag}">'

    return re.sub(r"<mj-(?:section|hero)\b[^>]*>", add, markup)


def silent(spec: EmailSpec, kit: BrandKit, products: dict[str, Product]) -> list[int]:
    """The positions of the sections that would render as nothing at all.

    A block that has nothing to draw returns no markup rather than raising —
    an email missing one band is recoverable and an exception at send time is
    not. The cost of that kindness is that a design can list a band the
    email does not have, and nobody is told. This is the telling.
    """
    return [
        index
        for index, section in enumerate(spec.sections)
        if not render_section(section, kit, _resolved_for(section, products)).strip()
    ]


def is_english(kit: BrandKit) -> bool:
    """Whether titles are cased the English way. Read off the kit's own words."""
    return (getattr(kit, "language", "") or "en").lower().startswith("en")


# The bar a button's label has to clear against the button: WCAG's for text.
LABEL_CONTRAST = 4.5


def readable(kit: BrandKit) -> BrandKit:
    """The kit, with a button label that can be read on its button.

    A brand's own site can set white on a light pink button — 2.3:1, on
    every button of every email built from it. Checked here, where an email
    is drawn, so a kit stored before this was checked is held to it too. The
    button's colour is the brand's and is kept; the label becomes whichever
    of white and near-black reads best on it.
    """
    from sendox_api.services.email_styling import contrast_ratio

    colors = kit.colors
    if contrast_ratio(colors.button_text, colors.button_bg) >= LABEL_CONTRAST:
        return kit
    label = max(("#ffffff", "#111111"), key=lambda ink: contrast_ratio(ink, colors.button_bg))
    return kit.model_copy(update={"colors": colors.model_copy(update={"button_text": label})})


def to_mjml(spec: EmailSpec, kit: BrandKit, products: dict[str, Product]) -> str:
    """Assemble the document. One section at a time, in order.

    `products` is keyed by the id the spec refers to. A section naming a
    product that is not there renders without it rather than failing: an
    email missing one card is recoverable, an exception at send time is not.
    """
    body: list[str] = []
    kit = readable(look_module.kit_for(kit, spec.look))
    english = is_english(kit)
    for index, section in enumerate(spec.sections, start=1):
        for ref in _refs(section):
            if ref.product_id not in products:
                log.warning("render.product_missing", product=ref.product_id)
        resolved = _resolved_for(section, products, english=english)
        markup = render_section(section, kit, resolved)
        if markup.strip():
            body.append(_marked(look_module.respaced(markup, spec.look), index))
        else:
            log.warning("render.section_rendered_nothing", block=section.block)

    return f"""<mjml>
  {head(spec, kit)}
  <mj-body width="600px" background-color="{kit.colors.canvas}">
{"\n".join(body)}
  </mj-body>
</mjml>"""


async def render(
    settings: Settings,
    spec: EmailSpec,
    kit: BrandKit,
    products: dict[str, Product] | None = None,
) -> Rendered:
    """Spec to HTML, strictly.

    `validationLevel=strict` is the point of compiling through MJML at all.
    A block that emits an attribute MJML does not know would otherwise be
    silently dropped and the email would simply look wrong.
    """
    source = to_mjml(spec, kit, products or {})

    try:
        result = await mjml.render(settings, source, validation_level="strict")
    except mjml.MjmlRenderError as exc:
        # Strict validation *raises* rather than reporting, so a refusal has
        # to come back as a result the composer can read and retry against.
        # Letting it propagate would turn "the model wrote a bad attribute"
        # into a 500 with no way to feed the reason back.
        log.warning("render.rejected", error=str(exc)[:300])
        return Rendered(mjml=source, html="", errors=[str(exc)])
    # The sidecar returns {line, message, tagName}; flatten to something a
    # person or a retry prompt can read.
    problems = [
        f"line {e.get('line', '?')}: {e.get('message', '')} ({e.get('tagName', '')})"
        for e in (result.errors or [])
    ]
    rendered = Rendered(mjml=source, html=result.html, errors=problems)

    if rendered.too_big:
        log.warning("render.oversize", bytes=rendered.bytes, limit=MAX_HTML_BYTES)
    if rendered.errors:
        log.warning("render.mjml_errors", errors=rendered.errors[:3])
    return rendered


def plain_text(spec: EmailSpec, kit: BrandKit) -> str:
    """The text/plain alternative, read off the spec rather than the HTML.

    Stripping tags out of the rendered email would carry every layout
    artefact with it — swatch dots, button padding, the word "Unsubscribe"
    three times. The spec already holds the words in reading order, which is
    exactly what a text part is.
    """
    lines: list[str] = [spec.title, ""]
    if spec.preview.strip():
        lines += [spec.preview.strip(), ""]

    for section in spec.sections:
        for name in ("eyebrow", "headline", "heading", "body", "text", "note"):
            value = getattr(section, name, "")
            if isinstance(value, str) and value.strip():
                lines.append(value.strip())
        for name in ("paragraphs", "bullets", "titles", "details", "steps", "items"):
            value = getattr(section, name, None)
            if isinstance(value, list):
                lines += [f"- {item}" for item in value if isinstance(item, str)]
        code: object = getattr(section, "code", "")
        if isinstance(code, str) and code.strip():
            lines.append(f"Code: {code.strip()}")
        button: object = getattr(section, "button", None)
        label = getattr(button, "label", "") if button is not None else ""
        if isinstance(label, str) and label.strip():
            lines.append(f"{label}: {getattr(button, 'url', '')}")
        if lines and lines[-1] != "":
            lines.append("")

    lines += [
        f"You are receiving this because you subscribed to {kit.name}.",
        "Unsubscribe: {unsubscribe_url}",
        "View in browser: {view_in_browser_url}",
    ]
    return "\n".join(lines).strip() + "\n"
