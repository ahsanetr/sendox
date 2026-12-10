"""Generated messages, the prompts behind them, and their renders (M8, M10, M11).

Three kinds of endpoint, and the second is the point of the first. `/messages`
serves the drafts a merchant reads; `/messages/{id}/prompt` serves the exact
text the model was given to write one. FR23.20 asks for the log; this makes it
reachable from the thing it explains, which is the only way anybody looks at a
log.

`/messages/{id}/render` is the third: the Design Agent turning a draft into
email. It is a POST because it is not idempotent — every call stores a new
numbered render — and the GET beside it serves the latest one, which is what a
page load wants. `/validation`, `/approve` and `/reject` follow the same shape,
and they are the only route by which a message leaves `draft`.

Generation is synchronous here and queued in the worker (`sendox.write_message`)
when the caller asks for it. Both paths exist on purpose: a merchant pressing
"write it" wants to watch it happen, and the model takes ten to thirty seconds,
which is inside what a request can hold. The queued path is what FR23.21 needs
— when the model is unavailable the work waits rather than failing.
"""

import uuid
from typing import Any

import httpx
import structlog
from fastapi import APIRouter, HTTPException, Response, status
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from sendox_api.clients import claude
from sendox_api.clients.mjml import MjmlRenderError
from sendox_api.config import Settings
from sendox_api.db import tenant_session
from sendox_api.dependencies import SettingsDep, Workspace
from sendox_api.design import review
from sendox_api.models import (
    ConsentState,
    Contact,
    EmailRender,
    MemberRole,
    Message,
    MessageChannel,
    PromptLog,
    SendRun,
    Validation,
)
from sendox_api.services import (
    brand_profile,
    copywriter,
    designer,
    email_layouts,
    generation,
    jobs,
    offer,
    personalisation,
    prompts,
    tracking,
    validation,
)
from sendox_api.services.copywriter import Brief
from sendox_api.services.errors import InsufficientRole
from sendox_api.services.prompt_assembly import ContextTooLarge

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/workspaces/{workspace_id}/messages", tags=["messages"])


class WriteIn(BaseModel):
    goal: str = Field(min_length=3, max_length=2000)
    product_titles: list[str] = Field(default_factory=list, max_length=10)
    # When true the work is queued and the caller polls. The default is to wait,
    # because a merchant who pressed a button wants to see the result.
    queue: bool = False

    # The answer to the one question the offer check asks. A brief that
    # promises a sale and names no figure, against a catalogue with nothing
    # marked down, leaves the copywriter to invent a number — which is what
    # blocked nine of eleven emails in the December evaluation.
    #
    # `discount` is the merchant stating their own offer, folded into the
    # brief so the claim checker can cite it. `without_figures` is the other
    # honest answer: write the sale email, name no number.
    discount: str | None = Field(default=None, max_length=120)
    without_figures: bool = False


def _require_editor(workspace: Workspace, action: str) -> None:
    try:
        workspace.require(MemberRole.EDITOR)
    except InsufficientRole as exc:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            detail=f"{action} requires the {exc.required} role; you are {exc.actual}",
        ) from exc


def _summary(message: Message) -> dict[str, Any]:
    """A draft as the list shows it: enough to choose one, not the whole email."""
    return {
        "id": str(message.id),
        "status": message.status.value,
        "channel": message.channel.value,
        "goal": message.goal,
        "subject": message.subject_variants[0] if message.subject_variants else None,
        "subject_count": len(message.subject_variants),
        "warnings": message.warnings,
        "model": message.model,
        "generated_at": message.generated_at.isoformat() if message.generated_at else None,
    }


