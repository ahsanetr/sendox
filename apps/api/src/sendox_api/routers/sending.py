"""Sending domains, and what Amazon will currently let us do (scope M16).

The wizard behind this is four screens — add a domain, copy these records,
check them, choose a From address — and three endpoints, because the fourth
screen is the merchant's DNS dashboard and no API of ours is involved.

`POST /check` is not idempotent in the REST sense: it performs DNS lookups and
writes what it found. It is a POST for that reason, and because a GET that
costs five network round trips is a GET somebody will put in a polling loop.
"""

import uuid
from typing import Any

import structlog
from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select

from sendox_api.clients import ses
from sendox_api.db import tenant_session
from sendox_api.dependencies import SettingsDep, Workspace
from sendox_api.models import MemberRole, SendingDomain, SendRun
from sendox_api.services import sender, sending_domains, tracking
from sendox_api.services.errors import InsufficientRole
from sendox_api.services.sending_domains import InvalidDomain

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/workspaces/{workspace_id}/sending", tags=["sending"])


class DomainIn(BaseModel):
    domain: str = Field(min_length=3, max_length=253)


class SenderIn(BaseModel):
    """The From a campaign goes out under.

    The local part only: the domain is the authenticated one and is not the
    merchant's to retype. Letting them supply a full address invites a typo
    that sends from a domain nothing has authenticated.
    """

    from_address: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9._%+-]+$")
    from_name: str | None = Field(default=None, max_length=128)


def _require_editor(workspace: Workspace, action: str) -> None:
    try:
        workspace.require(MemberRole.EDITOR)
    except InsufficientRole as exc:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            detail=f"{action} requires the {exc.required} role; you are {exc.actual}",
        ) from exc


def _require_admin(workspace: Workspace, action: str) -> None:
    """Domains are an admin concern, not an editor's.

    Adding a sending domain changes what the brand's mail is signed as. That
    is closer to changing the company letterhead than to writing a letter.
    """
    try:
        workspace.require(MemberRole.ADMIN)
    except InsufficientRole as exc:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            detail=f"{action} requires the {exc.required} role; you are {exc.actual}",
        ) from exc


def _detail(row: SendingDomain, records: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "domain": row.domain,
        "status": row.status.value,
        "ses_verified": row.ses_verified,
        "dkim_status": row.dkim_status,
        "note": row.note,
        "from_address": row.from_address,
        "from_name": row.from_name,
        "sender": row.sender,
        "records": records if records is not None else row.dns_findings,
        "last_checked_at": row.last_checked_at.isoformat() if row.last_checked_at else None,
        "verified_at": row.verified_at.isoformat() if row.verified_at else None,
    }


def _quota(settings: SettingsDep) -> dict[str, Any] | None:
    """What SES will allow, or nothing if it cannot be asked.

    Returned as part of the page rather than as its own endpoint, because
    "can I send, and how many" is one question and splitting it across two
    requests means a UI that can show half an answer.
    """
    if not ses.is_configured(settings):
        return None
    try:
        return ses.quota(settings).as_log()
    except (ses.SesUnavailable, ses.SesRejected) as exc:
        log.warning("sending.quota_unavailable", error=str(exc))
        return None


@router.get("", summary="Sending domains and the current SES limits")
async def read_sending(workspace: Workspace, settings: SettingsDep) -> dict[str, Any]:
    with tenant_session(settings, workspace.tenant_id, workspace.user_id) as session:
        rows = list(session.scalars(select(SendingDomain).order_by(SendingDomain.created_at)))
        return {
            "configured": ses.is_configured(settings),
            "region": settings.aws_region,
            "quota": _quota(settings),
            "domains": [_detail(row) for row in rows],
        }


@router.post("/domains", status_code=status.HTTP_201_CREATED, summary="Add a sending domain")
async def add_domain(
    payload: DomainIn, workspace: Workspace, settings: SettingsDep
) -> dict[str, Any]:
    _require_admin(workspace, "adding a sending domain")

    if not ses.is_configured(settings):
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="AWS credentials are not configured, so no domain can be registered.",
        )
    with tenant_session(settings, workspace.tenant_id, workspace.user_id) as session:
        try:
            row = sending_domains.register(
                settings,
                session,
                workspace.tenant_id,
                payload.domain,
                created_by=workspace.user_id,
            )
        except InvalidDomain as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
        except ses.SesRejected as exc:
            raise HTTPException(
                status.HTTP_502_BAD_GATEWAY, detail=f"Amazon refused the domain: {exc}"
            ) from exc
        except ses.SesUnavailable as exc:
            raise HTTPException(
                status.HTTP_503_SERVICE_UNAVAILABLE, detail=f"Amazon is unreachable: {exc}"
            ) from exc
        # The records are computed rather than read back: this is the one
        # moment the merchant needs them, and they have never been checked.
        records = [
            record.as_log()
            for record in sending_domains.records_for(
                row, reporting_address=_reporting_address(workspace)
            )
        ]
        return _detail(row, records)


