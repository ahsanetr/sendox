"""A brand kit for any workspace, built from what we already know about it.

**There are no built-in brands.** A kit is derived per tenant from the brand
profile the crawler and the onboarding questions produced — the logo, the
colours taken off the storefront, the tone, the brand's own name. Louvera and
Bosant are reference *designs* that happen to be real companies; they are not
brands this system has baked in, and nothing here knows their names.

Two layers, and the order matters:

1. **Derived** from brand knowledge. Always available, always current with
   whatever the last crawl learned.
2. **Overrides** stored per tenant, merged on top. A merchant who corrects
   their sale colour must not have it overwritten by the next crawl, which is
   exactly what would happen if derivation were the only layer.

Colour roles are computed rather than guessed. The crawler returns a handful
of hex values with no idea which is the dark furniture and which is the
accent, so the darkest usable one becomes `primary` and everything that sits
on it is chosen by contrast — the same arithmetic M11 already uses to decide
whether a button's label can be white.
"""

import re
import uuid
from datetime import UTC, datetime
from typing import Any

import structlog
from sqlalchemy import select
from sqlalchemy.orm import Session

from sendox_api.design.kit import BrandKit, FooterLink, Palette, Typography
from sendox_api.models import BrandAnalysis, BrandKitRow, BrandProfile, Tenant
from sendox_api.services.email_styling import (
    contrast_ratio,
    normalise_hex,
    relative_luminance,
)

log = structlog.get_logger(__name__)

# A band needs to be dark enough that white sits on it comfortably. 4.5:1 is
# the AA threshold for body text, and footer small print is body text.
MIN_ON_PRIMARY = 4.5

# Used when a brand has given us nothing. Deliberately a near-black rather
# than a colour: a wrong neutral reads as restraint, a wrong hue reads as a
# mistake.
FALLBACK_PRIMARY = "#1f1f1f"


def _usable_colours(profile: BrandProfile | None) -> list[str]:
    if profile is None:
        return []
    out: list[str] = []
    for raw in profile.brand_colors or []:
        hex_value = normalise_hex(str(raw))
        if hex_value and hex_value not in out:
            out.append(hex_value)
    return out


def _primary(colours: list[str]) -> str:
    """The brand's dark furniture: top bar, closing band, footer.

    The darkest colour that white can sit on. A brand whose palette is all
    pastel gets the fallback rather than a band nobody can read, because a
    pale footer with white small print is worse than a neutral one.
    """
    candidates = [c for c in colours if contrast_ratio("#ffffff", c) >= MIN_ON_PRIMARY]
    if not candidates:
        return FALLBACK_PRIMARY
    return min(candidates, key=relative_luminance)


def _accent(colours: list[str], primary: str) -> str:
    """The sale colour: the most saturated thing that is not the primary.

    Falls back to the primary rather than inventing a red. A brand that has
    never shown us a warm colour should not acquire one here.
    """
    others = [c for c in colours if c != primary]
    if not others:
        return primary

    def saturation(hex_value: str) -> float:
        r, g, b = (int(hex_value[i : i + 2], 16) for i in (1, 3, 5))
        high, low = max(r, g, b), min(r, g, b)
        return 0.0 if high == 0 else (high - low) / high

    return max(others, key=saturation)


def _voice(session: Session, profile: BrandProfile | None) -> str:
    """How the brand sounds, for the copy agent rather than the renderer."""
    parts: list[str] = []
    if profile:
        if profile.tone is not None:
            parts.append(str(profile.tone.value))
        if profile.voice_notes:
            parts.append(profile.voice_notes.strip())
        if profile.never_say:
            parts.append(f"Never say: {profile.never_say.strip()}")

    analysis = session.scalars(
        select(BrandAnalysis)
        .where(BrandAnalysis.superseded_at.is_(None))
        .order_by(BrandAnalysis.version.desc())
        .limit(1)
    ).first()
    if analysis and isinstance(analysis.analysis, dict):
        inferred = analysis.analysis.get("voice") or analysis.analysis.get("tone")
        if isinstance(inferred, str) and inferred.strip():
            parts.append(inferred.strip())

    return " · ".join(dict.fromkeys(p for p in parts if p))[:600]


