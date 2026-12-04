"""Reading which typefaces a storefront uses, and what an email can do with them.

Every brand kit used to start in Inter with italic headings, because fonts
were never read from the site at all — so the Guidelines screen said "filled
in from your website" over a font nobody at the brand had chosen.

Two steps, kept apart because they fail differently.

**Reading** is a matter of finding where a theme states its fonts. Shopify
themes put them in CSS custom properties (`--font-heading-family`,
`--heading-font-family`, `--text-font-family`); other sites set them on
`body` and the headings directly. Both are read, the variables first.

**Choosing** is a matter of what an inbox can show. A brand's own typeface —
Hears ships one called `HearsBody` — cannot be loaded in an email at all, so
the answer is the first family in the stack that an email *can* use: a web
font we know how to link, or a font every device has. That is what the brand's
own stack says should be shown when the first choice is missing, which makes
it their decision rather than ours.
"""

import re
from dataclasses import dataclass

# Families every device already has, with the stack to fall back through.
SYSTEM: dict[str, tuple[str, str]] = {
    "helvetica neue": ("Helvetica Neue", "Helvetica, Arial, sans-serif"),
    "helvetica": ("Helvetica", "Arial, sans-serif"),
    "arial": ("Arial", "Helvetica, sans-serif"),
    "verdana": ("Verdana", "Geneva, sans-serif"),
    "tahoma": ("Tahoma", "Verdana, sans-serif"),
    "trebuchet ms": ("Trebuchet MS", "Helvetica, sans-serif"),
    "georgia": ("Georgia", "'Times New Roman', serif"),
    "times new roman": ("Times New Roman", "Times, serif"),
    "times": ("Times New Roman", "Times, serif"),
    "garamond": ("Garamond", "Georgia, serif"),
    "courier new": ("Courier New", "Courier, monospace"),
}

SANS_FALLBACK = "'Helvetica Neue', Helvetica, Arial, sans-serif"
SERIF_FALLBACK = "Georgia, 'Times New Roman', serif"

_FULL = "ital,wght@0,400;0,500;0,600;1,400;1,500"

# Web fonts an email can link, with the weights each family really publishes.
# Asking Google for a weight a static family lacks fails the whole stylesheet,
# so the axis string is per family and not interchangeable. The first entries
# mirror the choices on the Guidelines screen; the rest are the faces Shopify
# themes most often ship with.
GOOGLE: dict[str, tuple[str, str, str]] = {
    "inter": ("Inter", "sans", _FULL),
    "dm sans": ("DM Sans", "sans", _FULL),
    "poppins": ("Poppins", "sans", _FULL),
    "montserrat": ("Montserrat", "sans", _FULL),
    "work sans": ("Work Sans", "sans", _FULL),
    "jost": ("Jost", "sans", _FULL),
    "playfair display": ("Playfair Display", "serif", _FULL),
    "cormorant garamond": ("Cormorant Garamond", "serif", _FULL),
    "lora": ("Lora", "serif", _FULL),
    "libre baskerville": ("Libre Baskerville", "serif", "ital,wght@0,400;0,700;1,400"),
    "dm serif display": ("DM Serif Display", "serif", "ital@0;1"),
    "assistant": ("Assistant", "sans", "wght@400;500;600"),
    "roboto": ("Roboto", "sans", _FULL),
    "open sans": ("Open Sans", "sans", _FULL),
    "lato": ("Lato", "sans", "ital,wght@0,400;0,700;1,400"),
    "nunito": ("Nunito", "sans", _FULL),
    "nunito sans": ("Nunito Sans", "sans", _FULL),
    "raleway": ("Raleway", "sans", _FULL),
    "rubik": ("Rubik", "sans", _FULL),
    "manrope": ("Manrope", "sans", "wght@400;500;600"),
    "outfit": ("Outfit", "sans", "wght@400;500;600"),
    "figtree": ("Figtree", "sans", _FULL),
    "josefin sans": ("Josefin Sans", "sans", _FULL),
    "karla": ("Karla", "sans", _FULL),
    "mulish": ("Mulish", "sans", _FULL),
    "oswald": ("Oswald", "sans", "wght@400;500;600"),
    "archivo": ("Archivo", "sans", _FULL),
    "merriweather": ("Merriweather", "serif", "ital,wght@0,400;0,700;1,400"),
    "eb garamond": ("EB Garamond", "serif", _FULL),
    "crimson text": ("Crimson Text", "serif", "ital,wght@0,400;0,600;1,400"),
    "source serif 4": ("Source Serif 4", "serif", _FULL),
    "libre caslon text": ("Libre Caslon Text", "serif", "ital,wght@0,400;0,700;1,400"),
    "fraunces": ("Fraunces", "serif", _FULL),
}

# A custom property that names a family: `--font-heading-family: X, serif`.
_VARIABLE = re.compile(
    r"--([a-z0-9-]*font[a-z0-9-]*|[a-z0-9-]*family[a-z0-9-]*)\s*:\s*([^;{}]+)", re.I
)
# A rule that sets a family on an element: `body { … font-family: X … }`.
_RULE = re.compile(r"(^|[}\s,])(body|html|h1|h2|\.h1|\.h2)\s*(?:,[^{}]*)?\{([^{}]*)\}", re.I)
_FAMILY_IN_RULE = re.compile(r"font-family\s*:\s*([^;{}]+)", re.I)