@router.post("/domains/{domain_id}/check", summary="Look at DNS and at Amazon")
async def check_domain(
    domain_id: uuid.UUID, workspace: Workspace, settings: SettingsDep
) -> dict[str, Any]:
    with tenant_session(settings, workspace.tenant_id, workspace.user_id) as session:
        row = session.get(SendingDomain, domain_id)
        if row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="no such domain")
        findings = sending_domains.check(
            settings, session, row, reporting_address=_reporting_address(workspace)
        )
        return _detail(row, [finding.as_log() for finding in findings])


@router.patch("/domains/{domain_id}", summary="Set the address campaigns send from")
async def set_sender(
    domain_id: uuid.UUID, payload: SenderIn, workspace: Workspace, settings: SettingsDep
) -> dict[str, Any]:
    _require_admin(workspace, "changing the sending address")

    with tenant_session(settings, workspace.tenant_id, workspace.user_id) as session:
        row = session.get(SendingDomain, domain_id)
        if row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="no such domain")
        row.from_address = f"{payload.from_address}@{row.domain}"
        row.from_name = (payload.from_name or "").strip() or None
        session.flush()
        return _detail(row)


@router.delete(
    "/domains/{domain_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Remove a sending domain",
)
async def remove_domain(domain_id: uuid.UUID, workspace: Workspace, settings: SettingsDep) -> None:
    _require_admin(workspace, "removing a sending domain")

    with tenant_session(settings, workspace.tenant_id, workspace.user_id) as session:
        row = session.get(SendingDomain, domain_id)
        if row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="no such domain")
        domain = row.domain
        session.delete(row)
        session.flush()

    # Amazon second, and failure here is logged rather than raised: the row is
    # already gone, the merchant's intent is satisfied, and a stale SES
    # identity costs nothing and can be removed by hand. Raising would leave
    # them with a 500 after a delete that worked.
    try:
        ses.delete_identity(settings, domain)
    except (ses.SesUnavailable, ses.SesRejected, ses.SesNotConfigured) as exc:
        log.warning("sending.identity_not_removed", domain=domain, error=str(exc))


def _reporting_address(workspace: Workspace) -> str | None:
    """Where DMARC reports should go.

    The signed-in user, because the alternative — an address we own — would
    make us the recipient of a brand's authentication failures, which is their
    data and not ours to hold.
    """
    return getattr(workspace.user, "email", None)


# ----------------------------------------------------------------- send runs


class SendIn(BaseModel):
    """Start a dispatch.

    No audience field. In this phase the audience is "everyone who consented",
    computed server-side — M13's audience builder is what makes it a choice,
    and accepting a recipient list before that exists would be accepting one
    nothing has validated.
    """

    confirm: bool = Field(
        default=False,
        description="Must be true. Sending is irreversible and a stray POST should not do it.",
    )


class StopIn(BaseModel):
    reason: str = Field(default="", max_length=500)


def _run_detail(run: SendRun) -> dict[str, Any]:
    return {
        "id": str(run.id),
        "message_id": str(run.message_id),
        "status": run.status.value,
        "sender": run.sender,
        "subject": run.subject,
        "total": run.total,
        "sent": run.sent_count,
        "failed": run.failed_count,
        "suppressed": run.suppressed_count,
        "done": run.done,
        "stop_reason": run.stop_reason,
        "started_at": run.started_at.isoformat() if run.started_at else None,
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
    }


