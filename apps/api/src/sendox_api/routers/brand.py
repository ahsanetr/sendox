"""Brand onboarding and extracted-content endpoints (scope M6).

The split mirrors where the knowledge came from. `/brand/profile` is what the
merchant said, written by the onboarding wizard. `/brand/pages` is what the
crawler read, and is read-only apart from one decision the merchant owns:
whether a page represents them. Nothing here starts a crawl — that belongs to
the store it crawls, and lives under `/shopify/stores/{id}/index`.
"""

import uuid
from typing import Annotated, Any, Literal

import structlog
from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select

from sendox_api.db import tenant_session
from sendox_api.dependencies import SettingsDep, Workspace
from sendox_api.design import derive
from sendox_api.models import BrandTone, MemberRole
from sendox_api.services import brand_analysis, brand_context, brand_profile
from sendox_api.services.errors import InsufficientRole

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/workspaces/{workspace_id}/brand", tags=["brand"])

# How much of a page to send to the list view. The full text can be thousands of
# words and the list shows twenty of them; the detail endpoint serves the rest.
PREVIEW_CHARS = 280


class ProfileIn(BaseModel):
    """A partial update: every field is optional because the wizard saves per step.

    `None` means "not part of this request". An empty string means "clear this",
    which is a different thing and has to stay distinguishable — hence no
    `min_length` on the text fields.
    """

    what_you_sell: str | None = Field(default=None, max_length=4000)
    audience: str | None = Field(default=None, max_length=4000)
    tone: BrandTone | None = None
    never_say: str | None = Field(default=None, max_length=4000)
    voice_notes: str | None = Field(default=None, max_length=4000)
    logo_url: str | None = Field(default=None, max_length=2048)
    brand_colors: list[str] | None = Field(default=None, max_length=8)
    # The merchant's own version of a list Sendox observed. A list replaces
    # it; null puts Sendox's reading back.
    corrections: (
        dict[
            Literal["usps", "voice_markers", "vocabulary"],
            list[Annotated[str, Field(max_length=300)]] | None,
        ]
        | None
    ) = None
    # How the brand addresses its customers. Read off the shop, correctable
    # here, and never re-guessed afterwards.
    display_name: str | None = Field(default=None, max_length=200)
    sender_name: str | None = Field(default=None, max_length=200)
    sender_email: str | None = Field(default=None, max_length=320)
    footer_text: str | None = Field(default=None, max_length=4000)
    language: str | None = Field(default=None, max_length=16)
    currency: str | None = Field(default=None, max_length=3)


class ExclusionIn(BaseModel):
    excluded: bool


def _require_editor(workspace: Workspace, action: str) -> None:
    try:
        workspace.require(MemberRole.EDITOR)
    except InsufficientRole as exc:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            detail=f"{action} requires the {exc.required} role; you are {exc.actual}",
        ) from exc


def _addressing(session: Any, tenant_id: uuid.UUID) -> dict[str, Any]:
    """The resolved locale, field by field, with where each value came from."""
    found = brand_profile.resolve_locale(session, tenant_id)
    stated = brand_profile.get_profile(session, tenant_id)
    return {
        "display_name": found.display_name,
        "sender_name": found.sender_name,
        "sender_email": found.sender_email,
        "footer_text": found.footer_text,
        "language": found.language,
        "currency": found.currency,
        "sources": found.sources,
        # What the merchant has set themselves, so the screen can show which
        # boxes are their answer and which are ours.
        "yours": {
            "display_name": stated.display_name if stated else None,
            "sender_name": stated.sender_name if stated else None,
            "sender_email": stated.sender_email if stated else None,
            "footer_text": stated.footer_text if stated else None,
            "language": stated.language if stated else None,
            "currency": stated.currency if stated else None,
        },
    }


