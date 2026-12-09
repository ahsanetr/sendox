"""The send pipeline: who gets it, how fast, and what to do when it breaks.

This is the module that makes something irreversible happen. Everything
before it produces drafts a person can delete; past here, mail is in
somebody's inbox. The design follows from that.

**Five guards, all before the first email.** An approved message (M12), a
verified sending domain (FE-1), a render to send (M11), an audience inside
the cap, and enough quota left today. They are checked once, at planning
time, and the run refuses to start rather than failing a third of the way
through — a half-sent campaign is the worst outcome available, because the
merchant cannot tell who got it and cannot safely re-send.

**The audience is written out before anything dispatches.** Every recipient
becomes a `queued` row in one transaction. The total is then a fact, a dead
worker leaves visibly unfinished rows rather than anonymous silence, and
`(run_id, email)` being unique makes a double-send a database error at the
moment it is attempted.

**Suppression is not failure.** An address the sandbox will not accept, or
one that bounced before, is marked `suppressed` and the run carries on. A
pipeline that treats "we correctly declined to email this person" as an
error produces runs that look broken while behaving perfectly.

**Pause is checked per message, not per batch.** A merchant who hits stop
during a three-thousand-recipient send expects it to stop now, not at the
end of the current batch of fifty. The check is one indexed read against a
row already in the session.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

import structlog
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from sendox_api.clients import ses
from sendox_api.config import Settings
from sendox_api.models import (
    ConsentState,
    Contact,
    EmailRender,
    Message,
    MessageStatus,
    RunStatus,
    Send,
    SendingDomain,
    SendRun,
    SendStatus,
    Tenant,
    TrackedLink,
)
from sendox_api.services import (
    designer,
    image_hosting,
    rate_limit,
    sending_domains,
    tracking,
)

log = structlog.get_logger(__name__)

# How many rows one Celery task walks. Small enough that a worker dying loses
# little, large enough that the queue is not the bottleneck at one message a
# second.
BATCH_SIZE = 50

# A transient SES failure is retried this many times before the row is failed.
MAX_ATTEMPTS = 3

# Leave headroom under the daily quota. A run that consumes the last of it
# blocks the transactional mail — password resets, verification — that shares
# the account, and those failing is worse than a campaign going out late.
QUOTA_HEADROOM = 0.9


class CannotSend(RuntimeError):
    """A guard refused. The message says which one, in the merchant's terms."""


@dataclass(frozen=True, slots=True)
class Plan:
    """What a run would do, before it does any of it."""

    run: SendRun
    recipients: int
    suppressed: int
    sandbox: bool


# ------------------------------------------------------------------- guards


def _not_a_sandbox(session: Session, tenant_id: uuid.UUID) -> None:
    """Refuse to send from a workspace built out of someone's public pages.

    A sandbox workspace exists to watch the agents work on a real brand's
    voice and catalogue. That brand was never asked, has agreed to nothing,
    and its customers are not ours to write to. The guard is here rather than
    in the router because this is the single place every dispatch passes
    through: a new caller that forgets the check still cannot send.

    It is the first guard, before the message and the domain are even loaded,
    so the refusal says the true reason rather than complaining about an
    unverified domain that is beside the point.
    """
    tenant = session.get(Tenant, tenant_id)
    if tenant is not None and tenant.sandbox:
        raise CannotSend(
            "this is a sandbox workspace, built from public pages to test the "
            "agents. It cannot send email, and the brand it was built from "
            "never agreed to be emailed."
        )


def _approved_message(session: Session, message_id: uuid.UUID) -> Message:
    message = session.get(Message, message_id)
    if message is None:
        raise CannotSend("that message does not exist")
    if message.status is not MessageStatus.APPROVED:
        raise CannotSend(
            f"this message is {message.status.value}, not approved. "
            "Run the checks and approve it before sending."
        )
    return message


def _verified_domain(session: Session) -> SendingDomain:
    domain = sending_domains.verified_for(session)
    if domain is None:
        raise CannotSend(
            "no verified sending domain. Add one under Sending and finish the DNS records "
            "before sending anything."
        )
    return domain


