"""The operator dashboard: every workspace, and the shared library.

Left out of the OpenAPI schema and answering 404 to anyone not on the
allowlist, so an ordinary merchant cannot tell it is here.

Two different sessions, for two different reasons. Listing and deleting
workspaces uses an application session, because `tenants` carries no policy
and the counts come from stepping into each workspace properly. Writing to
the template library needs an owner session, because the app role holds
SELECT on that table and nothing else — which is the protection working.
"""

import re
import uuid
from hashlib import sha256
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, File, HTTPException, UploadFile, status
from pydantic import BaseModel, Field

from sendox_api.db import get_sessionmaker, global_session
from sendox_api.dependencies import PlatformAdmin, SettingsDep
from sendox_api.services import admin, asset_store, templates

router = APIRouter(prefix="/admin", tags=["admin"], include_in_schema=False)


@router.get("/tenants", summary="Every workspace on this installation")
async def list_tenants(operator: PlatformAdmin, settings: SettingsDep) -> dict[str, Any]:
    del operator
    with global_session(settings) as session:
        rows = admin.tenants(settings, session)

    return {
        "tenants": [
            {
                "id": str(row.id),
                "name": row.name,
                "slug": row.slug,
                "sandbox": row.sandbox,
                "source_url": row.source_url,
                "created_at": row.created_at,
                "owners": row.owners,
                "counts": {
                    "contacts": row.contacts,
                    "products": row.products,
                    "messages": row.messages,
                    "renders": row.renders,
                    "sends": row.sends,
                    "tracking_events": row.tracking_events,
                },
                "total_rows": row.total_rows,
            }
            for row in rows
        ],
        "totals": {
            "workspaces": len(rows),
            "sandbox": sum(1 for row in rows if row.sandbox),
            "contacts": sum(row.contacts for row in rows),
            "sends": sum(row.sends for row in rows),
        },
    }


@router.delete("/tenants/{tenant_id}", summary="Remove a workspace and everything in it")
async def remove_tenant(
    tenant_id: uuid.UUID, operator: PlatformAdmin, settings: SettingsDep
) -> dict[str, Any]:
    try:
        with global_session(settings) as session:
            name = admin.delete_tenant(session, tenant_id, actor_email=operator.email)
    except LookupError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return {"deleted": True, "name": name}


class TemplateIn(BaseModel):
    name: str = Field(..., max_length=120)
    goal: str = ""
    when_to_use: str = ""
    pitfall: str = ""
    notes: str = ""
    kind: str = Field(default="archetype", max_length=20)
    layout_id: str = Field(default="announcement", max_length=40)
    image_url: str | None = Field(default=None, max_length=500)
    subject_examples: list[str] = Field(default_factory=list)
    structure: list[str] = Field(default_factory=list)
    position: int = 100
    # What this reference is. Empty means untagged, which is honest; the
    # import flow fills these and an operator corrects them.
    industry: str = Field(default="", max_length=60)
    email_type: str = Field(default="", max_length=40)
    layout_pattern: str = Field(default="", max_length=40)
    why_it_works: str = ""
    provenance: str = Field(default="curated", max_length=20)
    source_brand: str = Field(default="", max_length=120)
    # Whether this may be shown to workspaces other than the source brand's.
    # False unless somebody says otherwise, including for what we curate.
    consent: bool = False


def _as_dict(row: Any) -> dict[str, Any]:
    return {
        "slug": row.slug,
        "name": row.name,
        "kind": row.kind,
        "goal": row.goal,
        "when_to_use": row.when_to_use,
        "pitfall": row.pitfall,
        "notes": row.notes,
        "layout_id": row.layout_id,
        "image_url": row.image_url,
        "subject_examples": row.subject_examples,
        "structure": row.structure,
        "position": row.position,
    }


@router.get("/templates", summary="The shared library, for editing")
async def list_templates(operator: PlatformAdmin, settings: SettingsDep) -> dict[str, Any]:
    del operator
    with global_session(settings) as session:
        return {"templates": [_as_dict(row) for row in templates.catalogue(session)]}


