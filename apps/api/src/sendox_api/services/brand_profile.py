"""Reading and writing a workspace's brand profile and extracted pages (M6).

Every function here takes a session that is already tenant-scoped, so none of
them filter by `tenant_id` themselves — row-level security does that, and a
hand-written filter would only create a second place for the rule to be wrong.
"""

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime

import structlog
from sqlalchemy import select
from sqlalchemy.orm import Session

from sendox_api.clients.storefront import CrawlReport, Page
from sendox_api.models import BrandPage, BrandProfile, BrandTone
from sendox_api.services import locale
from sendox_api.services.brand_identity import Identity

log = structlog.get_logger(__name__)


def get_profile(session: Session, tenant_id: uuid.UUID) -> BrandProfile | None:
    return session.scalars(select(BrandProfile)).one_or_none()


def ensure_profile(session: Session, tenant_id: uuid.UUID) -> BrandProfile:
    """The profile row for this workspace, created empty if it does not exist.

    An empty row rather than None means the rest of the code never has to ask
    "has onboarding started?" before reading a field.
    """
    profile = get_profile(session, tenant_id)
    if profile is None:
        profile = BrandProfile(tenant_id=tenant_id, brand_colors=[])
        session.add(profile)
        session.flush()
    return profile


# The observed lists a merchant may replace with their own.
CORRECTABLE = ("usps", "voice_markers", "vocabulary")
MAX_CORRECTION_ITEMS = 20


def update_profile(
    session: Session,
    tenant_id: uuid.UUID,
    *,
    what_you_sell: str | None = None,
    audience: str | None = None,
    tone: BrandTone | None = None,
    never_say: str | None = None,
    voice_notes: str | None = None,
    logo_url: str | None = None,
    brand_colors: list[str] | None = None,
    corrections: dict[str, list[str] | None] | None = None,
    display_name: str | None = None,
    sender_name: str | None = None,
    sender_email: str | None = None,
    footer_text: str | None = None,
    language: str | None = None,
    currency: str | None = None,
) -> BrandProfile:
    """Apply the answers given, leaving the rest alone.

    The wizard saves one step at a time, so a partial payload is the normal
    case rather than an error: `None` means "not answered in this request", not
    "clear this field". Clearing an answer is done by sending an empty string,
    which is why the blanks are normalised to NULL here rather than rejected.
    """
    profile = ensure_profile(session, tenant_id)

    if what_you_sell is not None:
        profile.what_you_sell = what_you_sell.strip() or None
    if audience is not None:
        profile.audience = audience.strip() or None
    if tone is not None:
        profile.tone = tone
    # How the brand addresses its customers. Each of these was read off the
    # shop and may be wrong: the merchant's answer wins and a later crawl
    # leaves it alone, which is what `locale.merge` is for. An empty string
    # clears the correction and puts the reading back.
    for name, given in (
        ("display_name", display_name),
        ("sender_name", sender_name),
        ("sender_email", sender_email),
        ("footer_text", footer_text),
        ("language", language),
        ("currency", currency),
    ):
        if given is not None:
            setattr(profile, name, given.strip() or None)
    if never_say is not None:
        profile.never_say = never_say.strip() or None
    if voice_notes is not None:
        profile.voice_notes = voice_notes.strip() or None
    if logo_url is not None:
        profile.logo_url = logo_url.strip() or None
    if brand_colors is not None:
        profile.brand_colors = brand_colors
    if corrections is not None:
        # Per key, like everything else here: a list replaces that key, and
        # None takes the correction away so the observed list is used again.
        merged = dict(profile.corrections or {})
        for key, items in corrections.items():
            if key not in CORRECTABLE:
                continue
            if items is None:
                merged.pop(key, None)
            else:
                cleaned = [" ".join(item.split()) for item in items]
                merged[key] = list(dict.fromkeys(item for item in cleaned if item))[
                    :MAX_CORRECTION_ITEMS
                ]
        profile.corrections = merged

    # Stamped the first time the answers that steer generation are all present,
    # and never cleared afterwards: `completed_at` records that onboarding
    # happened, which stays true even if the merchant later blanks a field.
    if profile.completed_at is None and profile.is_complete:
        profile.completed_at = datetime.now(UTC)

    session.flush()
    return profile