def _latest_render(session: Session, message_id: uuid.UUID) -> EmailRender:
    render = designer.latest(session, message_id)
    if render is None:
        raise CannotSend("this message has not been built into an email yet")
    if not render.html.strip() or not render.text.strip():
        raise CannotSend("the stored render is missing its HTML or text part")
    return render


def audience(session: Session) -> list[Contact]:
    """Everyone this workspace may email.

    Consent is the filter, and it is applied here rather than left to the
    caller. A send path that accepts an arbitrary list of addresses is a send
    path that will eventually be handed one that did not opt in — and the
    only defence that survives a new caller is the one inside the funnel.
    """
    return list(
        session.scalars(
            select(Contact)
            .where(Contact.email_consent == ConsentState.SUBSCRIBED)
            .order_by(Contact.created_at)
        )
    )


def _sendable(settings: Settings, emails: list[str]) -> tuple[set[str], str]:
    """Split the audience by what SES will currently accept.

    In the sandbox SES only delivers to verified identities, and it rejects
    everything else one message at a time. Asking once, up front, turns a run
    that fails 199 times into a run that sends to the people it can and says
    plainly why it skipped the rest.
    """
    try:
        quota = ses.quota(settings)
    except (ses.SesUnavailable, ses.SesRejected, ses.SesNotConfigured):
        return set(emails), ""
    if not quota.sandbox:
        return set(emails), ""

    try:
        client = ses.client(settings)
        verified = {
            str(entry["IdentityName"]).lower()
            for entry in client.list_email_identities().get("EmailIdentities", [])
            if entry.get("SendingEnabled")
        }
    except Exception as exc:  # noqa: BLE001 - fall back to letting SES decide
        log.warning("sender.identity_list_failed", error=str(exc))
        return set(emails), ""

    allowed = {
        email
        for email in emails
        if email.lower() in verified or email.split("@")[-1].lower() in verified
    }
    note = (
        "This account is still in the SES sandbox, so only verified addresses can be "
        "reached. Request production access to send to your real list."
    )
    return allowed, note if len(allowed) < len(emails) else ""


# -------------------------------------------------------------------- plan


def plan(
    settings: Settings,
    session: Session,
    tenant_id: uuid.UUID,
    message_id: uuid.UUID,
    *,
    recipients: list[Contact] | None = None,
    requested_by: uuid.UUID | None = None,
) -> Plan:
    """Check every guard, write the run and its rows. Sends nothing.

    Separate from dispatch so that the answer to "what would this do" is
    available without doing it, and so the API can reject a bad run
    synchronously instead of in a worker nobody is watching.
    """
    _not_a_sandbox(session, tenant_id)
    message = _approved_message(session, message_id)
    domain = _verified_domain(session)
    render = _latest_render(session, message_id)

    contacts = recipients if recipients is not None else audience(session)
    if not contacts:
        raise CannotSend("nobody to send to: no contact has consented to email")
    if len(contacts) > settings.max_recipients_per_run:
        raise CannotSend(
            f"{len(contacts)} recipients is over the {settings.max_recipients_per_run} "
            "cap for a single run"
        )

    quota = _quota_or_none(settings)
    if quota is not None:
        if not quota.sending_enabled:
            raise CannotSend("Amazon has disabled sending on this account")
        affordable = int(quota.remaining_today * QUOTA_HEADROOM)
        if len(contacts) > affordable:
            raise CannotSend(
                f"{len(contacts)} recipients, but only {affordable} sends are left in "
                f"today's quota of {int(quota.max_per_day)}"
            )

    emails = [c.email for c in contacts if c.email]
    allowed, note = _sendable(settings, emails)

    # Every guard has passed, so this email is about to be somebody's inbox.
    # From here it carries our copy of each picture rather than the address
    # of the merchant's: see `image_hosting`.
    try:
        image_hosting.host(settings, tenant_id, render)
    except image_hosting.CannotHost as exc:
        raise CannotSend(str(exc)) from exc

    run = SendRun(
        tenant_id=tenant_id,
        message_id=message.id,
        render_id=render.id,
        sending_domain_id=domain.id,
        sender=domain.sender,
        subject=_subject_of(message),
        status=RunStatus.QUEUED,
        total=len(emails),
        stop_reason="",
        requested_by=requested_by,
    )
    session.add(run)
    session.flush()

    # The link set belongs to the render, and this is the moment the render
    # stops being a draft. Written before any Send row so that a worker which
    # picks up the first batch immediately already has positions to rewrite
    # against (M17).
    if tracking.enabled(settings):
        tracking.ensure_links(session, render)

    suppressed = 0
    for contact in contacts:
        if not contact.email:
            continue
        permitted = contact.email in allowed
        suppressed += 0 if permitted else 1
        session.add(
            Send(
                tenant_id=tenant_id,
                run_id=run.id,
                contact_id=contact.id,
                email=contact.email,
                status=SendStatus.QUEUED if permitted else SendStatus.SUPPRESSED,
                error=None if permitted else note or "not reachable from this account",
            )
        )
    run.suppressed_count = suppressed
    session.flush()

    log.info(
        "sender.planned",
        tenant=str(tenant_id),
        run=str(run.id),
        total=run.total,
        suppressed=suppressed,
    )
    return Plan(
        run=run,
        recipients=len(emails) - suppressed,
        suppressed=suppressed,
        sandbox=bool(quota and quota.sandbox),
    )


