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

import uuid
from datetime import UTC, datetime
from typing import Any

import structlog
from sqlalchemy import select
from sqlalchemy.orm import Session

from sendox_api.design.kit import BrandKit, Palette, Typography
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
    return max(pale, key=relative_luminance)


def derive(session: Session, tenant_id: uuid.UUID) -> BrandKit:
    """Build this workspace's kit from its own brand knowledge."""
    tenant = session.get(Tenant, tenant_id)
    profile = session.scalars(select(BrandProfile)).one_or_none()

    colours = _usable_colours(profile)
    primary = _primary(colours)
    accent = _accent(colours, primary)

    palette = Palette(
        primary=primary,
        sale=_legible(accent),
        button_bg=primary,
    )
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

    name = (tenant.name if tenant else "") or "Your brand"
    site = (tenant.source_url if tenant else "") or ""

    return BrandKit(
        name=name,
        logo_url=(profile.logo_url if profile else None) or None,
        logo_on_dark_url=(profile.logo_on_dark_url if profile else None) or None,
        site_url=site,
        colors=palette,
        # Typography is not derived yet. `brand_identity` now reads the
        # theme's stylesheets for colour, so the font family is within reach,
        # but a web font that is wrong in Outlook is worse than a sans
        # default — so this stays the default until a merchant overrides it.
        type=Typography(),
        voice=_voice(session, profile),
        footer_note=f"You are receiving this because you subscribed to {name}.",
        legal=name,
    )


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

    base = BrandKit.model_validate(row.derived)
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
