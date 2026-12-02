"""Polling what the agents are doing.

The id is a workspace's job, not a Celery task id. That matters: a Celery
id is a bare string with no owner, so an endpoint taking one has to
remember to check. A job row carries `tenant_id`, which means row-level
security answers that question and nobody can forget to ask it.
"""

import uuid
from typing import Any

from fastapi import APIRouter, HTTPException, status

from sendox_api.db import tenant_session
from sendox_api.dependencies import SettingsDep, Workspace
from sendox_api.services import jobs

router = APIRouter(prefix="/workspaces/{workspace_id}/jobs", tags=["jobs"])


@router.get("/{job_id}", summary="How a piece of work is going")
async def read_job(
    job_id: uuid.UUID, workspace: Workspace, settings: SettingsDep
) -> dict[str, Any]:
    """One job.

    404 for a job belonging to another workspace rather than 403: whether
    an id exists is itself something a stranger should not learn, and RLS
    makes that the natural answer rather than a thing to remember.
    """
    with tenant_session(settings, workspace.tenant_id, workspace.user_id) as session:
        job = jobs.get(session, job_id)
        if job is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="no such job")
        return jobs.as_dict(job)


@router.get("", summary="Recent work in this workspace")
async def list_jobs(workspace: Workspace, settings: SettingsDep) -> dict[str, Any]:
    with tenant_session(settings, workspace.tenant_id, workspace.user_id) as session:
        return {"jobs": [jobs.as_dict(job) for job in jobs.recent(session)]}


__all__ = ["router"]