def _quota_or_none(settings: Settings) -> ses.Quota | None:
    try:
        return ses.quota(settings)
    except (ses.SesUnavailable, ses.SesRejected, ses.SesNotConfigured) as exc:
        log.warning("sender.quota_unavailable", error=str(exc))
        return None


def _subject_of(message: Message) -> str:
    return message.subject_variants[0] if message.subject_variants else "(no subject)"


# ---------------------------------------------------------------- dispatch


def pending_ids(session: Session, run_id: uuid.UUID, limit: int = BATCH_SIZE) -> list[uuid.UUID]:
    return list(
        session.scalars(
            select(Send.id)
            .where(Send.run_id == run_id, Send.status == SendStatus.QUEUED)
            .order_by(Send.created_at)
            .limit(limit)
        )
    )


def deliver_one(
    settings: Settings,
    session: Session,
    run: SendRun,
    send: Send,
    render: EmailRender,
    redis_client: object,
    links: list[TrackedLink] | None = None,
) -> bool:
    """Send one email. Returns whether the row reached a terminal state.

    A `False` means the row is still queued and should be tried again — the
    only cause is a transient SES failure with attempts left. Everything else,
    success or permanent rejection, is terminal.
    """
    send.attempts += 1
    html = _tracked_html(settings, send, render, links)

    try:
        message_id = ses.send(
            settings,
            sender=run.sender,
            to=send.email,
            subject=run.subject,
            html=html,
            text=render.text,
        )
    except ses.SesRejected as exc:
        # SES will say the same thing next time. Suppressed addresses are
        # recorded as suppressed rather than failed: declining to email
        # somebody who bounced is the system working.
        terminal_status = (
            SendStatus.SUPPRESSED
            if exc.code in ("AccountSuspendedException", "MessageRejected")
            and "suppress" in str(exc).lower()
            else SendStatus.FAILED
        )
        send.status = terminal_status
        send.error = str(exc)[:2000]
        if terminal_status is SendStatus.SUPPRESSED:
            run.suppressed_count += 1
        else:
            run.failed_count += 1
        return True
    except (ses.SesUnavailable, ses.SesNotConfigured) as exc:
        send.error = str(exc)[:2000]
        if send.attempts >= MAX_ATTEMPTS:
            send.status = SendStatus.FAILED
            run.failed_count += 1
            return True
        return False

    send.status = SendStatus.SENT
    send.ses_message_id = message_id
    send.sent_at = datetime.now(UTC)
    send.error = None
    run.sent_count += 1
    return True