def _overview(session: Session, rows: list[Message]) -> dict[uuid.UUID, dict[str, Any]]:
    """What the list shows beside each message: how it checked out and how it did.

    The newest validation and the newest send of each, read in two queries
    rather than two per row. Engagement is counted only for a run that has
    left, since nothing can have been opened before then.

    Nothing here is estimated. A message that was never checked has no
    `checks`, and one that was never sent has no `send` — the list shows a
    dash for those, which is the truth, where a made-up figure would not be.
    """
    out: dict[uuid.UUID, dict[str, Any]] = {
        row.id: {
            "created_at": row.created_at.isoformat() if row.created_at else None,
            "checks": None,
            "send": None,
        }
        for row in rows
    }
    if not rows:
        return out

    for check in session.scalars(select(Validation).order_by(Validation.created_at)):
        if check.message_id not in out:
            continue
        findings = check.findings or []
        # Later rows overwrite earlier ones, which leaves the newest.
        out[check.message_id]["checks"] = {
            "verdict": check.verdict.value,
            "confidence": round(check.confidence, 4),
            "blockers": sum(1 for f in findings if f.get("severity") == "blocker"),
            "warnings": sum(1 for f in findings if f.get("severity") == "warning"),
        }

    for run in session.scalars(select(SendRun).order_by(SendRun.created_at)):
        if run.message_id not in out:
            continue
        sent: dict[str, Any] = {
            "status": run.status.value,
            "total": run.total,
            "sent": run.sent_count,
            "at": (run.finished_at or run.started_at or run.created_at).isoformat(),
            "open_rate": None,
            "click_rate": None,
        }
        if run.sent_count:
            report = tracking.engagement(session, run.id)
            if report.delivered:
                sent["open_rate"] = round(report.open_rate, 4)
                sent["click_rate"] = round(report.click_rate, 4)
        out[run.message_id]["send"] = sent

    return out


def _detail(message: Message) -> dict[str, Any]:
    """The whole draft, with the copy shown as a reader would see it.

    `preview` is the version with every token resolved to its fallback — the
    one worth reviewing, because it is what the part of the list we know least
    about receives.
    """
    rendered = {part: personalisation.preview(text) for part, text in (message.body or {}).items()}
    return {
        **_summary(message),
        "subject_variants": message.subject_variants,
        "subject_previews": [personalisation.preview(s) for s in message.subject_variants],
        "preheader": message.preheader,
        "preheader_preview": personalisation.preview(message.preheader),
        "body": message.body,
        "body_preview": rendered,
        "cta": message.cta,
        "tokens_used": message.tokens_used,
        "sources": message.sources,
        "notes": message.notes,
        "prompt_log_id": str(message.prompt_log_id) if message.prompt_log_id else None,
    }


@router.get("", summary="Drafts the Copywriting Agent has written")
async def list_messages(workspace: Workspace, settings: SettingsDep) -> dict[str, Any]:
    with tenant_session(settings, workspace.tenant_id, workspace.user_id) as session:
        rows = list(session.scalars(select(Message).order_by(Message.created_at.desc())))
        overview = _overview(session, rows)
        return {
            "ready": claude.is_configured(settings),
            "tokens": personalisation.catalogue(),
            "templates": prompts.catalogue(),
            "layouts": email_layouts.catalogue(),
            # Everybody who has agreed to email: who a send would reach today.
            "audience": session.scalar(
                select(func.count())
                .select_from(Contact)
                .where(Contact.email_consent == ConsentState.SUBSCRIBED)
            )
            or 0,
            "messages": [{**_summary(row), **overview.get(row.id, {})} for row in rows],
        }


def _settle_offer(
    session: Session, tenant_id: uuid.UUID, payload: WriteIn
) -> tuple[str, offer.Question | None]:
    """The brief to write from, and the question standing in the way of it.

    Three ways through. An answer becomes part of the brief, which is what
    makes it quotable — the claim checker treats the merchant's own words as
    a source. `without_figures` is the merchant declining to name one, and
    the copywriter is held to that by the checker rather than by hope.
    """
    if payload.discount:
        return offer.with_answer(payload.goal, payload.discount), None
    if payload.without_figures:
        return offer.without_figures(payload.goal), None

    found = brand_profile.resolve_locale(session, tenant_id)
    return payload.goal, offer.question_for(session, payload.goal, found)