def _legible(colour: str, on: str = "#ffffff", target: float = MIN_ON_PRIMARY) -> str:
    """The same hue, darkened until it can be read.

    A brand's accent is chosen to work on a product photograph, not to carry
    a price at fourteen pixels. Bosant's sage comes in at 3.97:1 on white —
    legible as decoration, too soft for the one number the email is about.
    Scaling each channel keeps the hue the brand actually chose, where
    swapping in a stock red would hand them a colour they have never used.
    """
    best = colour
    for step in range(1, 21):
        if contrast_ratio(best, on) >= target:
            return best
        factor = 1 - step * 0.05
        r, g, b = (int(colour[i : i + 2], 16) for i in (1, 3, 5))
        best = f"#{int(r * factor):02x}{int(g * factor):02x}{int(b * factor):02x}"
    return best


def _tile(colours: list[str], primary: str) -> str | None:
    """The brand's quiet surface: product tiles, reassurance bands.

    The palest colour in the palette that is still a colour. Most of a
    brand's character on a white page is carried here rather than by the
    accent — Bosant's warm cream and Louvera's cool grey are the difference
    between two emails that read as different companies and two that read as
    the same template. Returns None when the brand has nothing pale, which
    leaves the kit default rather than inventing a tint.
    """
    pale = [c for c in colours if c != primary and relative_luminance(c) > 0.80 and c != "#ffffff"]
    if not pale:
        return None
    # The first, not the palest. The list is ordered by how much the
    # storefront uses each colour, and the tint a brand uses everywhere is
    # its quiet surface; the palest one may be the wash behind a single
    # error message.
    return pale[0]


# The pages a footer links to, in the order a reader looks for them. About is
# left out: it is on the site's menu, and a footer is where people go for
# help, not for the story.
FOOTER_ROLES = ("contact", "shipping", "returns", "faq")


def _band_from_button(button: str | None) -> str | None:
    """A brand's bars are its button's colour, when its button has a colour.

    A dark button of any hue, or a button in a real colour however light. The
    second case is the one the first version missed: a shop whose buttons and
    announcement bar are a pale pink was given black bars, because pink
    cannot carry white text — and the text on a band is chosen afterwards to
    suit it, so that was never a reason to refuse the pink.

    A pale neutral button is not a brand colour, and gets nothing.
    """
    if not button:
        return None
    if contrast_ratio("#ffffff", button) >= MIN_ON_PRIMARY:
        return button
    r, g, b = (int(button[i : i + 2], 16) for i in (1, 3, 5))
    saturation = 0.0 if max(r, g, b) == 0 else (max(r, g, b) - min(r, g, b)) / max(r, g, b)
    return button if saturation >= 0.25 else None


def _roles(profile: BrandProfile | None) -> dict[str, str]:
    """The colour roles the crawl read from the theme, as valid hexes only."""
    stored = (profile.site_facts or {}).get("color_roles", {}) if profile else {}
    roles: dict[str, str] = {}
    for role, value in (stored or {}).items():
        colour = normalise_hex(str(value)) if value else None
        if colour:
            roles[role] = colour
    return roles


def _footer_links(profile: BrandProfile | None) -> list[FooterLink]:
    """Links to the brand's own help pages, labelled in its own words.

    Only pages the crawl actually read, so a footer never links to an address
    that was guessed. A brand with none of them gets an empty footer, which is
    what every kit had before the crawl started looking.
    """
    pages = (profile.site_facts or {}).get("pages", {}) if profile else {}
    links: list[FooterLink] = []
    seen: set[str] = set()
    for role in FOOTER_ROLES:
        entry = pages.get(role)
        if not isinstance(entry, dict):
            continue
        url, label = str(entry.get("url") or ""), str(entry.get("label") or "")
        # One page that answers two questions is one link.
        if url and label and url not in seen:
            seen.add(url)
            links.append(FooterLink(label=label, url=url))
    return links


# How each platform is written in a footer. The crawl files them under a
# lower-case key; a reader expects the name.
_SOCIAL_NAMES = {
    "instagram": "Instagram",
    "facebook": "Facebook",
    "tiktok": "TikTok",
    "youtube": "YouTube",
    "pinterest": "Pinterest",
    "x": "X",
    "linkedin": "LinkedIn",
    "snapchat": "Snapchat",
}
MAX_FOOTER_NAV = 5