def _tracked_html(
    settings: Settings,
    send: Send,
    render: EmailRender,
    links: list[TrackedLink] | None,
) -> str:
    """This recipient's copy of the HTML: their links, their open pixel.

    Per recipient, because a token that did not identify the subscriber would
    make every figure in M17 an account-level total — but from a link set the
    caller loaded once for the whole batch, so this costs a string pass rather
    than a query per email.

    Failure is not allowed to stop the send. A campaign that goes out
    unmeasured has a reporting gap; a campaign that does not go out has a
    problem. The plain-text part is deliberately left alone — see the note in
    `services.tracking`.
    """
    if not tracking.enabled(settings) or not links:
        return render.html
    try:
        token = tracking.sign(settings, send.tenant_id, send.id)
        return tracking.personalise(settings, render.html, token=token, links=links)
    except Exception as exc:  # noqa: BLE001 - measurement is not worth a send
        log.warning("sender.tracking_skipped", send=str(send.id), error=str(exc))
        return render.html


def wait_for_token(settings: Settings, redis_client: object, tenant_id: uuid.UUID) -> None:
    """Block until the account's rate limit allows one more message.

    Blocking inside the worker rather than re-queueing with a countdown: at
    one message a second the wait is under a second, and a Celery round trip
    per message would cost more than the wait it avoids. For a much higher
    rate this becomes the wrong trade and the countdown is the right one.
    """
    quota = _quota_or_none(settings)
    rate = quota.max_per_second if quota and quota.max_per_second > 0 else 1.0
    key = rate_limit.bucket_key(str(tenant_id))
    for _ in range(100):
        decision = rate_limit.acquire(redis_client, key, rate=rate, burst=max(1, int(rate)))
        if decision.allowed:
            return
        time.sleep(min(decision.wait_seconds, 2.0))
    log.warning("sender.rate_limit_stuck", tenant=str(tenant_id))


def finish_if_done(session: Session, run: SendRun) -> None:
    remaining = session.scalar(
        select(func.count())
        .select_from(Send)
        .where(Send.run_id == run.id, Send.status == SendStatus.QUEUED)
    )
    if remaining:
        return
    if run.status in (RunStatus.PAUSED, RunStatus.STOPPED):
        return
    run.status = RunStatus.SENT if run.sent_count else RunStatus.FAILED
    run.finished_at = datetime.now(UTC)
    log.info(
        "sender.finished",
        run=str(run.id),
        sent=run.sent_count,
        failed=run.failed_count,
        suppressed=run.suppressed_count,
    )


# ----------------------------------------------------------- human controls


def pause(session: Session, run: SendRun, *, reason: str = "") -> SendRun:
    """Stop dispatching and keep the queue. Resumable."""
    if not run.is_running:
        raise CannotSend(f"this run is {run.status.value} and cannot be paused")
    run.status = RunStatus.PAUSED
    run.stop_reason = reason
    session.flush()
    log.info("sender.paused", run=str(run.id))
    return run


def resume(session: Session, run: SendRun) -> SendRun:
    if run.status is not RunStatus.PAUSED:
        raise CannotSend(f"this run is {run.status.value}, not paused")
    run.status = RunStatus.QUEUED
    run.stop_reason = ""
    session.flush()
    log.info("sender.resumed", run=str(run.id))
    return run


def stop(session: Session, run: SendRun, *, reason: str = "") -> SendRun:
    """Emergency stop: cancel everything still queued. Not resumable.

    The queued rows are cancelled rather than left queued, because a run that
    says `stopped` while holding rows a worker would still pick up is a run
    that keeps sending after somebody pressed stop.
    """
    if run.status in (RunStatus.SENT, RunStatus.STOPPED):
        raise CannotSend(f"this run is already {run.status.value}")
    cancelled = 0
    for send in session.scalars(
        select(Send).where(Send.run_id == run.id, Send.status == SendStatus.QUEUED)
    ):
        send.status = SendStatus.CANCELLED
        cancelled += 1
    run.status = RunStatus.STOPPED
    run.stop_reason = reason or "stopped by hand"
    run.finished_at = datetime.now(UTC)
    session.flush()
    log.info("sender.stopped", run=str(run.id), cancelled=cancelled)
    return run


def latest_run(session: Session, message_id: uuid.UUID) -> SendRun | None:
    return session.scalars(
        select(SendRun)
        .where(SendRun.message_id == message_id)
        .order_by(SendRun.created_at.desc())
        .limit(1)
    ).first()