@router.post("", status_code=status.HTTP_201_CREATED, summary="Write a new draft")
async def write_message(
    payload: WriteIn, workspace: Workspace, settings: SettingsDep, response: Response
) -> dict[str, Any]:
    _require_editor(workspace, "writing a message")

    if not claude.is_configured(settings):
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="ANTHROPIC_API_KEY is not set, so nothing can be written yet.",
        )

    # Asked before the work is queued as well as before it is done: a
    # question that only guards the synchronous path is a question the
    # queue walks around.
    with tenant_session(settings, workspace.tenant_id, workspace.user_id) as session:
        brief_text, pending = _settle_offer(session, workspace.tenant_id, payload)
    if pending is not None:
        # Not an error: the brief is fine and one thing is missing from it.
        # 201 means a draft exists, so this answers 200 with the question.
        response.status_code = status.HTTP_200_OK
        return {"status": "question", "question": pending.as_dict()}

    if payload.queue:
        from sendox_api.tasks import write_message as task

        task.delay(
            str(workspace.tenant_id),
            brief_text,
            payload.product_titles,
            str(workspace.user_id),
        )
        return {"status": "queued"}

    with tenant_session(settings, workspace.tenant_id, workspace.user_id) as session:
        try:
            message = await copywriter.open_draft(
                settings,
                session,
                workspace.tenant_id,
                Brief(
                    goal=brief_text,
                    channel=MessageChannel.EMAIL,
                    product_titles=payload.product_titles,
                ),
                requested_by=workspace.user_id,
            )
        except generation.GenerationUnavailable as exc:
            # The attempt is already logged; tell the caller to use the queue
            # rather than pretending the failure was theirs.
            raise HTTPException(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=f"the model is unavailable: {exc}. Try again, or queue it.",
            ) from exc
        except ContextTooLarge as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(
                status.HTTP_502_BAD_GATEWAY,
                detail=f"the model did not return a usable message: {exc}",
            ) from exc
        return _detail(message)


@router.get("/{message_id}", summary="One draft, in full")
async def read_message(
    message_id: uuid.UUID, workspace: Workspace, settings: SettingsDep
) -> dict[str, Any]:
    with tenant_session(settings, workspace.tenant_id, workspace.user_id) as session:
        message = session.get(Message, message_id)
        if message is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="no such message")
        return _detail(message)


@router.get("/{message_id}/prompt", summary="Exactly what the model was given")
async def read_prompt(
    message_id: uuid.UUID, workspace: Workspace, settings: SettingsDep
) -> dict[str, Any]:
    """The M8 exit criterion: every generation has a stored, inspectable prompt."""
    with tenant_session(settings, workspace.tenant_id, workspace.user_id) as session:
        message = session.get(Message, message_id)
        if message is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="no such message")
        if message.prompt_log_id is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="this message has no prompt log")
        row = session.get(PromptLog, message.prompt_log_id)
        if row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="the prompt log was removed")
        return _prompt_detail(row)


def _prompt_detail(row: PromptLog) -> dict[str, Any]:
    assembly = row.assembly or {}
    retrieval_log = assembly.get("retrieval", {})
    return {
        "id": str(row.id),
        "agent": row.agent,
        "template": assembly.get("template")
        or {"id": row.template_id, "version": row.template_version},
        "status": row.status.value,
        "error": row.error,
        "attempts": row.attempts,
        "system": row.system,
        "prompt": row.prompt,
        "response": row.response,
        "model": row.model,
        "tokens": {
            "estimated": row.estimated_tokens,
            "budget": assembly.get("budget"),
            "input": row.input_tokens,
            "output": row.output_tokens,
        },
        "latency_ms": row.latency_ms,
        "retrieval": retrieval_log,
        "trimmed": assembly.get("trimmed", []),
        "started_at": row.started_at.isoformat() if row.started_at else None,
        "finished_at": row.finished_at.isoformat() if row.finished_at else None,
    }