def _engagement_detail(report: tracking.Engagement) -> dict[str, Any]:
    """Opens and clicks, with the machine traffic kept separate.

    Rates are returned alongside the counts rather than left to the client:
    there is one correct denominator (delivered, not total) and one correct
    numerator (people, not events), and a second implementation of that choice
    in TypeScript is a second chance to get it wrong.
    """
    return {
        "delivered": report.delivered,
        "opens": report.opens,
        "openers": report.openers,
        "machine_opens": report.machine_opens,
        "clicks": report.clicks,
        "clickers": report.clickers,
        "open_rate": round(report.open_rate, 4),
        "click_rate": round(report.click_rate, 4),
        "click_to_open": round(report.click_to_open, 4),
        "links": [
            {
                "position": link.position,
                "url": link.url,
                "label": link.label,
                "clicks": link.clicks,
                "people": link.people,
            }
            for link in report.links
        ],
    }


@router.get("/runs/{message_id}", summary="The latest dispatch of this message")
async def read_run(
    message_id: uuid.UUID, workspace: Workspace, settings: SettingsDep
) -> dict[str, Any]:
    with tenant_session(settings, workspace.tenant_id, workspace.user_id) as session:
        run = sender.latest_run(session, message_id)
        if run is None:
            return {"run": None, "engagement": None}
        return {
            "run": _run_detail(run),
            "engagement": _engagement_detail(tracking.engagement(session, run.id)),
        }


@router.post(
    "/runs/{message_id}",
    status_code=status.HTTP_202_ACCEPTED,
    summary="Send an approved message to everyone who consented",
)
async def start_run(
    message_id: uuid.UUID, payload: SendIn, workspace: Workspace, settings: SettingsDep
) -> dict[str, Any]:
    """The irreversible one. ADMIN, and an explicit confirm.

    Everything the guards check is checked synchronously, so a run that
    cannot go refuses here with a reason rather than dying in a worker. Only
    once the rows are written does anything get queued.
    """
    _require_admin(workspace, "sending a message")

    if not payload.confirm:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="sending is irreversible; set confirm to true",
        )

    with tenant_session(settings, workspace.tenant_id, workspace.user_id) as session:
        try:
            planned = sender.plan(
                settings,
                session,
                workspace.tenant_id,
                message_id,
                requested_by=workspace.user_id,
            )
        except sender.CannotSend as exc:
            raise HTTPException(status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        detail = _run_detail(planned.run)
        run_id = str(planned.run.id)
        sandbox = planned.sandbox

    # Queued after the session commits, so the worker cannot race the rows it
    # is about to read.
    from sendox_api.tasks import dispatch_send_run

    dispatch_send_run.delay(str(workspace.tenant_id), run_id)
    return {**detail, "sandbox": sandbox}


@router.post("/runs/{run_id}/pause", summary="Stop dispatching, keep the queue")
async def pause_run(
    run_id: uuid.UUID, workspace: Workspace, settings: SettingsDep
) -> dict[str, Any]:
    return _control(settings, workspace, run_id, "pause")


@router.post("/runs/{run_id}/resume", summary="Carry on where it stopped")
async def resume_run(
    run_id: uuid.UUID, workspace: Workspace, settings: SettingsDep
) -> dict[str, Any]:
    detail = _control(settings, workspace, run_id, "resume")
    from sendox_api.tasks import dispatch_send_run

    dispatch_send_run.delay(str(workspace.tenant_id), str(run_id))
    return detail


@router.post("/runs/{run_id}/stop", summary="Emergency stop: cancel what is left")
async def stop_run(
    run_id: uuid.UUID, payload: StopIn, workspace: Workspace, settings: SettingsDep
) -> dict[str, Any]:
    return _control(settings, workspace, run_id, "stop", reason=payload.reason)


def _control(
    settings: SettingsDep, workspace: Workspace, run_id: uuid.UUID, action: str, reason: str = ""
) -> dict[str, Any]:
    """Pause, resume and stop differ by one call and share everything else.

    Editors may pause and stop. Only an admin may start one, but anybody
    trusted to write the email is trusted to halt it — making people find an
    admin before they can stop a send that is going wrong is how a send that
    is going wrong finishes.
    """
    _require_editor(workspace, f"{action}ing a send")
    with tenant_session(settings, workspace.tenant_id, workspace.user_id) as session:
        run = session.get(SendRun, run_id)
        if run is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="no such run")
        try:
            if action == "pause":
                sender.pause(session, run)
            elif action == "resume":
                sender.resume(session, run)
            else:
                sender.stop(session, run, reason=reason)
        except sender.CannotSend as exc:
            raise HTTPException(status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        return _run_detail(run)