# Words in a variable's name that say which text it is for. Checked in this
# order, and the excluded words first: `--button-font-family` and an app's
# `--oke-title-fontFamily` are not the brand's heading font.
_NOT_OURS = ("button", "btn", "icon", "mono", "code", "nav", "menu", "price", "badge", "oke", "app")
_HEADING = ("heading", "header", "title", "display", "h1", "headline")
_BODY = ("body", "text", "base", "paragraph", "copy", "primary")

_GENERIC = {
    "serif", "sans-serif", "monospace", "cursive", "fantasy", "system-ui", "ui-sans-serif",
    "ui-serif", "inherit", "initial", "unset", "-apple-system", "blinkmacsystemfont",
    "segoe ui", "apple color emoji", "segoe ui emoji", "segoe ui symbol",
}  # fmt: skip


@dataclass(frozen=True, slots=True)
class Font:
    """A typeface an email can actually be set in."""

    family: str
    fallback: str
    # None for a font every device has; a stylesheet URL for a web font.
    google_href: str | None
    # What the site asked for first, when that is not what this is — a custom
    # face no inbox can load. Kept so the screen can say what was substituted.
    wanted: str = ""

    def as_dict(self) -> dict[str, str | None]:
        return {
            "family": self.family,
            "fallback": self.fallback,
            "google_href": self.google_href,
            "wanted": self.wanted,
        }


def _families(stack: str) -> list[str]:
    """The names in a `font-family` value, in order, unquoted."""
    stack = re.sub(r"!important", "", stack, flags=re.I)
    # `var(--x)` says "look elsewhere", which is not a name.
    if "var(" in stack:
        return []
    names = [part.strip().strip("\"'\\").strip() for part in stack.split(",")]
    return [name for name in names if name]


def google_href(family: str, axes: str) -> str:
    return (
        f"https://fonts.googleapis.com/css2?family={family.replace(' ', '+')}:{axes}&display=swap"
    )


def usable(stack: str) -> Font | None:
    """The first family in a stack that an email can be set in.

    None when the stack names nothing at all, which is different from naming
    only a custom face: that case falls through to the generic at the end of
    the stack (`serif` or `sans-serif`) and returns a system font of that kind.
    """
    names = _families(stack)
    if not names:
        return None
    wanted = names[0]

    for name in names:
        key = name.lower()
        if key in SYSTEM:
            family, fallback = SYSTEM[key]
            return Font(family, fallback, None, wanted if wanted.lower() != key else "")
        if key in GOOGLE:
            family, kind, axes = GOOGLE[key]
            fallback = SERIF_FALLBACK if kind == "serif" else SANS_FALLBACK
            return Font(
                family, fallback, google_href(family, axes), wanted if wanted.lower() != key else ""
            )

    # Nothing it names can be shown. What kind of face it wanted is still
    # known from how the stack ends, and that is worth keeping.
    lowered = [name.lower() for name in names]
    if wanted.lower() in _GENERIC and len(set(lowered) - _GENERIC) == 0:
        wanted = ""
    if "serif" in lowered:
        return Font("Georgia", "'Times New Roman', serif", None, wanted)
    return Font("Helvetica", "Arial, sans-serif", None, wanted)


def _purpose(variable: str) -> str | None:
    name = variable.lower()
    if any(word in name for word in _NOT_OURS):
        return None
    if any(word in name for word in _HEADING):
        return "heading"
    if any(word in name for word in _BODY):
        return "body"
    return None


def read(css: str) -> dict[str, Font]:
    """The heading and body fonts a stylesheet states, as `{purpose: Font}`.

    Custom properties win over element rules: a theme that defines
    `--font-body-family` uses it everywhere, while a bare `body { font-family }`
    is often a reset that the theme overrides further down.
    """
    stacks: dict[str, str] = {}

    for match in _VARIABLE.finditer(css):
        purpose = _purpose(match.group(1))
        value = match.group(2).strip()
        # A number or a keyword is a weight or a style, not a family.
        is_family = not re.fullmatch(r"[\d.]+|normal|bold|italic|\d+px", value, re.I)
        if purpose and purpose not in stacks and is_family and _families(value):
            stacks[purpose] = value

    for match in _RULE.finditer(css):
        selector = match.group(2).lower().lstrip(".")
        purpose = "body" if selector in ("body", "html") else "heading"
        family = _FAMILY_IN_RULE.search(match.group(3))
        if family and purpose not in stacks and _families(family.group(1)):
            stacks[purpose] = family.group(1).strip()

    found: dict[str, Font] = {}
    for purpose, stack in stacks.items():
        font = usable(stack)
        if font is not None:
            found[purpose] = font
    return found


_GOOGLE_LINK = re.compile(r"fonts\.googleapis\.com/css2?\?([^\"'\s>]+)", re.I)
_LINKED_FAMILY = re.compile(r"family=([^:&|]+)", re.I)


def from_font_links(html: str) -> dict[str, Font]:
    """The first web font a page loads that an email can also load.

    A weaker signal than a stylesheet saying `--font-body-family`, because it
    says a font is used and not what for — so it is only consulted when
    nothing better was found, and the one answer is used for both headings
    and body.
    """
    for link in _GOOGLE_LINK.finditer(html):
        query = link.group(1).replace("&amp;", "&")
        for match in _LINKED_FAMILY.finditer(query):
            name = match.group(1).replace("+", " ").replace("%20", " ").strip()
            font = usable(name) if name.lower() in GOOGLE else None
            if font is not None:
                return {"body": font, "heading": font}
    return {}