@router.get("/profile", summary="The brand onboarding answers")
async def read_profile(workspace: Workspace, settings: SettingsDep) -> dict[str, Any]:
    with tenant_session(settings, workspace.tenant_id, workspace.user_id) as session:
        profile = brand_profile.get_profile(session, workspace.tenant_id)
        if profile is None:
            # Not an error: a workspace that has not started onboarding is the
            # normal first state, and the UI needs a shape to render either way.
            return {
                "started": False,
                "complete": False,
                "what_you_sell": None,
                "audience": None,
                "tone": None,
                "never_say": None,
                "voice_notes": None,
                "logo_url": None,
                "brand_colors": [],
                "site_facts": {},
                "corrections": {},
                "addressing": {},
                "completed_at": None,
            }
        return {
            "started": True,
            "complete": profile.is_complete,
            "what_you_sell": profile.what_you_sell,
            "audience": profile.audience,
            "tone": profile.tone.value if profile.tone else None,
            "never_say": profile.never_say,
            "voice_notes": profile.voice_notes,
            "logo_url": profile.logo_url,
            "brand_colors": profile.brand_colors,
            # What the last crawl read off the storefront outside its pages'
            # text, and which expected pages it did not find.
            "site_facts": profile.site_facts or {},
            "corrections": profile.corrections or {},
            # How the brand addresses its customers, resolved: what the shop
            # says, with the merchant's own answers on top, and where each
            # value came from. The display name is what an email signs itself
            # with — not the workspace's name, which is an internal label.
            "addressing": _addressing(session, workspace.tenant_id),
            "completed_at": profile.completed_at.isoformat() if profile.completed_at else None,
        }


@router.put("/profile", summary="Save onboarding answers")
async def save_profile(
    payload: ProfileIn, workspace: Workspace, settings: SettingsDep
) -> dict[str, Any]:
    _require_editor(workspace, "editing the brand profile")

    with tenant_session(settings, workspace.tenant_id, workspace.user_id) as session:
        profile = brand_profile.update_profile(
            session,
            workspace.tenant_id,
            **payload.model_dump(exclude_unset=True),
        )
        result = {
            "complete": profile.is_complete,
            "completed_at": profile.completed_at.isoformat() if profile.completed_at else None,
        }
    log.info("brand.profile_saved", tenant=str(workspace.tenant_id), complete=result["complete"])
    return result


@router.get("/pages", summary="What the crawler read from the storefront")
async def list_pages(workspace: Workspace, settings: SettingsDep) -> dict[str, Any]:
    """The crawl, inspectable: every page, its word count and its images.

    This is the M6 exit criterion. Without it the only window onto what the AI
    learned is a similarity search, which can only show fragments of pages it
    already decided were relevant — exactly the wrong tool for finding the page
    that should not have been learned from.
    """
    with tenant_session(settings, workspace.tenant_id, workspace.user_id) as session:
        pages = brand_profile.pages_for(session, workspace.tenant_id)
        rows = [
            {
                "id": str(page.id),
                "url": page.url,
                "title": page.title,
                "kind": page.kind,
                "role": page.role,
                "word_count": page.word_count,
                "images": page.images,
                "included": page.is_included,
                "preview": page.text[:PREVIEW_CHARS],
                "crawled_at": page.crawled_at.isoformat(),
            }
            for page in pages
        ]
        return {
            "pages": rows,
            "counts": {
                "pages": len(pages),
                "included": sum(1 for page in pages if page.is_included),
                # Words that will actually reach the knowledge base, which is
                # the number worth showing: excluded pages are still listed but
                # contribute nothing.
                "words": sum(page.word_count for page in pages if page.is_included),
                "images": sum(len(page.images) for page in pages),
            },
        }


@router.get("/pages/{page_id}", summary="One page's full extracted text")
async def read_page(page_id: str, workspace: Workspace, settings: SettingsDep) -> dict[str, Any]:
    try:
        parsed = uuid.UUID(page_id)
    except ValueError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="page not found") from exc

    with tenant_session(settings, workspace.tenant_id, workspace.user_id) as session:
        pages = {page.id: page for page in brand_profile.pages_for(session, workspace.tenant_id)}
        page = pages.get(parsed)
        if page is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="page not found")
        return {
            "id": str(page.id),
            "url": page.url,
            "title": page.title,
            "kind": page.kind,
            "role": page.role,
            "word_count": page.word_count,
            "images": page.images,
            "included": page.is_included,
            "text": page.text,
            "crawled_at": page.crawled_at.isoformat(),
        }


@router.post("/pages/{page_id}/exclusion", summary="Include or exclude a page")
async def set_exclusion(
    page_id: str,
    payload: ExclusionIn,
    workspace: Workspace,
    settings: SettingsDep,
) -> dict[str, Any]:
    """Mark a page as unrepresentative, or put it back.

    Excluding does not delete: the merchant should be able to see what they
    dropped and reverse it. The next index run skips excluded pages, so the
    change only reaches the knowledge base when they ask for a re-index — which
    is the honest behaviour, since un-embedding is not something the vector
    store can do halfway.
    """
    _require_editor(workspace, "changing which pages are used")

    try:
        parsed = uuid.UUID(page_id)
    except ValueError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="page not found") from exc

    with tenant_session(settings, workspace.tenant_id, workspace.user_id) as session:
        page = brand_profile.set_page_excluded(
            session, workspace.tenant_id, parsed, payload.excluded
        )
        if page is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="page not found")
        return {
            "id": str(page.id),
            "included": page.is_included,
            "reindex_required": True,
        }


