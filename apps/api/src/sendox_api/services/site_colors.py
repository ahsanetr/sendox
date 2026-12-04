"""Reading what each of a storefront's colours is *for*, and keeping the proof.

The first version of this collected every colour a stylesheet declared and
then guessed: the darkest was the brand colour, the most saturated was the
sale colour. Two things were wrong with that, and neither was particular to
one shop.

**The bag was polluted.** A stylesheet carries the colours of every app
installed on the shop. The same two greys turned up as "brand colours" for
three unrelated brands, because all three use the same reviews widget.

**The guess ignored what the theme says.** A theme does not leave its button
colour to be inferred. It names it — `--button-background-primary`,
`--btn-primary-bg` — or, where it names nothing, it sets it in the rules that
style buttons. Either way the answer is written down.

So this reads roles, by two kinds of evidence that hold on any theme:

* **what a variable is called**, for the roles a name can carry;
* **what a rule is applied to**: the background set on `.btn`, the colour set
  on `body`.

Two rules decide between pieces of evidence, in this order.

**Explicit beats general.** A rule for the *primary* button outranks a
variable that is merely about buttons. The second version of this weighed all
button evidence together, so a shop whose stylesheet says in so many words
that its primary button is pink was given black ones, because two variables
with "button" in their names were referenced more often.

**Used beats declared.** Within one level of explicitness, evidence is
weighted by how often the stylesheet uses it. That is what separates a
brand's colours from an app's: a theme's variable is referenced from dozens
of rules, and a widget's is referenced from the widget.

Every answer carries its **evidence** — which variable or selector it came
from, how often it was used, how sure that makes us. A colour presented with
no account of where it came from can only be trusted or ignored, and a
merchant looking at the wrong pink deserves a better choice than that.

No list of shops, themes or apps is consulted.
"""

import re
from collections import defaultdict
from dataclasses import dataclass, field

_VARIABLE = re.compile(r"(--[a-z0-9_-]+)\s*:\s*([^;{}]+)", re.I)
_USE = re.compile(r"var\(\s*(--[a-z0-9_-]+)", re.I)
_RULE = re.compile(r"([^{}]+)\{([^{}]*)\}")
_BACKGROUND = re.compile(r"(?:^|;|\s)background(?:-color)?\s*:\s*([^;]+)", re.I)
# `color:` and not `background-color:` or `border-color:`.
_COLOR = re.compile(r"(?:^|;|\s)(?<![-\w])color\s*:\s*([^;]+)", re.I)
_HEX = re.compile(r"#(?:[0-9a-f]{6}|[0-9a-f]{3})\b", re.I)
_RGB = re.compile(r"rgba?\(\s*(\d{1,3})[\s,]+(\d{1,3})[\s,]+(\d{1,3})", re.I)
_TRIPLET = re.compile(r"^\s*(\d{1,3})[\s,]+(\d{1,3})[\s,]+(\d{1,3})\s*$")
_REFERENCE = re.compile(r"var\(\s*(--[a-z0-9_-]+)\s*(?:,\s*([^)]*))?\)", re.I)

# A state of a thing, not the thing: the colour a button turns when pressed
# is not the button's colour.
_STATE = re.compile(
    r"hover|focus|active|disabled|pressed|visited|loading|outline|secondary|tertiary|ghost"
    r"|inverse|invert|transparent|light|subtle|shadow|overlay|gradient"
    # One option among several being the chosen one, and the decoration drawn
    # round an element rather than the element.
    r"|selected|checked|current|::?before|::?after",
    re.I,
)
# A measurement or a font, which a name containing "button" can equally be.
_NOT_A_COLOUR = re.compile(
    r"font|size|radius|width|height|weight|spacing|padding|margin|opacity|duration|z-index|gap",
    re.I,
)