@router.put("/templates/{slug}", summary="Create or edit one entry")
async def put_template(
    slug: str, payload: TemplateIn, operator: PlatformAdmin, settings: SettingsDep
) -> dict[str, Any]:
    """An owner session, because the app role cannot write this table.

    Edits survive a deploy: `templates.sync` only inserts entries that are
    missing, so the database is the source of truth once seeded.
    """
    del operator
    try:
        with get_sessionmaker(settings)() as owner:
            row = templates.upsert(owner, slug, payload.model_dump())
            body = _as_dict(row)
            owner.commit()
    except templates.NotEditable as exc:
        # 422 rather than 500: the request is the thing that is wrong, and
        # the message names the field so the caller can fix it.
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    return body


@router.post("/templates/{slug}/reread", summary="Describe this design again")
async def reread_template(
    slug: str, operator: PlatformAdmin, settings: SettingsDep
) -> dict[str, Any]:
    """Run the model over the stored design and rewrite the entry.

    A separate action rather than something `replace` does on its own.
    Replacing a design means two different things: a better export of the
    same email, where the description is still right and rewriting it would
    throw away whatever an operator had corrected — and a different email
    entirely, where the description is now a lie. Only the person holding the
    file knows which, so they say.

    The slug is kept. It is in URLs and in `sync`, and a re-read is an edit to
    one entry rather than a new one.
    """
    del operator
    directory = _library_dir(settings)
    path = next(iter(directory.glob(f"{slug}.*")), None)
    if path is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, detail="this entry has no stored design to read"
        )

    media = {v: k for k, v in IMAGE_TYPES.items()}.get(path.suffix, "image/png")
    try:
        fields = await templates.analyse(settings, path.read_bytes(), media)
    except templates.CannotAnalyse as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc

    with get_sessionmaker(settings)() as owner:
        row = templates.upsert(owner, slug, fields)
        body = _as_dict(row)
        owner.commit()
    return body


@router.delete("/templates/{slug}", summary="Remove one entry")
async def remove_template(
    slug: str, operator: PlatformAdmin, settings: SettingsDep
) -> dict[str, Any]:
    del operator
    with get_sessionmaker(settings)() as owner:
        removed = templates.remove(owner, slug)
        owner.commit()

    if removed:
        # The row is the only thing that referenced the file. Leaving it is
        # how a library fills with pictures of nothing. The extension is not
        # recorded on the row, so every one it could have been is removed;
        # an absent object is not an error.
        for extension in (".png", ".jpg", ".jpeg", ".webp", ".gif"):
            asset_store.delete(settings, asset_store.library_key(f"{slug}{extension}"))
    if not removed:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="no such template")
    return {"deleted": True, "slug": slug}


__all__ = ["router"]


# What a browser will actually render, and what we are willing to serve back.
# An allowlist rather than a blocklist: the question is "is this an image we
# chose to support", not "is this one of the dangerous things we thought of".
IMAGE_TYPES = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/webp": ".webp",
    "image/gif": ".gif",
}
MAX_IMAGE_BYTES = 12 * 1024 * 1024


def _library_dir(settings: SettingsDep) -> Path:
    directory = Path(settings.library_dir)
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def _store_design(settings: SettingsDep, slug: str, body: bytes, suffix: str) -> str:
    """Write a design, replacing whatever that slug had before.

    Two things a naive write gets wrong, and both showed up on the first
    replace.

    Old files are removed. A slug uploaded as PNG and replaced with WebP left
    both on disk, and the one not referenced was simply litter nobody would
    ever look for.

    The URL carries a version. Images are served with a day of cache and sit
    behind Cloudflare, so a replacement written to the same name keeps
    serving the old picture to everyone who has seen it — the card looks
    unchanged and the upload looks broken. Changing the URL is what actually
    busts a cache; shortening the lifetime only shortens the lie.
    """
    # Replacing an entry's picture: the old extension may differ from the new
    # one, and the unreferenced file would be litter nobody looks for.
    for extension in (".png", ".jpg", ".jpeg", ".webp", ".gif"):
        if extension != suffix:
            asset_store.delete(settings, asset_store.library_key(f"{slug}{extension}"))

    filename = f"{slug}{suffix}"
    url = asset_store.put(
        settings,
        asset_store.library_key(filename),
        body,
        content_type=_media_type(suffix),
        cache_control=asset_store.LIBRARY_CACHE,
    )
    version = sha256(body).hexdigest()[:10]
    # Local mode serves this itself; S3 returns the object's own URL.
    if url.startswith("/"):
        url = f"{settings.tracking_origin}{url}"
    return f"{url}?v={version}"