def _socials(profile: BrandProfile | None) -> list[FooterLink]:
    """The brand's own accounts, as the crawl found them linked from its site."""
    found = (profile.site_facts or {}).get("socials", {}) if profile else {}
    return [
        FooterLink(label=_SOCIAL_NAMES[key], url=str(url))
        for key, url in (found or {}).items()
        if key in _SOCIAL_NAMES and isinstance(url, str) and url.startswith("https://")
    ]


def _contact(profile: BrandProfile | None) -> str:
    found = (profile.site_facts or {}).get("contact", {}) if profile else {}
    parts = [str(found.get(key) or "").strip() for key in ("email", "phone")]
    return " · ".join(part for part in parts if part)


def _footer_nav(session: Session, profile: BrandProfile | None) -> list[FooterLink]:
    """The shop's categories, in its own order, each linked to its own page.

    The crawl kept the header menu's labels and not their addresses, so each
    label is matched to the collection of the same name, which has one. A
    label with no such collection is left out rather than given a guessed
    address.

    There is no fallback to "its largest collections". That was the first
    version, and the largest collections in a real shop are the ones nobody
    is meant to see: Brooklinen's footer offered "Allow Discounts" and
    "Collection Data - Bath Sheet Bundles". A footer with no menu is what
    every email had before this; a footer with the shop's plumbing in it is
    worse.
    """
    from sendox_api.models import Collection

    rows = [row for row in session.scalars(select(Collection)) if row.url and row.title]
    by_title = {row.title.strip().lower(): row for row in rows}
    labels = (profile.site_facts or {}).get("navigation", []) if profile else []
    links: list[FooterLink] = []
    for label in labels or []:
        row = by_title.get(str(label).strip().lower())
        if row is not None and row.url not in {link.url for link in links}:
            links.append(FooterLink(label=str(label).strip(), url=str(row.url)))
    return links[:MAX_FOOTER_NAV] if len(links) >= 2 else []


def _typography(profile: BrandProfile | None) -> Typography:
    """The brand's own typefaces, where the crawl read them.

    Italic headings are switched off whenever a font was read. They are the
    default only because the reference design this system was built from
    uses them; a brand whose site sets upright Helvetica has not asked for
    italics, and getting them is the kit inventing a style.
    """
    fonts = (profile.site_facts or {}).get("fonts", {}) if profile else {}
    body, heading = fonts.get("body"), fonts.get("heading")
    if not isinstance(body, dict) and not isinstance(heading, dict):
        return Typography()

    # A site that states only one of the two uses it for both.
    main: dict[str, Any] = body if isinstance(body, dict) else heading  # type: ignore[assignment]
    type_ = Typography(
        family=str(main["family"]),
        fallback=str(main["fallback"]),
        google_href=main.get("google_href") or None,
        heading_italic=False,
        heading_tracking="0px",
        hero_tracking="0px",
    )
    if isinstance(heading, dict) and heading.get("family") != type_.family:
        type_.heading_family = str(heading["family"])
        type_.heading_fallback = str(heading["fallback"])
        type_.heading_google_href = heading.get("google_href") or None
    return type_


# A note on the end of a workspace's label: "(real)", "(staging)", "[test]".
_LABEL_NOTE = re.compile(r"\s*[\(\[][^\)\]]*[\)\]]\s*$")


def brand_name(session: Session, tenant_id: uuid.UUID, tenant: Tenant | None = None) -> str:
    """What the brand calls itself, to its customers.

    What the merchant said, then what the shop's own pages say, then the
    workspace's label with any note taken off the end of it. The label is an
    internal thing — "Bosant (real)", "Acme [staging]" — and a customer was
    sent an email footed "You are receiving this because you subscribed to
    Bosant (real)".
    """
    from sendox_api.services import brand_profile

    stated = (brand_profile.resolve_locale(session, tenant_id).display_name or "").strip()
    if stated:
        return stated
    tenant = tenant or session.get(Tenant, tenant_id)
    label = _LABEL_NOTE.sub("", tenant.name if tenant else "").strip()
    return label or "Your brand"