_BUTTON_NAME = re.compile(r"(?:^|-)(?:button|btn|cta)(?:-|$)", re.I)
_BUTTON_SELECTOR = re.compile(
    r"(?:^|[\s,>+~(])(?:button|input\[type=.?submit.?\])(?![\w-])"
    r"|\.(?:btn|button|cta)(?![a-z])",
    re.I,
)
# What marks a button as *the* button. Not "cta": a theme calls any button in
# a banner a call to action, and the word says where it is, not which it is.
_PRIMARY = re.compile(r"primary|(?<![a-z])main(?![a-z])|solid|filled", re.I)
_FOOTER_SELECTOR = re.compile(r"(?:^|[\s,>+~.#])(?:site-)?footer(?![\w])", re.I)
# The element on its own. `.warranty-form #instructions h2` sets the colour of
# one heading in one form, and says nothing about the page's headings.
_BODY_SELECTOR = re.compile(r"^(?:html\s+)?body$", re.I)
_HEADING_SELECTOR = re.compile(r"^(?:h1|h2|\.h1|\.h2)$", re.I)

# A button's edge and its shadow, which a variable with "button" in its name
# can as easily be as its fill.
_BUTTON_TRIM = re.compile(r"border|shadow|muted|ring", re.I)

# Styling put up for a season and taken down after it. A shop in December
# has a red footer under `body.black-friday-sale`, and a stylesheet with
# twenty `--holiday-*` variables; neither is what the brand looks like in
# March, and guidelines read in December are still in use then.
_CAMPAIGN = re.compile(
    r"black-?friday|bfcm|cyber-?(?:monday|week)|holiday|christmas|xmas|easter|halloween"
    r"|valentine|thanksgiving|new-?year|promo(?![a-z])|campaign|seasonal",
    re.I,
)

# How light a colour may be and still be a button's fill. Above this a
# "button background" is an outlined or secondary button's.
MAX_BUTTON_LUMINANCE = 0.75
# How dark a footer must be to count as a band that white text sits on.
MIN_BAND_CONTRAST = 4.5
# Text that cannot be read on the background it was found beside was not
# found beside it: one of the two belongs to some other part of the page.
MIN_TEXT_CONTRAST = 4.5
# Below this a colour is a grey, and a grey is nobody's accent.
MIN_ACCENT_SATURATION = 0.25
# The floor for a variable called exactly `--accent` or `--color-accent`.
MIN_PLAIN_ACCENT_SATURATION = 0.10
# The most a single piece of evidence may weigh, however often it is used.
# Without it one variable referenced from two hundred utility classes
# outvotes everything else a stylesheet says.
MAX_WEIGHT = 12
# What one rule is worth beside one use of a variable.
RULE_WEIGHT = 2

# How explicit a piece of evidence is. A higher level wins outright; weight
# only decides within a level.
EXPLICIT, GENERAL = 2, 1

ROLES = (
    "button_bg",
    "button_text",
    "accent",
    "sale",
    "band",
    "heading",
    "text",
    "muted",
    "background",
    "background_secondary",
    "border",
)


@dataclass(frozen=True, slots=True)
class Evidence:
    """Why a colour was given a role.

    `status` is always "observed" here: everything this module returns was
    read off the stylesheet. "inferred" and "default" are added later, by the
    code that fills the roles a stylesheet was silent about, so the three can
    never be confused by the time a person sees them.
    """

    hex: str
    role: str
    # "variable" — a custom property named for the role;
    # "rule" — a declaration on an element that plays the role.
    method: str
    # The variable's name or the rule's selector: what to search the
    # stylesheet for to see this for yourself.
    source: str
    # How many times the stylesheet uses the variable, or how many rules agree.
    occurrences: int
    # 0 to 1. The share of the evidence for this role that points at this
    # colour, lifted when the evidence is explicit. Low means the stylesheet
    # argues with itself, and a person should look.
    confidence: float
    status: str = "observed"

    def as_dict(self) -> dict[str, object]:
        return {
            "hex": self.hex,
            "role": self.role,
            "method": self.method,
            "source": self.source,
            "occurrences": self.occurrences,
            "confidence": self.confidence,
            "status": self.status,
        }


@dataclass(frozen=True, slots=True)
class Roles:
    """What a storefront's stylesheet says each colour is for. None is "not said"."""

    button_bg: str | None = None
    button_text: str | None = None
    accent: str | None = None
    sale: str | None = None
    # A dark footer or bar: the surface a brand sets white text on.
    band: str | None = None
    heading: str | None = None
    text: str | None = None
    muted: str | None = None
    background: str | None = None
    background_secondary: str | None = None
    border: str | None = None
    # One entry per role that has an answer.
    evidence: dict[str, Evidence] = field(default_factory=dict)

    def as_dict(self) -> dict[str, str | None]:
        return {role: getattr(self, role) for role in ROLES}

    def evidence_dict(self) -> dict[str, dict[str, object]]:
        return {role: item.as_dict() for role, item in self.evidence.items()}

    @property
    def empty(self) -> bool:
        return not any(self.as_dict().values())


