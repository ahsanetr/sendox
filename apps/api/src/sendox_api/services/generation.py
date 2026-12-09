"""Run one assembled prompt against the model, and log it either way (M8 FE-6/7).

Every agent in this product calls `run()` rather than `claude.complete()`
directly. That is the whole point of the module: it is the single place where a
generation becomes a durable record, so no agent can be written that forgets to
log one.

The ordering matters and is easy to get backwards. The log row is written and
**committed before the model is called**, so a crash, a timeout or an outage
leaves behind a row saying what was attempted. Logging on success instead would
record everything except the failures, which are the ones anybody needs to look
at. The commit is explicit because `tenant_session` rolls back on exception —
without it the failure record would be rolled back along with the failure.

FR23.21 says an unavailable model means the request is queued and retried, and
that unvalidated content is never sent. Both are honoured outside this module
and this module makes them possible: it raises on failure rather than returning
a half-answer, so the Celery task can retry a row that is already marked
`retrying`, and it returns parsed text to a caller that is responsible for
storing it as a draft.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Any

import structlog
from sqlalchemy.orm import Session

from sendox_api.clients import claude
from sendox_api.config import Settings
from sendox_api.db import checkpoint
from sendox_api.models import PromptLog, PromptStatus
from sendox_api.services.prompt_assembly import AssembledPrompt

log = structlog.get_logger(__name__)


class GenerationUnavailable(RuntimeError):
    """The model could not be reached or is not configured.

    Separate from a bad response on purpose: this one is worth retrying, and
    the caller needs to tell the two apart to decide that.
    """


def open_log(
    settings: Settings,
    session: Session,
    tenant_id: uuid.UUID,
    *,
    agent: str,
    assembled: AssembledPrompt,
    requested_by: uuid.UUID | None = None,
) -> PromptLog:
    """Record the attempt before it is made, and commit so it survives a crash.

    `checkpoint` rather than `session.commit()`: committing inside a
    `tenant_session` drops the transaction-local tenant context, and every
    subsequent write in this session would then be invisible to its own RLS
    policy. See `db.checkpoint`.
    """
    row = PromptLog(
        tenant_id=tenant_id,
        agent=agent,
        template_id=assembled.template_id,
        template_version=assembled.template_version,
        system=assembled.system,
        # Without the cache marks: they are instructions to the transport,
        # and the log is read by people.
        prompt=assembled.body.replace(claude.CACHE_MARK, "\n"),
        assembly=assembled.as_log(),
        estimated_tokens=assembled.estimated_tokens,
        status=PromptStatus.RUNNING,
        attempts=0,
        requested_by=requested_by,
        started_at=datetime.now(UTC),
    )
    session.add(row)
    checkpoint(session, settings)
    return row


# Who gets the best model configured (`anthropic_model`), and who gets the
# cheaper one (`anthropic_check_model`).
#
# `design`, `copywriter` and `designer` are here because their output *is* the
# product — the design and the words are the thing being sold.
#
# `design-critic` is here for a measured reason, not a sentimental one. The
# calibration was run on both: on the expensive model it separates emails
# these brands sent from an early broken render of our own by 6/6 against
# 4-5/6 on the measured criteria, reproducibly. On Sonnet the same five
# emails came back 5-6/6 and 13-14/14 across the board - the broken render
# scored 13/14 and a full 8/8 on taste, identically to a sent email. A critic
# that cannot tell those apart is not a cheaper critic, it is a rubber stamp,
# and its scores are the evidence for every claim the pipeline makes.
#
# A tuple in the code rather than a setting, because which agent needs which
# model is a product decision backed by a measurement, and an environment
# file is the wrong place to overturn it by accident.
BEST_MODEL_AGENTS = ("design", "copywriter", "designer", "design-critic")


def model_for(settings: Settings, agent: str) -> str:
    """Which model this agent's work needs."""
    if agent in BEST_MODEL_AGENTS:
        return settings.anthropic_model
    return settings.anthropic_check_model