# ---------------------------------------------------------------------- render


class RenderIn(BaseModel):
    """`layout` is the merchant overriding the Design Agent's choice.

    Omitting it is the normal path and means "you decide". Sending one is
    recorded as the merchant's decision rather than the agent's, because a
    layout somebody chose by hand should not show up later as something the AI
    did.
    """

    layout: str | None = Field(default=None, max_length=64)


def _render_detail(row: EmailRender) -> dict[str, Any]:
    return {
        "id": str(row.id),
        # The draft this was built from, so a client can link straight to
        # the page version of it without threading the id through itself.
        "message_id": str(row.message_id),
        "version": row.version,
        "layout": {"id": row.layout_id, "version": row.layout_version},
        "chosen_by": row.chosen_by.value,
        "reason": row.reason,
        "confidence": row.confidence,
        "html": row.html,
        "text": row.text,
        "mjml": row.mjml,
        "html_bytes": row.html_bytes,
        "styling": row.styling,
        "products": row.products,
        "warnings": row.warnings,
        # What the agent designed, and which reference each section came
        # from. Empty for a render that came from the old fixed-layout path,
        # which is how the UI knows whether there is a design to show.
        "design_plan": row.design_plan,
        "inspirations": row.inspirations,
        "prompt_log_id": str(row.prompt_log_id) if row.prompt_log_id else None,
        # The validation of *this* build. A render with none was built before
        # checking became part of building, and the UI says so rather than
        # showing an unchecked email as though it had passed.
        "validation_id": str(row.validation_id) if row.validation_id else None,
        "rendered_at": row.rendered_at.isoformat() if row.rendered_at else None,
    }


@router.get("/{message_id}/render", summary="The latest render of this draft")
async def read_render(
    message_id: uuid.UUID, workspace: Workspace, settings: SettingsDep
) -> dict[str, Any]:
    """`{"render": null}` rather than a 404 when nothing has been rendered yet.

    Not having been rendered is a normal state for a fresh draft, and a client
    that has to treat "no render" as an error ends up logging it as one.
    """
    with tenant_session(settings, workspace.tenant_id, workspace.user_id) as session:
        message = session.get(Message, message_id)
        if message is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="no such message")
        row = designer.latest(session, message_id)
        return {"render": _render_detail(row) if row else None}


@router.get(
    "/{message_id}/render/view",
    summary="The built email as a web page",
    response_class=HTMLResponse,
    include_in_schema=False,
)
async def view_render(
    message_id: uuid.UUID, workspace: Workspace, settings: SettingsDep
) -> HTMLResponse:
    """The email at full size, in its own tab — a merchant's "view in browser".

    The in-app preview puts this HTML in a fully sandboxed iframe, because
    it is assembled from model output and from a merchant's catalogue.
    Serving it as a page on our own origin would hand that content the
    session cookie, so the sandbox is reinstated with a header instead:
    `Content-Security-Policy: sandbox` gives the response an opaque origin
    and, with no `allow-scripts`, no way to run anything. Links still open,
    because popups are allowed out.

    Deliberately the stored HTML, byte for byte. A second rendering path
    that substituted the unsubscribe placeholder would be a second thing to
    keep in step with the first, and the whole point of looking at this is
    to see what was actually built.
    """
    with tenant_session(settings, workspace.tenant_id, workspace.user_id) as session:
        message = session.get(Message, message_id)
        if message is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="no such message")
        row = designer.latest(session, message_id)
        if row is None or not row.html:
            raise HTTPException(
                status.HTTP_404_NOT_FOUND,
                detail="this draft has not been built into an email yet",
            )
        return HTMLResponse(
            row.html,
            headers={
                "Content-Security-Policy": ("sandbox allow-popups allow-popups-to-escape-sandbox"),
                "X-Content-Type-Options": "nosniff",
                # A rendered email names products and prices for one
                # workspace. It is not for a shared cache.
                "Cache-Control": "no-store",
                "Referrer-Policy": "no-referrer",
            },
        )