@router.get("/analysis", summary="What the agent concluded from this brand's data")
async def read_analysis(workspace: Workspace, settings: SettingsDep) -> dict[str, Any]:
    """The current analysis, its evidence, and the prompt that produced it."""
    with tenant_session(settings, workspace.tenant_id, workspace.user_id) as session:
        row = brand_analysis.latest(session, workspace.tenant_id)
        versions = [
            {
                "version": item.version,
                "generated_at": item.generated_at.isoformat(),
                "model": item.model,
                "current": item.superseded_at is None
                and row is not None
                and item.version == row.version,
            }
            for item in brand_analysis.history(session, workspace.tenant_id)
        ]
        if row is None:
            return {"generated": False, "versions": versions}
        return {
            "generated": True,
            "version": row.version,
            "generated_at": row.generated_at.isoformat(),
            "model": row.model,
            "input_tokens": row.input_tokens,
            "output_tokens": row.output_tokens,
            "analysis": row.analysis,
            "sources": row.sources,
            # The prompt is deliberately returned in full. A conclusion you
            # cannot trace to its input is one you cannot argue with.
            "prompt": row.prompt,
            "versions": versions,
        }


@router.post("/analysis", summary="Analyse this brand's data")
async def start_analysis(workspace: Workspace, settings: SettingsDep) -> dict[str, Any]:
    _require_editor(workspace, "analysing the brand")

    from sendox_api.tasks import analyse_brand

    task = analyse_brand.delay(str(workspace.tenant_id))
    return {"status": "queued", "task_id": task.id}


@router.post("/analysis/{version}/restore", summary="Make an older analysis current")
async def restore_analysis(
    version: int, workspace: Workspace, settings: SettingsDep
) -> dict[str, Any]:
    """Restore rather than delete: a later version may turn out to be better."""
    _require_editor(workspace, "restoring an analysis")

    with tenant_session(settings, workspace.tenant_id, workspace.user_id) as session:
        row = brand_analysis.restore(session, workspace.tenant_id, version)
        if row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="no such version")
        return {"version": row.version, "current": True}


@router.get("/context", summary="The composed context the writing agents use")
async def read_context(workspace: Workspace, settings: SettingsDep) -> dict[str, Any]:
    """Merchant answers and analysis in one object, each field keeping its source.

    This is what the agents will actually be given, returned verbatim so that
    what the merchant reviews and what the model receives cannot drift apart.
    """
    with tenant_session(settings, workspace.tenant_id, workspace.user_id) as session:
        context = brand_context.compose(session, workspace.tenant_id)
        return {"context": context, "as_prompt": brand_context.as_prompt_block(context)}


class KitOverridesIn(BaseModel):
    """A sparse patch. Only the fields a person actually changed."""

    overrides: dict[str, Any] = Field(default_factory=dict)
    # Overrides to forget, as `colors.sale` or `announcement`, so the value
    # read from the storefront shows through again.
    reset: list[str] = Field(default_factory=list, max_length=200)


@router.get("/kit", summary="The brand kit: what we derived and what you changed")
async def read_kit(workspace: Workspace, settings: SettingsDep) -> dict[str, Any]:
    with tenant_session(settings, workspace.tenant_id, workspace.user_id) as session:
        kit = derive.load(session, workspace.tenant_id)
        derived, overrides = derive.layers(session, workspace.tenant_id)
        colour_sources = derive.provenance(session)
    return {
        "kit": kit.model_dump(),
        "derived": derived,
        "overrides": overrides,
        # Where each derived colour came from: read off the site, worked out
        # from something that was, or ours because the site said nothing.
        "colour_sources": colour_sources,
    }


@router.post("/kit/refresh", summary="Re-derive from current brand knowledge")
async def refresh_kit(workspace: Workspace, settings: SettingsDep) -> dict[str, Any]:
    """Overrides survive. That is the point of storing them separately."""
    _require_editor(workspace, "refreshing the brand kit")
    with tenant_session(settings, workspace.tenant_id, workspace.user_id) as session:
        kit = derive.load(session, workspace.tenant_id, refresh=True)
        derived, overrides = derive.layers(session, workspace.tenant_id)
        return {
            "kit": kit.model_dump(),
            "derived": derived,
            "overrides": overrides,
            "colour_sources": derive.provenance(session),
        }