async def run(
    settings: Settings,
    session: Session,
    tenant_id: uuid.UUID,
    *,
    agent: str,
    assembled: AssembledPrompt,
    requested_by: uuid.UUID | None = None,
    existing_log: PromptLog | None = None,
    images: Sequence[claude.Image] | None = None,
    readable: Callable[[str], Any] | None = None,
) -> tuple[PromptLog, str]:
    """Send the assembled prompt; return its log row and the raw reply text.

    `existing_log` lets a retry reuse the row from the first attempt rather than
    writing a second one, so the log shows one generation that took three goes
    instead of three generations that each failed once.

    `images` are reference designs for the composer to look at. They are not
    written to the log: the log is read by people, a row holding six base64
    screenshots is unreadable, and the prompt already names which references
    were shown.

    `readable` is the caller's own parser. A reply it raises `ValueError` on
    is asked for once more — the same question, a fresh answer — because a
    reply with a stray line after its JSON is a bad roll, not a bad prompt,
    and failing a whole email on it costs everything spent getting that far.
    Once only: a prompt that cannot be answered readably twice is the
    caller's to deal with, and it gets the second reply to raise on itself.
    """
    row, text = await _run_once(
        settings,
        session,
        tenant_id,
        agent=agent,
        assembled=assembled,
        requested_by=requested_by,
        existing_log=existing_log,
        images=images,
    )
    if readable is None:
        return row, text
    try:
        readable(text)
    except ValueError as exc:
        log.warning("generation.unreadable_retrying", agent=agent, error=str(exc)[:160])
        # Past the reply cache, which would hand the same unreadable text
        # straight back.
        with claude.fresh():
            row, text = await _run_once(
                settings,
                session,
                tenant_id,
                agent=agent,
                assembled=assembled,
                requested_by=requested_by,
                existing_log=row,
                images=images,
            )
    return row, text


async def _run_once(
    settings: Settings,
    session: Session,
    tenant_id: uuid.UUID,
    *,
    agent: str,
    assembled: AssembledPrompt,
    requested_by: uuid.UUID | None = None,
    existing_log: PromptLog | None = None,
    images: Sequence[claude.Image] | None = None,
) -> tuple[PromptLog, str]:
    row = existing_log or open_log(
        settings, session, tenant_id, agent=agent, assembled=assembled, requested_by=requested_by
    )
    row.attempts += 1
    row.status = PromptStatus.RUNNING
    checkpoint(session, settings)

    started = time.perf_counter()
    try:
        completion = await claude.complete(
            settings,
            prompt=assembled.body,
            system=assembled.system,
            images=images,
            model=model_for(settings, agent),
        )
    except claude.ClaudeNotConfigured as exc:
        _fail(settings, session, row, started, str(exc), retryable=False)
        raise GenerationUnavailable(str(exc)) from exc
    except claude.ClaudeCallFailed as exc:
        _fail(settings, session, row, started, str(exc), retryable=True)
        raise GenerationUnavailable(str(exc)) from exc

    row.response = completion.text
    row.model = completion.model
    row.input_tokens = completion.input_tokens
    row.output_tokens = completion.output_tokens
    row.latency_ms = int((time.perf_counter() - started) * 1000)
    row.status = PromptStatus.OK
    row.finished_at = datetime.now(UTC)
    row.error = None
    checkpoint(session, settings)

    log.info(
        "generation.ok",
        agent=agent,
        template=f"{row.template_id}@{row.template_version}",
        estimated_tokens=row.estimated_tokens,
        input_tokens=row.input_tokens,
        output_tokens=row.output_tokens,
        # Logged rather than stored: a cache read is billed at about a tenth
        # of plain input, so the hit rate is the number that explains the
        # bill, and it belongs where somebody watching cost can see it.
        cache_write=completion.cache_write_tokens,
        cache_read=completion.cache_read_tokens,
        replayed=completion.replayed,
        dollars=round(completion.dollars, 4),
        latency_ms=row.latency_ms,
    )
    return row, completion.text


def _fail(
    settings: Settings,
    session: Session,
    row: PromptLog,
    started: float,
    error: str,
    *,
    retryable: bool,
) -> None:
    """Mark the attempt, keeping the row so the failure is inspectable."""
    row.status = PromptStatus.RETRYING if retryable else PromptStatus.FAILED
    row.error = error[:4000]
    row.latency_ms = int((time.perf_counter() - started) * 1000)
    row.finished_at = datetime.now(UTC)
    checkpoint(session, settings)
    log.warning(
        "generation.failed",
        agent=row.agent,
        template=row.template_id,
        attempts=row.attempts,
        retryable=retryable,
        error=error[:200],
    )


def give_up(settings: Settings, session: Session, row: PromptLog, error: str) -> None:
    """Called when retries are exhausted: a `retrying` row that will never run
    again is a lie the dashboard would repeat."""
    row.status = PromptStatus.FAILED
    row.error = error[:4000]
    row.finished_at = datetime.now(UTC)
    checkpoint(session, settings)
