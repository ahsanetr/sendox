"""The approval layer: run every check, score it, decide what happens (M12).

This module is the only thing in the product allowed to move a message out of
`draft`. FR23.21 says unvalidated content is never sent, and the way to make
that true is to give the status exactly one writer.

**It never writes `approved`.** The checks produce a verdict — clean, review,
blocked, incomplete — and a verdict is not a decision. A person approves, and
`approve()` refuses when the validation said they may not. FE-7's auto-approve
toggle would be the thing that lets a verdict stand on its own, and it is
deferred: it is defined over *trusted flows*, flows arrive with M14 in R2, and
an auto-approve switch with nothing to scope it to is a switch that means
"send unreviewed AI output", which is not a feature.

**Confidence is a weighted average of three checks, and the weights say what
this product believes.** Claims are half of it, because a false claim is the
only failure here that costs a merchant money. Voice is three tenths, because
sounding wrong is the failure that loses them a customer slowly. Spam is two
tenths, because it costs delivery and is the easiest of the three to fix.

The number is reported, never acted on alone. What decides whether an email
can be sent is the severities, and a confidence of 0.9 with one blocker is
still blocked — which is the point of having both. A single score that could
be overridden by its own components would be a score nobody could reason
about.

**A check that could not run makes the whole validation incomplete.** Not
"mostly validated". The worst outcome this module could produce is a clean
verdict on an email whose main check was skipped, so a skipped check is a
blocker and the verdict is `INCOMPLETE` until it runs.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, replace
from datetime import UTC, datetime

import structlog
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from sendox_api.config import Settings
from sendox_api.models import (
    BrandPage,
    EmailRender,
    Message,
    MessageStatus,
    PromptLog,
    Validation,
    Verdict,
)
from sendox_api.services import (
    brand_profile,
    claim_check,
    copy_guard,
    personalisation,
    spam_check,
    voice_check,
)
from sendox_api.services.findings import (
    Finding,
    Severity,
    blocked,
    sorted_findings,
    to_confirm,
)

log = structlog.get_logger(__name__)

# What confidence is made of. See the module docstring for the argument.
WEIGHTS = {"claims": 0.5, "voice": 0.3, "spam": 0.2}

# Below this, a person should look even when nothing specific was flagged.
# It exists so that an email that is mildly wrong in three ways at once does
# not pass because no single finding was serious.
LOW_CONFIDENCE = 0.70


class NotApprovable(RuntimeError):
    """Somebody tried to approve an email the checks said may not be sent."""


@dataclass(frozen=True, slots=True)
class Parts:
    """The message's text, in the pieces the checks want it in."""

    subject: str
    preheader: str
    body: str
    cta: str
    # The words of the built email, when there is one. The design agent's
    # copywriter fills the layout with its own sentences, so the draft above
    # and the email a customer receives are two different texts — and for a
    # while only the first was checked.
    design: str = ""

    @property
    def everything(self) -> str:
        return "\n\n".join(
            part
            for part in (self.subject, self.preheader, self.body, self.cta, self.design)
            if part.strip()
        )


def parts_of(message: Message) -> Parts:
    """The copy as a reader receives it: tokens resolved to their fallbacks.

    Checking the unresolved text would mean checking `{first_name|there}`
    instead of `there`, and a spam lexicon or a claim extractor reading brace
    syntax is reading something no subscriber will ever see.
    """
    body = message.body or {}
    cta = message.cta or {}
    return Parts(
        subject=" ".join(personalisation.preview(s) for s in (message.subject_variants or [])),
        preheader=personalisation.preview(message.preheader or ""),
        body="\n\n".join(
            personalisation.preview(str(body.get(part) or ""))
            for part in ("hook", "value", "proof", "close")
        ).strip(),
        cta=personalisation.preview(str(cta.get("label") or "")),
    )