class BuildIn(BaseModel):
    """Start a build. `layout` set means the merchant overrode the design."""

    layout: str | None = Field(default=None, max_length=64)
    # The caller's idempotency key. A browser that loses its connection and
    # resends, or a double-click, arrives with the same one and gets the
    # same job rather than a second seven-minute model call.
    request_key: str | None = Field(default=None, max_length=80)


@router.post(
    "/{message_id}/build",
    status_code=status.HTTP_202_ACCEPTED,
    summary="Ask the Design Agent to build the email, and return a job",
)
async def build_message(
    message_id: uuid.UUID, payload: BuildIn, workspace: Workspace, settings: SettingsDep
) -> dict[str, Any]:
    """Hand the work to the worker and answer immediately.

    Building takes two to seven minutes — the composer reads a brief, looks
    at six references, writes a plan, fills the copy and renders. A request
    held open for that long is abandoned by the browser, by the proxy and
    by the person, at three different moments and with no way to tell which.

    The synchronous `POST /render` is still there. It is what a script
    wants, and what the fixed-layout path has always used.
    """
    _require_editor(workspace, "building a message")

    with tenant_session(settings, workspace.tenant_id, workspace.user_id) as session:
        message = session.get(Message, message_id)
        if message is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="no such message")

        job, created = jobs.create(
            session,
            workspace.tenant_id,
            kind="render_message",
            request={"message_id": str(message_id), "layout": payload.layout},
            request_key=payload.request_key,
        )
        body = jobs.as_dict(job)

    # Enqueued after the transaction commits, never inside it: a task that
    # starts before the row is visible looks up a job that does not exist.
    if created:
        from sendox_api.tasks import render_message as task

        task.delay(
            str(workspace.tenant_id),
            str(message_id),
            body["id"],
            payload.layout,
            str(workspace.user_id) if workspace.user_id else None,
        )

    return body


@router.post(
    "/{message_id}/render",
    status_code=status.HTTP_201_CREATED,
    summary="Have the Design Agent build the email",
)
async def render_message(
    message_id: uuid.UUID, payload: RenderIn, workspace: Workspace, settings: SettingsDep
) -> dict[str, Any]:
    """Build the email. Works with no API key — the rule chooses the layout.

    Unlike writing, rendering does not require the model: `designer` falls back
    to a deterministic choice, so a merchant with no key configured still gets
    a real email out of a draft. That is why there is no 503 here.
    """
    _require_editor(workspace, "rendering a message")

    with tenant_session(settings, workspace.tenant_id, workspace.user_id) as session:
        message = session.get(Message, message_id)
        if message is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="no such message")
        try:
            row = await designer.render(
                settings,
                session,
                workspace.tenant_id,
                message,
                layout_id=payload.layout,
                requested_by=workspace.user_id,
            )
        except KeyError as exc:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"unknown layout: {exc}",
            ) from exc
        except MjmlRenderError as exc:
            raise HTTPException(
                status.HTTP_502_BAD_GATEWAY,
                detail=f"the MJML renderer rejected the layout: {exc}",
            ) from exc
        except httpx.HTTPError as exc:
            # The sidecar is a separate process and can be down on its own.
            # Saying so beats a 500 that looks like the layout's fault.
            raise HTTPException(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=f"the MJML render service is unreachable: {exc}",
            ) from exc
        return _render_detail(row)


# ------------------------------------------------------------------ validation


class DecisionIn(BaseModel):
    """A person's note on why they approved or rejected.

    Optional on approval and worth asking for on rejection: it is the only
    signal the agents ever get about what a human would not put their name to.
    """

    note: str = Field(default="", max_length=2000)


def _validation_detail(row: Validation, prompt_log: PromptLog | None = None) -> dict[str, Any]:
    return validation.as_detail(row, prompt_log)