@router.patch("/kit", summary="Override part of the brand kit")
async def patch_kit(
    payload: KitOverridesIn, workspace: Workspace, settings: SettingsDep
) -> dict[str, Any]:
    _require_editor(workspace, "editing the brand kit")
    try:
        with tenant_session(settings, workspace.tenant_id, workspace.user_id) as session:
            kit = derive.set_overrides(
                session, workspace.tenant_id, payload.overrides, payload.reset
            )
            body = kit.model_dump()
            derived, overrides = derive.layers(session, workspace.tenant_id)
            colour_sources = derive.provenance(session)
    except ValidationError as exc:
        # Rejected now rather than at the next render, when whoever typed it
        # is no longer looking at the form. The last line is the reason; the
        # first is only the model's name.
        reason = str(exc).strip().splitlines()[-1].strip()
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail=reason) from exc
    return {
        "kit": body,
        "derived": derived,
        "overrides": overrides,
        "colour_sources": colour_sources,
    }


# ------------------------------------------------------------------ pictures


class PictureIn(BaseModel):
    """A picture the merchant points at, by its address."""

    url: str = Field(min_length=10, max_length=2048, pattern=r"^https?://")


class PicturePatch(BaseModel):
    """What a merchant may say about a picture. Anything left out is left alone."""

    pinned: bool | None = None
    excluded: bool | None = None
    shot: str | None = Field(default=None, pattern="^(scene|product|detail|graphic)$")
    subject: str | None = Field(default=None, max_length=300)


def _picture(row: Any) -> dict[str, Any]:
    from sendox_api.services import assets

    return {
        "id": str(row.id),
        "url": row.url,
        "name": row.name,
        "source": row.source,
        "shot": assets.shot_of(row),
        "subject": row.subject,
        "mood": row.mood,
        "width": row.width,
        "height": row.height,
        "orientation": row.orientation,
        "pinned": assets.is_pinned(row),
        "excluded": row.rejected == assets.EXCLUDED,
    }


@router.get("/pictures", summary="The pictures an email may use")
async def list_pictures(workspace: Workspace, settings: SettingsDep) -> dict[str, Any]:
    """Every picture the designer can choose from, and the ones set aside.

    Pictures the filters rejected on their own — icons, duplicates, things too
    small for an email column — are not listed. They were never candidates,
    and showing two hundred payment-method icons would bury the forty
    photographs the page is for.
    """
    from sqlalchemy import or_, select

    from sendox_api.models import BrandAsset
    from sendox_api.services import assets

    with tenant_session(settings, workspace.tenant_id, workspace.user_id) as session:
        rows = session.scalars(
            select(BrandAsset)
            .where(or_(BrandAsset.rejected.is_(None), BrandAsset.rejected == assets.EXCLUDED))
            .order_by(BrandAsset.width.desc())
        ).all()
        pictures = [_picture(row) for row in rows]

    # Pinned, then scenes, then the rest: the order the designer is shown.
    order = {"scene": 0, "detail": 1, "product": 2, "graphic": 3}
    pictures.sort(key=lambda p: (p["excluded"], not p["pinned"], order.get(p["shot"], 9)))
    usable = [p for p in pictures if not p["excluded"]]
    return {
        "pictures": pictures,
        "counts": {
            "usable": len(usable),
            "scenes": sum(1 for p in usable if p["shot"] == "scene"),
            "products": sum(1 for p in usable if p["shot"] == "product"),
            "described": sum(1 for p in usable if p["subject"]),
            "excluded": len(pictures) - len(usable),
        },
    }


@router.post("/pictures", summary="Add a picture by its address")
async def add_picture(
    payload: PictureIn, workspace: Workspace, settings: SettingsDep
) -> dict[str, Any]:
    _require_editor(workspace, "adding a picture")
    from sendox_api.services import assets

    with tenant_session(settings, workspace.tenant_id, workspace.user_id) as session:
        row = await assets.add_by_url(session, workspace.tenant_id, payload.url)
        if row is None:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="That address could not be read as a picture. Check the link opens an "
                "image, and that it is at least 400 pixels wide.",
            )
        if row.rejected is not None and row.rejected != assets.EXCLUDED:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"That picture cannot be used in an email: {row.rejected}.",
            )
        return {"picture": _picture(row)}


