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
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, File, HTTPException, UploadFile, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from sendox_api.db import get_sessionmaker, global_session
from sendox_api.dependencies import PlatformAdmin, SettingsDep
from sendox_api.services import admin, templates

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
    with get_sessionmaker(settings)() as owner:
        row = templates.upsert(owner, slug, payload.model_dump())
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
        path = _library_dir(settings) / f"{slug}{suffix}"
        path.write_bytes(body)
        fields["image_url"] = f"{settings.tracking_origin}/library/{path.name}"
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

    path = _library_dir(settings) / f"{slug}{suffix}"
    path.write_bytes(body)

    url = f"{settings.tracking_origin}/library/{path.name}"
    with get_sessionmaker(settings)() as owner:
        templates.upsert(owner, slug, {"image_url": url})
        owner.commit()

    return {"slug": slug, "image_url": url, "bytes": len(body)}


@router.get("/library/{filename}", summary="Serve an uploaded design", include_in_schema=False)
async def serve_image(filename: str, settings: SettingsDep) -> FileResponse:
    """Public, because these are referenced from an `<img>` in the library.

    The name is matched against a pattern rather than joined and hoped for:
    `..` in a path segment is how a file server becomes a filesystem browser.
    """
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,78}\.(png|jpg|webp|gif)", filename):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Not Found")

    path = _library_dir(settings) / filename
    if not path.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Not Found")
    return FileResponse(path, headers={"Cache-Control": "public, max-age=86400"})