@router.get("/{message_id}/review", summary="What the design critic saw, round by round")
async def read_review(
    message_id: uuid.UUID, workspace: Workspace, settings: SettingsDep
) -> dict[str, Any]:
    """Every round of looking at the latest build, oldest first.

    The sequence is the point: what the first attempt scored, what was
    changed, and whether it got better. A single final score cannot show an
    improvement, and an improvement is the claim this step exists to support.

    `{"rounds": []}` rather than a 404 when it has not been looked at —
    looking happens on its own queue a minute or two behind the build, so an
    empty list is the normal state of a fresh render.
    """
    from sendox_api.models import EmailReview

    with tenant_session(settings, workspace.tenant_id, workspace.user_id) as session:
        message = session.get(Message, message_id)
        if message is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="no such message")
        render = designer.latest(session, message_id)
        if render is None:
            return {"rounds": [], "render_id": None}

        rounds = session.scalars(
            select(EmailReview)
            .where(EmailReview.render_id == render.id)
            .order_by(EmailReview.round)
        ).all()
        return {
            "render_id": str(render.id),
            "rounds": [
                {
                    "round": row.round,
                    "total": row.total,
                    "passed": row.passed,
                    "scores": row.scores,
                    "findings": row.findings,
                    "repairs": row.repairs,
                    "note": row.note,
                    "shots": [
                        {
                            "url": shot.get("url") or None,
                            "width": shot.get("width"),
                            "height": shot.get("height"),
                            "overflow": shot.get("overflow"),
                            "gaps": shot.get("gaps"),
                            "stretched": shot.get("stretched"),
                            "wrapped_buttons": shot.get("wrapped_buttons"),
                        }
                        for shot in row.shots or []
                    ],
                    "looked_at": row.created_at.isoformat(),
                }
                for row in rounds
            ],
            "best": max((row.total for row in rounds), default=0),
            "criteria": list(review.RUBRIC),
        }


@router.get("/{message_id}/validation", summary="The latest validation of this draft")
async def read_validation(
    message_id: uuid.UUID, workspace: Workspace, settings: SettingsDep
) -> dict[str, Any]:
    """`{"validation": null}` when it has not been checked. Not a 404.

    A draft that has not been validated is a normal state, and a client forced
    to treat it as an error logs it as one.
    """
    with tenant_session(settings, workspace.tenant_id, workspace.user_id) as session:
        message = session.get(Message, message_id)
        if message is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="no such message")
        row = validation.latest(session, message_id)
        if row is None:
            return {"validation": None}
        prompt_log = session.get(PromptLog, row.prompt_log_id) if row.prompt_log_id else None
        return {"validation": _validation_detail(row, prompt_log)}


@router.post(
    "/{message_id}/validation",
    status_code=status.HTTP_201_CREATED,
    summary="Run every check over this draft",
)
async def validate_message(
    message_id: uuid.UUID, workspace: Workspace, settings: SettingsDep
) -> dict[str, Any]:
    """Runs with or without a model, and says which.

    No 503 when the key is missing: the shape-based claim checks, the spam
    lexicon and the compliance filter all still run, and the result is an
    honest `incomplete` rather than a refusal. Refusing would leave the
    merchant with no information at all, which is worse than partial
    information clearly labelled as partial.
    """
    _require_editor(workspace, "validating a message")

    with tenant_session(settings, workspace.tenant_id, workspace.user_id) as session:
        message = session.get(Message, message_id)
        if message is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="no such message")
        row = await validation.validate(
            settings, session, workspace.tenant_id, message, requested_by=workspace.user_id
        )
        prompt_log = session.get(PromptLog, row.prompt_log_id) if row.prompt_log_id else None
        return _validation_detail(row, prompt_log)


class ClaimAnswer(BaseModel):
    """The merchant's answer to one "please confirm"."""

    quote: str = Field(min_length=1, max_length=600, description="The claim, as it was quoted")