def _who(session: Session, tenant_id: uuid.UUID, kit: BrandKit) -> BrandKit:
    """A stored kit, with who the brand is read fresh.

    The look is kept as it was derived, on purpose: a campaign must not
    change colour between the preview and the send because a crawl landed.
    The name and the logo are not a look. A kit derived before the brand's
    name was known, or before its light logo was found, went on signing
    emails with the workspace's label and plating a dark logo in white long
    after both were on the profile.
    """
    profile = session.scalars(select(BrandProfile)).one_or_none()
    name = brand_name(session, tenant_id)
    update: dict[str, Any] = {
        "logo_url": (profile.logo_url if profile else None) or kit.logo_url,
        "logo_on_dark_url": (profile.logo_on_dark_url if profile else None) or kit.logo_on_dark_url,
    }
    from sendox_api.services import brand_profile

    language = (brand_profile.resolve_locale(session, tenant_id).language or "").strip()
    if language:
        update["language"] = language
    update.update(_look(profile, kit))
    if name != kit.name and name != "Your brand":
        update["name"] = name
        # The lines that were written around the old name follow it; ones a
        # person has reworded do not contain it and are left alone.
        update["footer_note"] = kit.footer_note.replace(kit.name, name)
        update["legal"] = kit.legal.replace(kit.name, name)
    return kit.model_copy(update=update)


def _look(profile: BrandProfile | None, kit: BrandKit) -> dict[str, Any]:
    """The shop's own button and rating, as last read off its site.

    Read fresh like the name and the logo, and for the same reason: they are
    facts about the shop, not a look somebody chose, and a kit derived
    before they were read would otherwise never have them.
    """
    from sendox_api.design.kit import Rating
    from sendox_api.services import brand_look

    look = brand_look.stored(profile)
    update: dict[str, Any] = {}
    found = look.get("button")
    shape: dict[str, Any] = found if isinstance(found, dict) else {}
    said = {
        key: shape[key]
        for key in ("radius", "uppercase", "font_weight", "letter_spacing")
        if shape.get(key) is not None
    }
    if said:
        update["button"] = kit.button.model_copy(update=said)
    fill = shape.get("fill")
    if isinstance(fill, str) and fill:
        ink = shape.get("ink") if isinstance(shape.get("ink"), str) else ""
        if not ink or contrast_ratio(ink, fill) < 4.5:
            ink = max(("#ffffff", "#111111"), key=lambda one: contrast_ratio(one, fill))
        update["colors"] = kit.colors.model_copy(update={"button_bg": fill, "button_text": ink})
    rating = look.get("rating")
    try:
        update["rating"] = Rating.model_validate(rating) if isinstance(rating, dict) else None
    except ValueError:
        update["rating"] = None
    return update