def built_text(session: Session, message: Message) -> str:
    """What the latest built email says, as plain text. Empty if none is built."""
    row = session.scalars(
        select(EmailRender)
        .where(EmailRender.message_id == message.id)
        .order_by(EmailRender.version.desc())
        .limit(1)
    ).first()
    if row is None or not row.spec:
        return ""
    return personalisation.preview(row.text or "")


def brand_copy(session: Session) -> str:
    """The brand's own crawled writing, for the spam lexicon's exemption.

    Excluded pages are left out. A merchant who removed a page from the
    knowledge base has said it does not represent them, and quietly using it
    to justify a phrase would be reading the exclusion backwards.
    """
    return " ".join(
        page.text or "" for page in session.scalars(select(BrandPage)) if page.excluded_at is None
    )


async def validate(
    settings: Settings,
    session: Session,
    tenant_id: uuid.UUID,
    message: Message,
    *,
    requested_by: uuid.UUID | None = None,
) -> Validation:
    """Run every check over a message and store the result.

    Does not commit and does not send. It flushes a row and sets the message's
    status, and that is the whole of its authority.
    """
    parts = replace(parts_of(message), design=built_text(session, message))
    checks_run: list[str] = []
    checks_skipped: list[str] = []
    findings: list[Finding] = []

    # --- claims (FE-1). Shape first, because it cannot be unavailable.
    # The brief goes in as evidence: the merchant is the authority on their
    # own offer, and a sale run through a discount code leaves nothing in the
    # catalogue to find.
    evidence = claim_check.gather(
        session, brief=message.goal or "", confirmed=message.confirmed_claims or []
    )
    # The brand's own money and language, so "499 kr" and "40 % rabatt" are
    # claims here and not just prose. Unknown falls back to every currency and
    # every language at once, which over-matches rather than under-matches.
    brand_locale = brand_profile.resolve_locale(session, tenant_id)
    claims = claim_check.claims_by_shape(
        parts.everything, patterns=claim_check.patterns_for(brand_locale)
    )
    extracted, prompt_log, claim_error = await claim_check.extract(
        settings, session, tenant_id, copy=parts.everything, requested_by=requested_by
    )
    claims.extend(extracted)
    claims = claim_check.dedupe(claims)
    findings.extend(claim_check.verify(claims, evidence))
    noted = claim_check.offer_note(evidence)
    if noted is not None:
        findings.append(noted)

    if claim_error:
        checks_skipped.append("claims.extracted")
        findings.append(
            Finding(
                check="claim",
                severity=Severity.BLOCKER,
                summary="The email was not fully checked for invented facts.",
                detail=(
                    f"{claim_error}. Claims with a recognisable shape — prices, "
                    "discounts, deadlines, stock — were still checked, but anything "
                    "stated in plain prose was not. This cannot be approved until "
                    "the check runs."
                ),
            )
        )
    checks_run.append("claims.shape")
    if not claim_error:
        checks_run.append("claims.extracted")

    # --- unfinished copy. Nothing stored now can hold a gap, but drafts
    # written before that was true can, and so can one edited by hand.
    gaps = copy_guard.problems(parts.everything)
    if gaps:
        findings.append(
            Finding(
                check="structure",
                severity=Severity.BLOCKER,
                summary="The email has unfinished copy in it.",
                detail=(
                    "A placeholder, a token with no fallback or a writer's note would be "
                    "sent exactly as it is written. Remove it or finish the sentence."
                ),
                quote=", ".join(gaps[:4]),
            )
        )
    checks_run.append("unfinished")

    # --- spam and compliance (FE-3, FE-4)
    spam_findings = spam_check.check(parts.everything, brand_copy=brand_copy(session))
    findings.extend(spam_findings)
    checks_run.append("spam")
    checks_run.append("compliance")

    # --- brand voice (FE-2)
    voice = voice_check.measure(settings, tenant_id, parts.body or parts.everything)
    findings.extend(voice_check.findings_for(voice))
    (checks_run if voice.ratio is not None else checks_skipped).append("voice")

    # --- confidence (FE-5)
    scores = {
        "claims": claim_check.score(findings),
        "spam": spam_check.score(spam_findings),
        "voice": voice_check.score_of(voice),
    }
    confidence = round(sum(scores[key] * weight for key, weight in WEIGHTS.items()), 2)

    verdict = _verdict(findings, confidence, incomplete="claims.extracted" in checks_skipped)
    # A claim waiting on the merchant is not a reason to refuse the email and
    # not a thing to approve past either: they answer it, and then it is
    # approvable like any other.
    approvable = verdict in (Verdict.CLEAN, Verdict.REVIEW)

    row = Validation(
        tenant_id=tenant_id,
        message_id=message.id,
        version=_next_version(session, message.id),
        verdict=verdict,
        approvable=approvable,
        confidence=confidence,
        scores=scores,
        findings=[finding.as_log() for finding in sorted_findings(findings)],
        claims=[claim.as_log() for claim in claims],
        voice=voice.as_log(),
        checks_run=checks_run,
        checks_skipped=checks_skipped,
        prompt_log_id=prompt_log.id if prompt_log else None,
        requested_by=requested_by,
    )
    session.add(row)

    # The one place a message leaves `draft`. `needs_review` either way: a
    # clean verdict is still an email nobody has read.
    message.status = MessageStatus.NEEDS_REVIEW
    session.flush()

    log.info(
        "validation.ran",
        tenant=str(tenant_id),
        message=str(message.id),
        verdict=verdict.value,
        confidence=confidence,
        findings=len(findings),
        claims=len(claims),
        skipped=checks_skipped,
    )
    return row