def _media_type(suffix: str) -> str:
    return {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".webp": "image/webp",
        ".gif": "image/gif",
    }.get(suffix, "application/octet-stream")


@router.post(
    "/templates",
    status_code=status.HTTP_201_CREATED,
    summary="Upload a design and let the model catalogue it",
)
async def add_design(
    file: Annotated[UploadFile, File()],
    operator: PlatformAdmin,
    settings: SettingsDep,
) -> dict[str, Any]:
    """Upload a design with no slug, no name and no form to fill in.

    The library is only useful if it is easy to grow, and making somebody
    invent a slug and write six fields before they can add one picture is how
    a library stays at twelve entries forever. So the model looks at the
    design and drafts the entry; the operator edits it afterwards.

    The image is stored even when the model cannot read it. A design in the
    library with a thin description is recoverable by editing; a failed upload
    that threw the file away is not.
    """
    del operator
    suffix = IMAGE_TYPES.get(file.content_type or "")
    if suffix is None:
        raise HTTPException(
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=f"upload a PNG, JPEG, WebP or GIF — not {file.content_type!r}",
        )

    body = await file.read(MAX_IMAGE_BYTES + 1)
    if len(body) > MAX_IMAGE_BYTES:
        raise HTTPException(
            status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"images must be under {MAX_IMAGE_BYTES // (1024 * 1024)}MB",
        )
    if not body:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail="the file was empty")

    try:
        fields = await templates.analyse(settings, body, file.content_type or "image/png")
        note = ""
    except templates.CannotAnalyse as exc:
        # Keep the design, say plainly that the description is missing. The
        # operator can write it; they cannot recover a file we discarded.
        fields = {"name": Path(file.filename or "design").stem[:120], "kind": "reference"}
        note = f"The model could not read this design: {exc}. Describe it by hand."

    with get_sessionmaker(settings)() as owner:
        slug = templates.slug_for(owner, str(fields["name"]))
        fields["image_url"] = _store_design(settings, slug, body, suffix)
        row = templates.upsert(owner, slug, fields)
        body_out = _as_dict(row)
        owner.commit()

    return {"template": body_out, "note": note}


@router.post("/templates/{slug}/image", summary="Upload the design for one entry")
async def upload_image(
    slug: str,
    file: Annotated[UploadFile, File()],
    operator: PlatformAdmin,
    settings: SettingsDep,
) -> dict[str, Any]:
    """Store an image and point the template at it.

    The filename on disk is derived from the slug, never from what the browser
    sent: an uploaded name is attacker-controlled and `../../etc/passwd` is a
    filename. The slug has already been through the URL router, and is checked
    again here because a guarantee that lives somewhere else is not one.
    """
    del operator
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,78}", slug):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail="bad slug")

    suffix = IMAGE_TYPES.get(file.content_type or "")
    if suffix is None:
        raise HTTPException(
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=f"upload a PNG, JPEG, WebP or GIF — not {file.content_type!r}",
        )

    body = await file.read(MAX_IMAGE_BYTES + 1)
    if len(body) > MAX_IMAGE_BYTES:
        raise HTTPException(
            status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"images must be under {MAX_IMAGE_BYTES // (1024 * 1024)}MB",
        )
    if not body:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail="the file was empty")

    url = _store_design(settings, slug, body, suffix)
    with get_sessionmaker(settings)() as owner:
        templates.upsert(owner, slug, {"image_url": url})
        owner.commit()

    return {"slug": slug, "image_url": url, "bytes": len(body)}