def derive(session: Session, tenant_id: uuid.UUID) -> BrandKit:
    """Build this workspace's kit from its own brand knowledge."""
    tenant = session.get(Tenant, tenant_id)
    profile = session.scalars(select(BrandProfile)).one_or_none()

    colours = _usable_colours(profile)
    said = _roles(profile)

    # What the theme says outright comes first; what was inferred from the
    # whole bag of colours is the fallback for a theme that says nothing.
    # The band is the footer's own colour where that is dark, then a dark
    # button colour, because a brand's button and its bars usually match.
    button = said.get("button_bg")
    primary = said.get("band") or _band_from_button(button) or _primary(colours)
    accent = said.get("sale") or said.get("accent") or _accent(colours, primary)

    palette = Palette(
        primary=primary,
        sale=_legible(accent),
        button_bg=button or primary,
    )
    # The label is the theme's if it stated one, and otherwise whichever of
    # white and near-black can be read on the button.
    palette.button_text = said.get("button_text") or (
        "#ffffff" if contrast_ratio("#ffffff", palette.button_bg) >= 3 else "#111111"
    )
    # A site can set a label its own visitors can barely read: white on a
    # light pink button measured 2.3:1, on every button of every email. A
    # stated colour is kept where it reads, and where it does not the label
    # is whichever of white and near-black reads best on that button.
    if contrast_ratio(palette.button_text, palette.button_bg) < 4.5:
        palette.button_text = max(
            ("#ffffff", "#111111"), key=lambda ink: contrast_ratio(ink, palette.button_bg)
        )

    # The page's own colours, where the theme states them. Each was already
    # checked against the others when it was read — text that cannot be read
    # on the background it was found beside is not passed on — so these are
    # applied as found, and anything unstated keeps the default.
    if said.get("background"):
        palette.bg = said["background"]
    if said.get("text"):
        palette.body = said["text"]
    # Headings are the heading colour if the theme has one, and the text
    # colour otherwise: a theme that sets only `body { color }` sets both.
    heading = said.get("heading") or said.get("text")
    if heading:
        palette.text = heading
    if said.get("muted"):
        palette.muted = said["muted"]
    if said.get("border"):
        palette.swatch_border = said["border"]
    if said.get("background_secondary"):
        palette.tile = said["background_secondary"]
    tile = _tile(colours, primary)
    if tile:
        palette.tile = tile
    # White on a dark band, near-black on a pale one. Computed, not assumed:
    # a brand whose primary is a mid-tone needs the dark option and would be
    # unreadable with the default.
    if contrast_ratio("#ffffff", primary) < MIN_ON_PRIMARY:
        palette.on_primary = "#111111"
        palette.on_primary_muted = "#444444"
        palette.on_primary_faint = "#6b6b6b"

    # What the brand calls itself, then what the workspace is called, then a
    # placeholder. The workspace name is an internal label — "Bosant (real)",
    # "Acme staging" — and it used to be what every email signed itself with.
    name = brand_name(session, tenant_id, tenant)
    site = (tenant.source_url if tenant else "") or ""

    return BrandKit(
        name=name,
        logo_url=(profile.logo_url if profile else None) or None,
        logo_on_dark_url=(profile.logo_on_dark_url if profile else None) or None,
        site_url=site,
        colors=palette,
        type=_typography(profile),
        voice=_voice(session, profile),
        footer_links=_footer_links(profile),
        footer_nav=_footer_nav(session, profile),
        socials=_socials(profile),
        contact=_contact(profile),
        footer_note=f"You are receiving this because you subscribed to {name}.",
        legal=name,
    )


# Which thing read off the storefront decides each kit colour. A kit colour
# with no entry here is never read from a site at all.
_TOKEN_ROLES: dict[str, tuple[str, ...]] = {
    "button_bg": ("button_bg",),
    "button_text": ("button_text",),
    "sale": ("sale", "accent"),
    "text": ("heading", "text"),
    "body": ("text",),
    "muted": ("muted",),
    "bg": ("background",),
    "tile": ("background_secondary",),
    "swatch_border": ("border",),
    "primary": ("band",),
}


def provenance(session: Session) -> dict[str, dict[str, Any]]:
    """Where each colour in the derived kit came from, for a person to read.

    Three answers, and the difference between them is the point:

    * **observed** — read off the storefront, with the variable or selector
      it was read from;
    * **inferred** — worked out from something that was read, and it says
      from what;
    * **default** — the storefront said nothing, so this is ours.

    A fourth, "you changed this", is not here: it is a fact about the
    merchant's overrides, which the caller already has, and belongs to them.
    """
    profile = session.scalars(select(BrandProfile)).one_or_none()
    facts = (profile.site_facts or {}) if profile else {}
    evidence: dict[str, Any] = facts.get("color_evidence") or {}
    said = _roles(profile)

    out: dict[str, dict[str, Any]] = {}
    for token, roles in _TOKEN_ROLES.items():
        role = next((r for r in roles if said.get(r) and isinstance(evidence.get(r), dict)), None)
        if role is not None:
            out[token] = {**evidence[role], "status": "observed"}

    def inferred(token: str, why: str) -> None:
        out.setdefault(token, {"status": "inferred", "source": why})

    button = said.get("button_bg")
    if "primary" not in out:
        if _band_from_button(button):
            inferred("primary", "your button colour, which a brand's bars usually match")
        elif _usable_colours(profile):
            inferred("primary", "the darkest colour your site uses")
    if "button_bg" not in out and (said.get("band") or _usable_colours(profile)):
        inferred("button_bg", "your brand colour")
    if "button_text" not in out:
        inferred("button_text", "whichever of white and black is readable on your button")
    if "sale" not in out and _usable_colours(profile):
        inferred("sale", "the most colourful colour your site uses")
    if "tile" not in out and _tile(_usable_colours(profile), said.get("band") or ""):
        inferred("tile", "the pale tint your site uses most")
    for token in ("on_primary", "on_primary_muted", "on_primary_faint"):
        inferred(token, "what can be read on your brand colour")

    for token in Palette.model_fields:
        out.setdefault(token, {"status": "default", "source": ""})
    return out


