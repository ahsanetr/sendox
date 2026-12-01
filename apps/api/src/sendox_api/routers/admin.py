"""The operator dashboard: every workspace, and the shared library.

Left out of the OpenAPI schema and answering 404 to anyone not on the
allowlist, so an ordinary merchant cannot tell it is here.

Two different sessions, for two different reasons. Listing and deleting
workspaces uses an application session, because `tenants` carries no policy
and the counts come from stepping into each workspace properly. Writing to
the template library needs an owner session, because the app role holds
SELECT on that table and nothing else — which is the protection working.
"""

import uuid
from typing import Any

from fastapi import APIRouter, HTTPException, status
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