def pages_for(
    session: Session, tenant_id: uuid.UUID, *, included_only: bool = False
) -> Sequence[BrandPage]:
    """Extracted pages, largest first — the ones with the most voice in them."""
    statement = select(BrandPage)
    if included_only:
        statement = statement.where(BrandPage.excluded_at.is_(None))
    return session.scalars(statement.order_by(BrandPage.word_count.desc())).all()


def record_pages(
    session: Session,
    tenant_id: uuid.UUID,
    store_id: uuid.UUID | None,
    pages: Sequence[Page],
) -> int:
    """Persist a crawl's pages, updating any URL already seen.

    Updating in place rather than deleting and reinserting keeps two things a
    merchant would notice: the `excluded_at` decision they made about a page
    survives a re-crawl, and the row's identity stays stable so a link to it
    does not rot.
    """
    crawled_at = datetime.now(UTC)
    existing = {page.url: page for page in session.scalars(select(BrandPage)).all()}

    for page in pages:
        row = existing.get(page.url)
        if row is None:
            row = BrandPage(tenant_id=tenant_id, url=page.url, crawled_at=crawled_at)
            session.add(row)
        row.store_id = store_id
        row.title = page.title[:512]
        row.kind = page.kind
        row.role = page.role or None
        row.text = page.text
        row.word_count = page.word_count
        row.images = list(page.images)
        row.crawled_at = crawled_at

    session.flush()
    return len(pages)


# The pages whose addresses are worth keeping beside the facts, because a
# footer or an email may want to link to them.
LINKABLE_ROLES = ("contact", "shipping", "returns", "faq", "about")

# Stripped from a page title to leave the page's own name: "Shipping | Northwind
# Supply" is a link called "Shipping". En dash, em dash, pipe, hyphen, middle dot.
_TITLE_SEPARATORS = (" – ", " — ", " | ", " - ", " · ")  # noqa: RUF001


def _link_label(label: str, title: str) -> str:
    """What to call a link to this page, in the brand's own words.

    The words the brand used to link to it are best. Failing that, its title
    without the shop's name on the end — which is at least in the right
    language, where a label of ours would be English on a Norwegian shop.
    """
    if label.strip():
        return label.strip()[:60]
    name = title
    for separator in _TITLE_SEPARATORS:
        name = name.split(separator)[0]
    return name.strip()[:60]


def record_site_facts(session: Session, tenant_id: uuid.UUID, report: CrawlReport) -> BrandProfile:
    """Store what the crawl read outside the pages' body text.

    Replaced whole each time. Unlike the logo and the colours, nothing here is
    something a merchant edits in place — the announcement bar is whatever
    their site says today — so there is no correction for a re-crawl to
    preserve, and merging would only keep a promotion that has since ended.
    """
    profile = ensure_profile(session, tenant_id)
    titles = {page.url: page.title for page in report.pages}

    pages: dict[str, dict[str, str]] = {}
    for target in report.read:
        if target.role in LINKABLE_ROLES and target.role not in pages:
            pages[target.role] = {
                "url": target.url,
                "label": _link_label(target.label, titles.get(target.url, "")),
                "found": target.source,
            }

    roles: dict[str, int] = {}
    for target in report.read:
        roles[target.role] = roles.get(target.role, 0) + 1

    # The shop's button, rating and colours are read by their own pass
    # (`brand_look`) and outlive a crawl of the pages.
    kept = {key: value for key, value in (profile.site_facts or {}).items() if key == "look"}
    profile.site_facts = {
        **kept,
        **(report.facts.as_dict() if report.facts else {}),
        "pages": pages,
        "read": roles,
        "coverage": report.coverage,
        "read_at": datetime.now(UTC).isoformat(),
    }
    session.flush()
    log.info(
        "brand_profile.site_facts_recorded",
        tenant=str(tenant_id),
        announcements=len(report.facts.announcements if report.facts else []),
        missing=report.coverage["missing"],
    )
    return profile


# How long a page may go unread before it is dropped. A page falls out of
# the crawl's plan without disappearing from the shop — it was the twenty-first
# product — so one missed crawl proves nothing. Several weeks of them does:
# whatever it said is by now a claim nobody has checked.
STALE_AFTER_DAYS = 45