def apply_overrides(kit: BrandKit, overrides: dict[str, Any]) -> BrandKit:
    """Merge a merchant's corrections over the derived kit.

    A deep merge on the nested groups, so overriding one colour does not
    silently reset the other fourteen to their defaults — which a shallow
    `model_copy(update=…)` would do, and which would be invisible until
    somebody noticed the footer had changed colour.
    """
    if not overrides:
        return kit

    base = kit.model_dump()
    for key, value in overrides.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            base[key].update(value)
        else:
            base[key] = value
    return BrandKit.model_validate(base)


def load(session: Session, tenant_id: uuid.UUID, *, refresh: bool = False) -> BrandKit:
    """This workspace's kit: derived values with its overrides on top.

    `refresh` re-derives from current brand knowledge. Without it the stored
    derivation is reused, because deriving on every render would mean a
    campaign's look could change between the preview and the send if a crawl
    landed in between.

    Overrides are never touched by a refresh. That is the entire reason the
    two are separate columns.
    """
    row = session.scalars(select(BrandKitRow)).one_or_none()

    if row is None or refresh or not row.derived:
        derived = derive(session, tenant_id)
        if row is None:
            row = BrandKitRow(tenant_id=tenant_id, derived=derived.model_dump(), overrides={})
            session.add(row)
        else:
            row.derived = derived.model_dump()
        row.derived_at = datetime.now(UTC)
        session.flush()

    base = _who(session, tenant_id, BrandKit.model_validate(row.derived))
    return apply_overrides(base, row.overrides)


def _forget(overrides: dict[str, Any], path: str) -> None:
    """Drop one override, named as `colors.sale` or `announcement`.

    An emptied group is removed too. Left behind, `{"colors": {}}` is harmless
    to the merge and wrong to anyone counting what a person has changed.
    """
    group, _, leaf = path.partition(".")
    if not leaf:
        overrides.pop(group, None)
        return
    nested = overrides.get(group)
    if isinstance(nested, dict):
        nested.pop(leaf, None)
        if not nested:
            overrides.pop(group, None)


def set_overrides(
    session: Session,
    tenant_id: uuid.UUID,
    overrides: dict[str, Any],
    reset: list[str] | None = None,
) -> BrandKit:
    """Record what a person changed, and return the merged kit.

    Validated by merging before storing: an override that cannot produce a
    valid kit is rejected now rather than at the next render, when the person
    who typed it is no longer looking.

    `reset` names overrides to forget, so the derived value shows through
    again. Writing the derived value back as an override would look the same
    today and be wrong after the next crawl: the field would stay pinned to
    what we used to think, with a person's name on the decision.
    """
    row = session.scalars(select(BrandKitRow)).one_or_none()
    if row is None:
        load(session, tenant_id)
        row = session.scalars(select(BrandKitRow)).one()

    # Copied a level down, because the nested groups are updated in place
    # below and `row.overrides` must stay untouched until validation passes.
    merged: dict[str, Any] = {
        key: dict(value) if isinstance(value, dict) else value
        for key, value in row.overrides.items()
    }
    for path in reset or []:
        _forget(merged, path)
    for key, value in overrides.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key].update(value)
        else:
            merged[key] = value

    kit = apply_overrides(BrandKit.model_validate(row.derived), merged)
    row.overrides = merged
    session.flush()
    log.info(
        "brand_kit.overridden",
        tenant=str(tenant_id),
        fields=sorted(overrides),
        reset=sorted(reset or []),
    )
    return kit


def layers(session: Session, tenant_id: uuid.UUID) -> tuple[dict[str, Any], dict[str, Any]]:
    """What we worked out, and what you changed — the question a merchant asks
    the first time an email is the wrong colour."""
    row = session.scalars(select(BrandKitRow)).one_or_none()
    if row is None:
        return derive(session, tenant_id).model_dump(), {}
    # Through the model rather than straight off the row: a kit derived before
    # a token existed has no entry for it, and a screen comparing "what we
    # worked out" with "what you have" would read the gap as a change.
    return BrandKit.model_validate(row.derived).model_dump(), dict(row.overrides)