def _hex(value: str) -> str | None:
    match = _HEX.search(value)
    if match:
        found = match.group(0).lower()
        if len(found) == 4:
            found = "#" + "".join(ch * 2 for ch in found[1:])
        return found
    numbers = _RGB.search(value) or _TRIPLET.match(value)
    if numbers:
        return "#" + "".join(f"{min(255, int(part)):02x}" for part in numbers.groups())
    return None


def _luminance(colour: str) -> float:
    def channel(index: int) -> float:
        value = int(colour[index : index + 2], 16) / 255
        return value / 12.92 if value <= 0.03928 else ((value + 0.055) / 1.055) ** 2.4

    return 0.2126 * channel(1) + 0.7152 * channel(3) + 0.0722 * channel(5)


def _contrast(one: str, two: str) -> float:
    high, low = sorted((_luminance(one), _luminance(two)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def _saturation(colour: str) -> float:
    r, g, b = (int(colour[i : i + 2], 16) for i in (1, 3, 5))
    high, low = max(r, g, b), min(r, g, b)
    return 0.0 if high == 0 else (high - low) / high


# Words that say what kind of value a variable holds, not what it is for.
_FILLER = frozenset(
    [
        "color",
        "colour",
        "colors",
        "colours",
        "bg",
        "background",
        "fill",
        "surface",
        "default",
        "base",
        "main",
        "primary",
        "1",
    ]
)
_ACCENT_WORDS = ("accent", "highlight", "brand")

# A variable about one part of the page, which is not the page. `--footer-text`
# is the footer's text colour and says nothing about the body's.
_PART = re.compile(
    r"button|btn|cta|header|footer|nav|menu|drawer|modal|popup|badge|sale|price|link|input|form"
    r"|field|card|banner|announcement|hero|overlay|icon|tooltip|toast|alert|error|success|warning"
    r"|accent|brand|highlight|star|rating|review|cart|checkout|swatch|label|tag|chip|pill",
    re.I,
)


# What an element looks like for a moment. Narrower than `_STATE`, which
# also refuses "secondary" and "light" — right for a button, where they name
# a different button, and wrong for the page, where `--color-text-secondary`
# is the name of a role.
_TRANSIENT = re.compile(
    r"hover|focus|active|disabled|pressed|visited|loading|selected|checked|inverse|invert"
    r"|transparent|shadow|overlay|gradient",
    re.I,
)


def _words(name: str) -> list[str]:
    return [word for word in name.lower().strip("-").split("-") if word]


def _accent_said(name: str) -> int | None:
    """Whether a variable names the accent, and how plainly.

    Returns the number of extra words in the name — 0 for `--accent` or
    `--color-accent`, 1 for `--theme-accent` — or None if it is not naming
    an accent at all.

    **A variable is named for its last word.** `--color-accent` is an accent;
    `--brand-star` is a star, in the brand's palette; `--accent-from` is one
    end of a gradient. Reading the role from anywhere in the name is how a
    rating star's pink and a widget's gradient blue were both taken for a
    brand's accent colour.
    """
    meaningful = [word for word in _words(name) if word not in _FILLER and not word.isdigit()]
    if not meaningful or meaningful[-1] not in _ACCENT_WORDS:
        return None
    if _STATE.search(name) or re.search(r"text|label|foreground", name):
        return None
    return len(meaningful) - 1


def _page_role(name: str) -> str | None:
    """Which of the page's own colours a variable names, if any.

    Only for a variable about the page as a whole. The words are read as a
    set, because themes disagree about their order: `--color-text`,
    `--text-color`, `--color-base-text` and `--text-primary` are one idea.
    """
    if _PART.search(name) or _TRANSIENT.search(name) or _NOT_A_COLOUR.search(name):
        return None
    words = set(_words(name))
    quiet = bool(
        words & {"secondary", "muted", "subdued", "subtle", "soft", "alt", "alternate", "tertiary"}
    )
    # `_STATE` already refused "secondary" for buttons; here it is the name of
    # a role, so it is tested on the words rather than the whole string.
    if words & {"border", "borders", "divider", "line", "outline", "separator"}:
        return "border"
    if words & {"heading", "headings", "title", "headline"}:
        return None if quiet else "heading"
    if words & {"text", "foreground", "body"} and not words & {"bg", "background", "surface"}:
        return "muted" if quiet else "text"
    if words & {"bg", "background", "surface", "page"}:
        return "background_secondary" if quiet else "background"
    return None


class _Sheet:
    """A stylesheet's variables, resolved, with how often each is used."""

    def __init__(self, css: str) -> None:
        self.css = css
        self.raw: dict[str, str] = {}
        for name, value in _VARIABLE.findall(css):
            # The first declaration, which is the `:root` default on every
            # theme read so far; later ones are per-section overrides.
            self.raw.setdefault(name.lower(), value.strip())
        self.uses: dict[str, int] = defaultdict(int)
        for name in _USE.findall(css):
            self.uses[name.lower()] += 1

    def colour(self, value: str, depth: int = 0) -> str | None:
        """A declared value as a hex, following `var()` to where it leads."""
        value = value.split("!")[0].strip()
        reference = _REFERENCE.search(value)
        if reference and depth < 5:
            target = self.raw.get(reference.group(1).lower())
            if target is not None:
                found = self.colour(target, depth + 1)
                if found:
                    return found
            # `var(--x, #111)`: the fallback is what shows when --x is unset.
            if reference.group(2):
                return self.colour(reference.group(2), depth + 1)
            return None
        return _hex(value)

    def weight(self, name: str) -> int:
        """How much a variable counts: once for existing, more for being used.

        This is the whole defence against an app's colours. Nothing here
        knows which variables belong to a widget — only that a widget's
        variables are referenced by the widget, and the theme's by the theme.
        """
        return min(1 + self.uses.get(name, 0), MAX_WEIGHT)


@dataclass
class _Vote:
    weight: float = 0.0
    occurrences: int = 0
    method: str = ""
    source: str = ""
    best: float = 0.0


class _Ballot:
    """The evidence for one role, kept apart by how explicit it is."""

    def __init__(self, role: str) -> None:
        self.role = role
        self.levels: dict[int, dict[str, _Vote]] = {EXPLICIT: {}, GENERAL: {}}

    def add(
        self,
        colour: str,
        weight: float,
        *,
        method: str,
        source: str,
        level: int = GENERAL,
        occurrences: int = 1,
    ) -> None:
        vote = self.levels[level].setdefault(colour, _Vote())
        vote.weight += weight
        vote.occurrences += occurrences
        # The strongest single piece is the one worth showing somebody.
        if weight > vote.best:
            vote.best, vote.method, vote.source = weight, method, source.strip()[:120]

    def winner(self) -> Evidence | None:
        for level in (EXPLICIT, GENERAL):
            votes = self.levels[level]
            if not votes:
                continue
            # The most-voted, and between equals the one that sorts first, so
            # the same stylesheet always gives the same answer.
            colour = min(votes, key=lambda c: (-votes[c].weight, c))
            share = votes[colour].weight / sum(v.weight for v in votes.values())
            # Explicit evidence that agrees with itself is as sure as static
            # reading gets; general evidence is capped below it, because
            # "about buttons" is not "the button".
            ceiling = 0.95 if level == EXPLICIT else 0.7
            return Evidence(
                hex=colour,
                role=self.role,
                method=votes[colour].method,
                source=votes[colour].source,
                occurrences=votes[colour].occurrences,
                confidence=round(share * ceiling, 2),
            )
        return None


def _selector(part: str) -> str:
    """A selector as written, minus the escapes utility frameworks add.

    Tailwind writes the important form of `.btn` as `.\\!btn`, which is the
    same button and matched nothing.
    """
    return part.replace("\\!", "").replace("\\", "").strip()


def read(css: str) -> Roles:
    """The role of each colour a stylesheet is explicit about, with its evidence."""
    sheet = _Sheet(css)
    ballots = {role: _Ballot(role) for role in ROLES}
    # Each button fill's own label colour, from the rule that set both.
    labels: dict[str, _Ballot] = {}
    # What the theme's own, un-namespaced accent variable says, if it has one.
    plain_accent: list[str] = []

    # --- what variables are called
    for name, value in sheet.raw.items():
        if _NOT_A_COLOUR.search(name) or _CAMPAIGN.search(name):
            continue
        colour = sheet.colour(value)
        if colour is None:
            continue
        weight = sheet.weight(name)
        uses = sheet.uses.get(name, 0)
        is_text = bool(re.search(r"text|label|foreground|(?<!back)(?<!bg-)color$|-fg$", name))
        is_fill = bool(re.search(r"background|bg|fill|surface", name))

        if _BUTTON_NAME.search(name):
            if _STATE.search(name) or _BUTTON_TRIM.search(name):
                continue
            level = EXPLICIT if _PRIMARY.search(name) else GENERAL
            if is_text and not is_fill:
                ballots["button_text"].add(
                    colour, weight, level=level, method="variable", source=name, occurrences=uses
                )
            elif _luminance(colour) <= MAX_BUTTON_LUMINANCE:
                ballots["button_bg"].add(
                    colour, weight, level=level, method="variable", source=name, occurrences=uses
                )
        elif re.search(r"(?:^|-)sale(?:-|$)|on-sale|discount", name):
            # A sale colour is the one that is a colour. `--sale-bg: #000`
            # beside `--sale-text: #fafafa` is a black badge, and neither is
            # what a reduced price should be set in.
            if not _STATE.search(name) and _saturation(colour) >= MIN_ACCENT_SATURATION:
                ballots["sale"].add(
                    colour, weight, method="variable", source=name, occurrences=uses
                )
        elif (said := _accent_said(name)) is not None:
            # A theme's own `--accent` is believed even when it is muted: a
            # sage green is a brand's accent, and calling it a grey would
            # leave the brand with none. A longer, namespaced name has to be
            # properly coloured to count.
            floor = MIN_PLAIN_ACCENT_SATURATION if said == 0 else MIN_ACCENT_SATURATION
            if said == 0:
                plain_accent.append(colour)
            if _saturation(colour) >= floor:
                ballots["accent"].add(
                    colour,
                    weight / (1 + said),
                    method="variable",
                    source=name,
                    occurrences=uses,
                )
        elif re.search(r"footer", name):
            if (
                is_fill
                and not _STATE.search(name)
                and _contrast("#ffffff", colour) >= MIN_BAND_CONTRAST
            ):
                ballots["band"].add(
                    colour, weight, method="variable", source=name, occurrences=uses
                )
        elif (role := _page_role(name)) is not None:
            # Fewer extra words is a plainer statement: `--color-text` over
            # `--color-scheme-2-text`.
            extra = len([w for w in _words(name) if w not in _FILLER and not w.isdigit()]) - 1
            ballots[role].add(
                colour,
                weight / (1 + max(extra, 0)),
                method="variable",
                source=name,
                occurrences=uses,
            )

    # --- what rules are applied to
    for raw_selector, body in _RULE.findall(css):
        if raw_selector.lstrip().startswith("@"):
            continue
        # Each selector in a list is judged on its own: `.btn, .btn:hover`
        # says one thing about buttons and one about hovering.
        parts = [_selector(part) for part in raw_selector.split(",")]
        calm = [
            part
            for part in parts
            if part and not _STATE.search(part) and not _CAMPAIGN.search(part)
        ]
        if not calm:
            continue

        fill_match = _BACKGROUND.search(body)
        fill = sheet.colour(fill_match.group(1)) if fill_match else None
        ink_match = _COLOR.search(body)
        ink = sheet.colour(ink_match.group(1)) if ink_match else None

        buttons = [part for part in calm if _BUTTON_SELECTOR.search(part)]
        if buttons and fill and _luminance(fill) <= MAX_BUTTON_LUMINANCE:
            primary = [part for part in buttons if _PRIMARY.search(part)]
            level = EXPLICIT if primary else GENERAL
            shown = (primary or buttons)[0]
            ballots["button_bg"].add(fill, RULE_WEIGHT, method="rule", source=shown, level=level)
            if ink:
                labels.setdefault(fill, _Ballot("button_text")).add(
                    ink, RULE_WEIGHT, method="rule", source=shown, level=level
                )

        if (
            fill
            and any(_FOOTER_SELECTOR.search(part) for part in calm)
            and _contrast("#ffffff", fill) >= MIN_BAND_CONTRAST
        ):
            ballots["band"].add(fill, RULE_WEIGHT, method="rule", source=calm[0])

        body_rule = next((part for part in calm if _BODY_SELECTOR.search(part)), None)
        if body_rule:
            # The element itself, stated outright: as explicit as a page's
            # text colour gets.
            if ink:
                ballots["text"].add(ink, RULE_WEIGHT, method="rule", source="body", level=EXPLICIT)
            if fill:
                ballots["background"].add(
                    fill, RULE_WEIGHT, method="rule", source="body", level=EXPLICIT
                )
        heading_rule = next((part for part in calm if _HEADING_SELECTOR.search(part)), None)
        if heading_rule and ink:
            ballots["heading"].add(ink, RULE_WEIGHT, method="rule", source=heading_rule)

    found = {role: ballot.winner() for role, ballot in ballots.items()}

    # A button's label is the one set in the same rule as its fill, where
    # there is one. Otherwise the variables' answer, and only if it can be
    # read on the button: an unreadable label belongs to a different button.
    button = found["button_bg"]
    if button is not None:
        own = labels.get(button.hex)
        own_label = own.winner() if own else None
        label = found["button_text"]
        if own_label is not None:
            # Kept even where it is hard to read. White on a pale pink is
            # under the contrast line and is still what the brand's own
            # button says; the Guidelines screen flags it and offers the fix,
            # which is the merchant's call and not ours to make silently.
            found["button_text"] = own_label
        elif label is not None and _contrast(label.hex, button.hex) < 3:
            found["button_text"] = None
    else:
        found["button_text"] = None

    # A theme that states its accent plainly has answered the question. If
    # its answer is a neutral, the brand has no accent colour — and an app's
    # bright blue, declared further down the same stylesheet, is not a better
    # answer than the brand's own.
    accent = found["accent"]
    if plain_accent and (accent is None or accent.hex not in plain_accent):
        found["accent"] = None

    # The page's text and its background have to be readable together. When
    # they are not, they were read from different places, and neither is
    # trusted over the default that is known to work.
    background = found["background"].hex if found["background"] else "#ffffff"
    for role in ("text", "heading", "muted"):
        item = found[role]
        floor = 3.0 if role == "muted" else MIN_TEXT_CONTRAST
        if item is not None and _contrast(item.hex, background) < floor:
            found[role] = None
    # A background with no text to go on it is kept only if the default
    # near-black can be read on it.
    if (
        found["background"] is not None
        and found["text"] is None
        and _contrast("#111111", background) < MIN_TEXT_CONTRAST
    ):
        found["background"] = None

    # A hairline, or nothing. `--border-color: #000` is the edge of an input
    # field, and drawn round every product in an email it is a cage.
    edge = found["border"]
    if edge is not None and (_luminance(edge.hex) < 0.5 or edge.confidence < 0.3):
        found["border"] = None

    kept = {role: item for role, item in found.items() if item is not None}
    return Roles(**{role: item.hex for role, item in kept.items()}, evidence=kept)


def palette(css: str, limit: int = 12) -> list[str]:
    """The colours a stylesheet actually uses, most-used first.

    For the swatches a merchant picks from. The old list was every colour any
    variable declared, in the order of how many variables declared it — so an
    app that defines the same grey under five names put that grey ahead of the
    brand's own pink. This counts uses instead: a colour that no rule ever
    reaches for is not offered, and the colours a theme names a role for are
    always first.
    """
    sheet = _Sheet(css)
    used: dict[str, int] = defaultdict(int)
    for name, value in sheet.raw.items():
        if _NOT_A_COLOUR.search(name):
            continue
        colour = sheet.colour(value)
        uses = sheet.uses.get(name, 0)
        if colour and uses and colour not in ("#ffffff", "#000000"):
            used[colour] += min(uses, MAX_WEIGHT)

    roles = read(css)
    first = [c for c in dict.fromkeys(roles.as_dict().values()) if c and c != "#ffffff"]
    rest = sorted((c for c in used if c not in first), key=lambda c: (-used[c], c))
    return (first + rest)[:limit]