def forget_pages(session: Session, tenant_id: uuid.UUID, report: CrawlReport) -> list[str]:
    """Remove pages the shop no longer has. Returns their addresses.

    Pages used to be added and updated and never removed, so a campaign page
    taken down in January was still evidence for a claim in June, and still
    in the knowledge base the writing agent searches.

    Two cases, both needing proof rather than absence:

    * the shop answered 404 or 410 for it — it is gone;
    * no crawl has read it for `STALE_AFTER_DAYS`, and this crawl ran to the
      end. A crawl the shop cut short says nothing about what it did not
      reach, so it removes nothing on those grounds.

    The caller removes the same addresses from the vector store.
    """
    from datetime import timedelta

    rows = {page.url: page for page in session.scalars(select(BrandPage)).all()}
    doomed = {url for url in report.gone if url in rows}
    if not report.cut_short and report.pages:
        cutoff = datetime.now(UTC) - timedelta(days=STALE_AFTER_DAYS)
        doomed |= {url for url, page in rows.items() if page.crawled_at < cutoff}

    for url in doomed:
        session.delete(rows[url])
    session.flush()
    if doomed:
        log.info("brand_profile.pages_forgotten", tenant=str(tenant_id), pages=len(doomed))
    return sorted(doomed)


def set_page_excluded(
    session: Session, tenant_id: uuid.UUID, page_id: uuid.UUID, excluded: bool
) -> BrandPage | None:
    page = session.get(BrandPage, page_id)
    if page is None:
        return None
    page.excluded_at = datetime.now(UTC) if excluded else None
    session.flush()
    return page


def record_identity(
    session: Session,
    tenant_id: uuid.UUID,
    identity: Identity,
) -> BrandProfile:
    """Store what was read off the storefront, without overwriting the merchant.

    A re-crawl must not undo a correction. Each field is written only where
    the profile has nothing, and `identity_sources` records which fields the
    crawl is responsible for — so a value the merchant typed is never
    attributed to us, and never silently replaced by the next ingest.
    """
    profile = ensure_profile(session, tenant_id)
    sources = dict(profile.identity_sources or {})

    def owned(field: str) -> bool:
        """True if this value is ours to replace rather than the merchant's."""
        return field in sources

    if identity.colors and (not profile.brand_colors or owned("colors")):
        profile.brand_colors = identity.colors
        sources["colors"] = identity.sources.get("colors", "storefront")

    if identity.logo_on_light and (profile.logo_url is None or owned("logo_on_light")):
        profile.logo_url = identity.logo_on_light
        sources["logo_on_light"] = identity.sources.get("logo_on_light", "storefront")
    elif identity.read and identity.logo_checked and owned("logo_on_light"):
        # We looked, properly, and there is no mark for a light surface. The
        # one on file is ours from an earlier crawl, so it is not evidence of
        # anything — and the earlier crawl is how a magazine's logo from an
        # "as seen in" strip ended up at the top of a brand's emails. The
        # brand's name set in type is a better header than a wrong mark.
        profile.logo_url = None
        sources.pop("logo_on_light", None)

    if identity.logo_on_dark and (profile.logo_on_dark_url is None or owned("logo_on_dark")):
        profile.logo_on_dark_url = identity.logo_on_dark
        sources["logo_on_dark"] = identity.sources.get("logo_on_dark", "storefront")
    elif identity.read and identity.logo_checked and owned("logo_on_dark"):
        profile.logo_on_dark_url = None
        sources.pop("logo_on_dark", None)

    # Fonts live beside the other things read off the site. Reassigned rather
    # than mutated: SQLAlchemy does not see a change made inside a JSON value.
    if identity.read:
        facts = dict(profile.site_facts or {})
        facts["fonts"] = {purpose: font.as_dict() for purpose, font in identity.fonts.items()}
        facts["logo_is_inline_svg"] = identity.logo_is_inline_svg
        facts["color_roles"] = identity.color_roles.as_dict()
        # Why each role was given its colour: the variable or selector it was
        # read from, how often it is used, how sure that makes us.
        facts["color_evidence"] = identity.color_roles.evidence_dict()
        profile.site_facts = facts

    profile.identity_sources = sources
    session.flush()
    log.info(
        "brand_profile.identity_recorded",
        tenant=str(tenant_id),
        colors=len(profile.brand_colors or []),
        on_light=bool(profile.logo_url),
        on_dark=bool(profile.logo_on_dark_url),
    )
    return profile