def _verdict(findings: list[Finding], confidence: float, *, incomplete: bool) -> Verdict:
    if incomplete:
        return Verdict.INCOMPLETE
    if blocked(findings):
        return Verdict.BLOCKED
    if to_confirm(findings):
        return Verdict.CONFIRM
    if confidence < LOW_CONFIDENCE or any(
        finding.severity is Severity.WARNING for finding in findings
    ):
        return Verdict.REVIEW
    return Verdict.CLEAN


def _next_version(session: Session, message_id: uuid.UUID) -> int:
    highest = session.scalar(
        select(func.max(Validation.version)).where(Validation.message_id == message_id)
    )
    return (highest or 0) + 1


def latest(session: Session, message_id: uuid.UUID) -> Validation | None:
    return session.scalars(
        select(Validation)
        .where(Validation.message_id == message_id)
        .order_by(Validation.version.desc())
        .limit(1)
    ).first()


# ------------------------------------------------- answering "please confirm"

_SENTENCE_END = re.compile(r"(?<=[.!?…])\s+|\n+")


def strike(text: str, quote: str) -> str:
    """`text` without the sentence that makes this claim.

    The sentence, not the phrase: "Everything is 40% off until Sunday" with
    the figure cut out is "Everything is off until Sunday", which is worse
    than saying nothing.
    """
    needle = " ".join(quote.split()).lower()
    if not needle or needle not in " ".join(text.split()).lower():
        return text
    kept = [
        sentence
        for sentence in _SENTENCE_END.split(text)
        if needle not in " ".join(sentence.split()).lower()
    ]
    return " ".join(part.strip() for part in kept if part.strip())


def _strike_within(value: object, quote: str) -> object:
    if isinstance(value, str):
        return strike(value, quote)
    if isinstance(value, list):
        return [_strike_within(item, quote) for item in value]
    if isinstance(value, dict):
        return {
            # Addresses and ids are not prose, and a URL containing "40" is
            # not a claim about forty of anything.
            key: (
                item
                if key in ("block", "url", "image_url", "product_id", "variant_id")
                else _strike_within(item, quote)
            )
            for key, item in value.items()
        }
    return value


def confirm_claim(message: Message, quote: str) -> None:
    """The merchant says this is true. From here on it is their statement."""
    said = " ".join(quote.split())
    if said and said not in (message.confirmed_claims or []):
        message.confirmed_claims = [*(message.confirmed_claims or []), said]