@router.patch("/pictures/{picture_id}", summary="Pin, set aside or describe a picture")
async def update_picture(
    picture_id: uuid.UUID, payload: PicturePatch, workspace: Workspace, settings: SettingsDep
) -> dict[str, Any]:
    _require_editor(workspace, "changing a picture")
    from sendox_api.models import BrandAsset
    from sendox_api.services import assets

    with tenant_session(settings, workspace.tenant_id, workspace.user_id) as session:
        row = session.get(BrandAsset, picture_id)
        if row is None or (row.rejected is not None and row.rejected != assets.EXCLUDED):
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="no such picture")

        meta = dict(row.meta or {})
        if payload.pinned is not None:
            meta["pinned"] = payload.pinned
        if payload.shot is not None:
            meta["shot"] = payload.shot
            # Marked as theirs, so a later crawl never clears it away.
            meta["shot_by"] = "merchant"
        row.meta = meta
        if payload.excluded is not None:
            row.rejected = assets.EXCLUDED if payload.excluded else None
            if payload.excluded:
                # A picture cannot be both the one to lead with and the one
                # never to use.
                row.meta = {**meta, "pinned": False}
        if payload.subject is not None:
            row.subject = payload.subject.strip() or None
        session.flush()
        return {"picture": _picture(row)}


class SwatchIn(BaseModel):
    """A colour the merchant is telling us, for a colourway we guessed at."""

    colour: str = Field(..., min_length=1, max_length=200)
    hex: str = Field(..., min_length=4, max_length=8)


@router.get("/swatches", summary="The colours each colourway comes in")
async def read_swatches(workspace: Workspace, settings: SettingsDep) -> dict[str, Any]:
    """Grouped by family, because that is how a merchant thinks about them.

    Each colour carries where its hex came from and how sure we are, so the
    screen can show a dot for the ones we trust and ask about the rest rather
    than presenting a guess as a fact.
    """
    from sendox_api.models import Product
    from sendox_api.services import catalogue

    with tenant_session(settings, workspace.tenant_id, workspace.user_id) as session:
        rows = [
            row
            for row in session.scalars(select(Product).order_by(Product.title))
            if row.family_key
        ]
        families: list[dict[str, Any]] = []
        for family in catalogue.families(rows):
            colours: list[dict[str, Any]] = []
            for member in family.members:
                if not member.family_variant:
                    continue
                colours.append(
                    {
                        "colour": member.family_variant,
                        "product": member.title,
                        "hex": member.swatch_hex,
                        "confidence": round(member.swatch_confidence, 3),
                        "source": member.swatch_source,
                        "note": member.swatch_note,
                        "trusted": member.swatch_trusted,
                        "image_url": member.image_url,
                    }
                )
            if colours:
                families.append({"family": family.key, "colours": colours})
        return {
            "families": families,
            "counts": {
                "colours": sum(len(f["colours"]) for f in families),
                "trusted": sum(1 for f in families for c in f["colours"] if c["trusted"]),
            },
        }


@router.put("/swatches", summary="Correct the colour of a colourway")
async def correct_swatch(
    payload: SwatchIn, workspace: Workspace, settings: SettingsDep
) -> dict[str, Any]:
    """The merchant's own answer, which wins and is never re-guessed.

    They are looking at the product; we are looking at a photograph of it.
    A later crawl leaves this alone.
    """
    _require_editor(workspace, "setting a colour")
    from sendox_api.models import Product
    from sendox_api.services import swatch

    with tenant_session(settings, workspace.tenant_id, workspace.user_id) as session:
        row = session.scalars(
            select(Product).where(Product.family_variant == payload.colour)
        ).first()
        if row is None:
            raise HTTPException(
                status.HTTP_404_NOT_FOUND, detail=f"no colourway called {payload.colour!r}"
            )
        try:
            changed = swatch.correct(
                session, workspace.tenant_id, title=row.title, hex_value=payload.hex
            )
        except ValueError as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
        return {"colour": payload.colour, "hex": payload.hex.strip().lower(), "rows": changed}


@router.post("/swatches/refresh", summary="Read the colours off the photographs again")
async def refresh_swatches(workspace: Workspace, settings: SettingsDep) -> dict[str, Any]:
    """Queued: one image per colourway, a second apart."""
    _require_editor(workspace, "reading colours")
    from sendox_api.tasks import read_swatch_colours

    task = read_swatch_colours.delay(str(workspace.tenant_id))
    return {"status": "queued", "task_id": task.id}


@router.post("/pictures/refresh", summary="Look for this brand's pictures again")
async def refresh_pictures(workspace: Workspace, settings: SettingsDep) -> dict[str, Any]:
    """Queued, because it downloads and measures up to a hundred images."""
    _require_editor(workspace, "collecting pictures")
    from sendox_api.tasks import collect_pictures

    task = collect_pictures.delay(str(workspace.tenant_id))
    return {"status": "queued", "task_id": task.id}