async def _answer_claim(
    message_id: uuid.UUID,
    payload: ClaimAnswer,
    workspace: Workspace,
    settings: Settings,
    *,
    remove: bool,
) -> dict[str, Any]:
    with tenant_session(settings, workspace.tenant_id, workspace.user_id) as session:
        message = session.get(Message, message_id)
        if message is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="no such message")
        if remove:
            edited = validation.remove_claim(session, message, payload.quote)
            if edited is not None and not await designer.rebuild(
                settings, session, workspace.tenant_id, edited
            ):
                raise HTTPException(
                    status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="the email did not build without that sentence — edit it by hand",
                )
        else:
            validation.confirm_claim(message, payload.quote)
        session.flush()
        # Checked again at once: the answer is only worth anything if the
        # next thing the merchant sees is what it did to the verdict.
        row = await validation.validate(
            settings, session, workspace.tenant_id, message, requested_by=workspace.user_id
        )
        # The built email is what this checked, so it carries the result.
        built = designer.latest(session, message.id)
        if built is not None:
            built.validation_id = row.id
        prompt_log = session.get(PromptLog, row.prompt_log_id) if row.prompt_log_id else None
        return _validation_detail(row, prompt_log)


@router.post(
    "/{message_id}/claims/confirm",
    summary="Say a flagged claim is true: it becomes the merchant's own statement",
)
async def confirm_claim(
    message_id: uuid.UUID, payload: ClaimAnswer, workspace: Workspace, settings: SettingsDep
) -> dict[str, Any]:
    """An editor may confirm. It is a statement about the shop's own offer."""
    _require_editor(workspace, "confirming a claim")
    return await _answer_claim(message_id, payload, workspace, settings, remove=False)


@router.post(
    "/{message_id}/claims/remove",
    summary="Take a flagged claim out of the draft and the built email",
)
async def remove_claim(
    message_id: uuid.UUID, payload: ClaimAnswer, workspace: Workspace, settings: SettingsDep
) -> dict[str, Any]:
    _require_editor(workspace, "removing a claim")
    return await _answer_claim(message_id, payload, workspace, settings, remove=True)


@router.post("/{message_id}/approve", summary="Record that a person will send this")
async def approve_message(
    message_id: uuid.UUID, payload: DecisionIn, workspace: Workspace, settings: SettingsDep
) -> dict[str, Any]:
    """Approval needs the ADMIN role, not EDITOR.

    Writing a draft and clearing it to be sent are different acts. An editor
    may produce anything they like; saying it may go to the brand's list is
    the decision somebody is accountable for, and FR23.21 hangs on it being a
    deliberate human one.
    """
    try:
        workspace.require(MemberRole.ADMIN)
    except InsufficientRole as exc:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            detail=f"approving requires the {exc.required} role; you are {exc.actual}",
        ) from exc

    with tenant_session(settings, workspace.tenant_id, workspace.user_id) as session:
        message = session.get(Message, message_id)
        if message is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="no such message")
        try:
            row = validation.approve(session, message, by=workspace.user_id, note=payload.note)
        except validation.NotApprovable as exc:
            # 409 rather than 403: the caller has the right to approve, the
            # email is in the wrong state. Those need different fixes and a
            # 403 would send somebody to look at their permissions.
            raise HTTPException(status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        return _validation_detail(row)


@router.post("/{message_id}/reject", summary="Record that a person will not send this")
async def reject_message(
    message_id: uuid.UUID, payload: DecisionIn, workspace: Workspace, settings: SettingsDep
) -> dict[str, Any]:
    """Editors may reject. Declining to send has no blast radius, and making
    people wait for an admin to say no is how bad drafts get approved."""
    _require_editor(workspace, "rejecting a message")

    with tenant_session(settings, workspace.tenant_id, workspace.user_id) as session:
        message = session.get(Message, message_id)
        if message is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="no such message")
        try:
            row = validation.reject(session, message, by=workspace.user_id, note=payload.note)
        except validation.NotApprovable as exc:
            raise HTTPException(status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        return _validation_detail(row)