def remove_claim(session: Session, message: Message, quote: str) -> EmailRender | None:
    """Take the claim out of the draft and out of the built email's design.

    Returns the latest render if its design changed, so the caller can build
    it again — this edits words and cannot compile an email.
    """
    message.subject_variants = [
        kept for kept in (strike(s, quote) for s in message.subject_variants or []) if kept
    ] or list(message.subject_variants or [])
    message.preheader = strike(message.preheader or "", quote)
    message.body = {
        key: strike(value, quote) if isinstance(value, str) else value
        for key, value in (message.body or {}).items()
    }

    row = session.scalars(
        select(EmailRender)
        .where(EmailRender.message_id == message.id)
        .order_by(EmailRender.version.desc())
        .limit(1)
    ).first()
    if row is None or not row.spec:
        return None
    changed = _strike_within(row.spec, quote)
    if changed == row.spec:
        return None
    row.spec = changed  # type: ignore[assignment]
    return row


# ------------------------------------------------------------ human decisions


def approve(
    session: Session, message: Message, *, by: uuid.UUID | None, note: str = ""
) -> Validation:
    """Record that a person is willing to send this. Raises if they may not.

    The guard is here and not in the router because it is a rule about the
    domain, not about HTTP: there must be no second path to `approved` that
    forgets to check. A message whose latest validation is blocked, incomplete
    or absent cannot be approved by anybody, including an administrator —
    the fix is to change the email, not the permission.
    """
    row = latest(session, message.id)
    if row is None:
        raise NotApprovable("this message has not been validated yet")
    if not row.approvable:
        if row.verdict is Verdict.CONFIRM:
            waiting = sum(1 for f in row.findings if f.get("severity") == "confirm")
            raise NotApprovable(
                f"{waiting} claim(s) in this email are waiting on you: "
                "confirm or remove each one, then approve"
            )
        raise NotApprovable(
            f"the checks returned {row.verdict.value}; "
            "fix what was found and validate again before approving"
        )

    row.approved_by = by
    row.approved_at = datetime.now(UTC)
    row.rejected_by = None
    row.rejected_at = None
    row.decision_note = note
    message.status = MessageStatus.APPROVED
    session.flush()
    log.info("validation.approved", message=str(message.id), validation=str(row.id))
    return row


def reject(
    session: Session, message: Message, *, by: uuid.UUID | None, note: str = ""
) -> Validation:
    """Record that a person will not send this, and why.

    A rejection needs no validation to exist and no verdict to permit it. A
    person may always decline to send an email, including a clean one, and
    `note` is the most valuable text in the table — it is the only signal the
    agents get about what a human would not put their name to.
    """
    row = latest(session, message.id)
    if row is None:
        raise NotApprovable("this message has not been validated yet")

    row.rejected_by = by
    row.rejected_at = datetime.now(UTC)
    row.approved_by = None
    row.approved_at = None
    row.decision_note = note
    message.status = MessageStatus.REJECTED
    session.flush()
    log.info("validation.rejected", message=str(message.id), validation=str(row.id))
    return row


def as_detail(row: Validation, prompt_log: PromptLog | None = None) -> dict[str, object]:
    """The validation as the review screen reads it."""
    return {
        "id": str(row.id),
        "version": row.version,
        "verdict": row.verdict.value,
        "approvable": row.approvable,
        "confidence": row.confidence,
        "scores": row.scores,
        "weights": WEIGHTS,
        "findings": row.findings,
        "claims": row.claims,
        "voice": row.voice,
        "checks_run": row.checks_run,
        "checks_skipped": row.checks_skipped,
        "prompt_log_id": str(row.prompt_log_id) if row.prompt_log_id else None,
        "approved_at": row.approved_at.isoformat() if row.approved_at else None,
        "rejected_at": row.rejected_at.isoformat() if row.rejected_at else None,
        "decision_note": row.decision_note,
        "model": prompt_log.model if prompt_log else "",
    }