# --------------------------------------------------------------- the locale


def backfill_display_name(session: Session, tenant_id: uuid.UUID) -> str | None:
    """Give a workspace crawled before this existed the name its shop uses.

    No network: the shop's own name has been in `site_facts` since the guided
    crawl shipped — it is the same field the brand evaluation checks — and it
    was simply never read into the locale. Every email those workspaces built
    signed itself with the *workspace* name instead, which is an internal
    label: a sandbox workspace called "Bosant (real)" sent emails footed
    "BOSANT (REAL)".

    Returns the name recorded, or nothing if the crawl never found one. The
    merchant's own answer is never touched.
    """
    profile = get_profile(session, tenant_id)
    if profile is None:
        return None
    if profile.display_name:
        return None  # theirs, and not ours to overwrite

    found = str((profile.site_facts or {}).get("name") or "").strip()
    if not found:
        return None

    observed = dict(profile.locale_observed or {})
    if str(observed.get("display_name") or "").strip():
        return None
    sources = dict(observed.get("sources") or {})
    observed["display_name"] = found
    sources["display_name"] = locale.STRUCTURED
    observed["sources"] = sources
    profile.locale_observed = observed
    session.flush()
    log.info("brand_profile.display_name_backfilled", tenant=str(tenant_id), name=found)
    return found


def record_locale(
    session: Session, tenant_id: uuid.UUID, found: locale.Locale | None
) -> BrandProfile:
    """Store what the crawl read about language and currency.

    Replaced whole, like `site_facts`: it is a record of what was read and
    nobody's decision lives in it. The merchant's own answers are in their own
    columns and are not touched here — that is what makes a re-crawl safe.
    """
    profile = ensure_profile(session, tenant_id)
    profile.locale_observed = found.as_dict() if found is not None else {}
    session.flush()
    log.info(
        "brand_profile.locale_recorded",
        tenant=str(tenant_id),
        language=profile.locale_observed.get("language"),
        currency=profile.locale_observed.get("currency"),
    )
    return profile


def resolve_locale(session: Session, tenant_id: uuid.UUID) -> locale.Locale:
    """The locale to use: what the merchant stated over what was read.

    Three layers, weakest first. What the crawl read, then the currency the
    catalogue actually prices in — which is the one signal that comes from the
    shop's commerce rather than its markup, and the right tie-breaker when the
    markup says nothing — then whatever the merchant typed.

    Returns an empty Locale rather than a guess when nothing is known. A wrong
    currency is worse than an absent one: it would make the claim checker
    confidently wrong about money, which is the one thing it exists to be
    right about.
    """
    from sendox_api.models import Product

    profile = session.scalars(select(BrandProfile)).one_or_none()

    observed = locale.Locale()
    if profile and profile.locale_observed:
        raw = dict(profile.locale_observed)
        sources = raw.pop("sources", {}) or {}
        observed = locale.Locale(**{k: v for k, v in raw.items() if k in _LOCALE_FIELDS})
        observed.sources = dict(sources)

    if not observed.currency:
        priced = [
            row
            for (row,) in session.execute(
                select(Product.currency).where(Product.currency.is_not(None))
            )
            if row
        ]
        if priced:
            observed._offer(
                "currency",
                locale.detect("", catalogue_currencies=priced).currency,
                locale.CATALOGUE,
            )

    stated = locale.Locale(
        language=(profile.language if profile else None),
        currency=(profile.currency if profile else None),
        display_name=(profile.display_name if profile else None),
        sender_name=(profile.sender_name if profile else None),
        sender_email=(profile.sender_email if profile else None),
        footer_text=(profile.footer_text if profile else None),
    )
    return locale.merge(observed, stated)


_LOCALE_FIELDS = (
    "language",
    "currency",
    "display_name",
    "sender_name",
    "sender_email",
    "footer_text",
)
