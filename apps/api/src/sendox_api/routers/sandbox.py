"""Agent test-drives, and the shared template library.

Two unrelated things share a router because both are about *inspiration
rather than operation*: a workspace you can watch the agents work in without
anybody being emailed, and a library of campaign archetypes every workspace
can read.
"""

from typing import Any

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field

from sendox_api.db import global_session, tenant_session
from sendox_api.dependencies import CurrentUser, SettingsDep, Workspace
from sendox_api.models import Tenant
from sendox_api.services import public_brand, sandbox, templates, workspaces

router = APIRouter(tags=["sandbox"])


class TrySandboxIn(BaseModel):
    url: str = Field(..., max_length=300, description="The brand's public website")
    name: str | None = Field(default=None, max_length=120)


@router.post(
    "/sandbox/brands",
    status_code=status.HTTP_202_ACCEPTED,
    summary="Build a workspace from a brand's public pages and run every agent",
)
async def try_a_brand(
    payload: TrySandboxIn, user: CurrentUser, settings: SettingsDep
) -> dict[str, Any]:
    """Create the workspace, then hand the slow part to a worker.

    Accepted rather than created-and-done: the chain reads a site politely at
    one request a second and then makes three model calls, which is minutes,
    not milliseconds. The response carries the workspace so the caller can
    start polling immediately.
    """
    try:
        url = public_brand.normalise_url(payload.url)
    except public_brand.CannotIngest as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc

    name = (payload.name or "").strip() or public_brand.brand_name_from(url)

    with global_session(settings) as session:
        tenant, _ = workspaces.create_workspace(session, user, name, sandbox=True, source_url=url)
        tenant_id = tenant.id

    from sendox_api.tasks import run_sandbox_pipeline

    run_sandbox_pipeline.delay(str(tenant_id))

    return {
        "workspace": {"id": str(tenant_id), "name": name, "sandbox": True, "source_url": url},
        "note": "This workspace can never send email. It exists to watch the agents work.",
    }


@router.get("/workspaces/{workspace_id}/sandbox", summary="How far the agents have got")
async def sandbox_progress(workspace: Workspace, settings: SettingsDep) -> dict[str, Any]:
    with tenant_session(settings, workspace.tenant_id, workspace.user_id) as session:
        tenant = session.get(Tenant, workspace.tenant_id)
        report = sandbox.progress(session, workspace.tenant_id)
        return {
            "sandbox": bool(tenant and tenant.sandbox),
            "source_url": tenant.source_url if tenant else None,
            "finished": report.finished,
            "done": report.done_count,
            "total": len(report.stages),
            "message_id": str(report.message_id) if report.message_id else None,
            "stages": [
                {"key": s.key, "label": s.label, "done": s.done, "detail": s.detail}
                for s in report.stages
            ],
        }


@router.get("/templates", summary="Campaign archetypes, shared by every workspace")
async def list_templates(user: CurrentUser, settings: SettingsDep) -> dict[str, Any]:
    """The library is global, so this reads with no tenant context at all.

    Signed in, because it is product content rather than a public page — but
    deliberately not scoped to a workspace, since the rows are identical for
    everyone and belong to none of them.
    """
    del user
    with global_session(settings) as session:
        return {
            "templates": [
                {
                    "slug": t.slug,
                    "name": t.name,
                    "goal": t.goal,
                    "when_to_use": t.when_to_use,
                    "pitfall": t.pitfall,
                    "layout_id": t.layout_id,
                    "subject_examples": t.subject_examples,
                    "structure": t.structure,
                }
                for t in templates.catalogue(session)
            ]
        }


__all__ = ["router"]
