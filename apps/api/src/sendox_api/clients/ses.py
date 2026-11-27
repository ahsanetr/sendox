"""Amazon SES, wrapped (scope M16).

Everything this product knows about SES goes through here. The wrapper is thin
on purpose — it is not an abstraction over "email providers", because there is
one provider and inventing a seam for a second one before it exists produces a
lowest-common-denominator interface that fits neither.

What it does add is worth having:

**Credentials come from `Settings`, never from the ambient chain.** boto3 will
happily fall back to `~/.aws/credentials`, an instance profile, or an
environment variable nobody set deliberately. A worker that picks up a
developer's personal credentials sends a brand's email from the wrong AWS
account, and nothing surfaces it until somebody reads the headers of a message
that already went out. So the client is constructed with explicit keys or it
is not constructed at all.

**Failures are sorted into two kinds.** `SesUnavailable` is worth retrying —
throttling, a 5xx, a network blip. `SesRejected` is not: the address is
suppressed, the identity is not verified, the message is malformed. Retrying
the second kind burns quota against a result that cannot change, and the
distinction has to be made here because only here are the error codes visible.

**The sandbox is a first-class state, not an error.** A new SES account sends
200 a day at one a second to verified addresses only. That is the state this
project is in and will demo in, so `quota()` reports it plainly and the send
queue plans around it rather than discovering it one rejection at a time.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import structlog

from sendox_api.config import Settings

if TYPE_CHECKING:  # pragma: no cover - typing only
    from mypy_boto3_sesv2.client import SESV2Client

log = structlog.get_logger(__name__)

# SES error codes that mean "try again later" rather than "this will never
# work". Everything not listed is treated as permanent, which is the safe
# default: a retry loop on a permanent error is an outage that bills.
RETRYABLE_CODES = frozenset(
    {
        "TooManyRequestsException",
        "ThrottlingException",
        "ServiceUnavailable",
        "InternalServiceErrorException",
        "RequestTimeout",
        "LimitExceededException",
    }
)


class SesNotConfigured(RuntimeError):
    """No credentials. Not an outage — a deployment that was never finished."""


class SesUnavailable(RuntimeError):
    """SES could not be reached, or asked us to slow down. Retry this."""


class SesRejected(RuntimeError):
    """SES refused the message and will refuse it again. Do not retry.

    Carries the code so the caller can tell a suppressed recipient from an
    unverified sender — the first is one contact's problem and the second
    stops the whole run.
    """

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(f"{code}: {message}")


@dataclass(frozen=True, slots=True)
class Quota:
    """What SES will currently let this account do.

    `sandbox` is derived rather than stored: `ProductionAccessEnabled` is the
    field SES returns, and the double negative reads badly at every call site.
    """

    max_per_day: float
    max_per_second: float
    sent_last_24h: float
    sandbox: bool
    sending_enabled: bool
    enforcement_status: str

    @property
    def remaining_today(self) -> int:
        return max(0, int(self.max_per_day - self.sent_last_24h))

    def as_log(self) -> dict[str, Any]:
        return {
            "max_per_day": self.max_per_day,
            "max_per_second": self.max_per_second,
            "sent_last_24h": self.sent_last_24h,
            "remaining_today": self.remaining_today,
            "sandbox": self.sandbox,
            "sending_enabled": self.sending_enabled,
            "enforcement_status": self.enforcement_status,
        }


@dataclass(frozen=True, slots=True)
class IdentityStatus:
    """What SES thinks of a domain we are trying to send from."""

    identity: str
    verified: bool
    dkim_status: str
    dkim_tokens: tuple[str, ...]
    dkim_signing_enabled: bool
    # The zone DKIM CNAMEs point at. Returned by SES rather than hardcoded,
    # because it differs by region and by signing origin.
    dkim_hosted_zone: str = "dkim.amazonses.com"

    def as_log(self) -> dict[str, Any]:
        return {
            "identity": self.identity,
            "verified": self.verified,
            "dkim_status": self.dkim_status,
            "dkim_tokens": list(self.dkim_tokens),
            "dkim_signing_enabled": self.dkim_signing_enabled,
        }


def is_configured(settings: Settings) -> bool:
    return bool(settings.aws_access_key_id and settings.aws_secret_access_key)


# boto3 clients are not thread-safe to *create* concurrently but are safe to
# use once built, and building one costs ~100ms of botocore model loading. One
# per settings fingerprint, behind a lock.
_clients: dict[tuple[str, str], Any] = {}
_lock = threading.Lock()


def client(settings: Settings) -> SESV2Client:
    if not is_configured(settings):
        raise SesNotConfigured(
            "AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY are not set, so nothing can be sent."
        )
    key = (settings.aws_region, settings.aws_access_key_id or "")
    with _lock:
        existing = _clients.get(key)
        if existing is None:
            import boto3  # imported lazily: the web process may never send

            existing = boto3.client(
                "sesv2",
                region_name=settings.aws_region,
                aws_access_key_id=settings.aws_access_key_id,
                aws_secret_access_key=settings.aws_secret_access_key,
            )
            _clients[key] = existing
    return existing


def _translate(exc: Exception) -> Exception:
    """Turn a botocore error into one of ours, keeping the code."""
    from botocore.exceptions import BotoCoreError, ClientError

    if isinstance(exc, ClientError):
        code = str(exc.response.get("Error", {}).get("Code", "Unknown"))
        message = str(exc.response.get("Error", {}).get("Message", exc))
        if code in RETRYABLE_CODES:
            return SesUnavailable(f"{code}: {message}")
        return SesRejected(code, message)
    if isinstance(exc, BotoCoreError):
        # Connection, endpoint and credential-resolution problems all land
        # here, and all of them are worth another attempt.
        return SesUnavailable(str(exc))
    return exc


# ----------------------------------------------------------------- the calls


def quota(settings: Settings) -> Quota:
    try:
        account = client(settings).get_account()
    except Exception as exc:
        raise _translate(exc) from exc
    send_quota = account.get("SendQuota", {})
    return Quota(
        max_per_day=float(send_quota.get("Max24HourSend", 0)),
        max_per_second=float(send_quota.get("MaxSendRate", 0)),
        sent_last_24h=float(send_quota.get("SentLast24Hours", 0)),
        sandbox=not bool(account.get("ProductionAccessEnabled", False)),
        sending_enabled=bool(account.get("SendingEnabled", False)),
        enforcement_status=str(account.get("EnforcementStatus", "UNKNOWN")),
    )


def create_identity(settings: Settings, domain: str) -> IdentityStatus:
    """Register a sending domain and get its DKIM tokens.

    Idempotent from the caller's point of view: SES answers
    `AlreadyExistsException` for a domain it already holds, and the useful
    response in that case is the existing identity rather than an error.
    """
    kwargs: dict[str, Any] = {
        "EmailIdentity": domain,
        "DkimSigningAttributes": {"NextSigningKeyLength": "RSA_2048_BIT"},
    }
    if settings.ses_configuration_set:
        kwargs["ConfigurationSetName"] = settings.ses_configuration_set
    try:
        client(settings).create_email_identity(**kwargs)
    except Exception as exc:
        translated = _translate(exc)
        if isinstance(translated, SesRejected) and translated.code == "AlreadyExistsException":
            return identity(settings, domain)
        raise translated from exc
    return identity(settings, domain)


def identity(settings: Settings, domain: str) -> IdentityStatus:
    try:
        response = client(settings).get_email_identity(EmailIdentity=domain)
    except Exception as exc:
        raise _translate(exc) from exc
    dkim = response.get("DkimAttributes", {})
    return IdentityStatus(
        identity=domain,
        verified=bool(response.get("VerifiedForSendingStatus", False)),
        dkim_status=str(dkim.get("Status", "NOT_STARTED")),
        dkim_tokens=tuple(dkim.get("Tokens", []) or []),
        dkim_signing_enabled=bool(dkim.get("SigningEnabled", False)),
        dkim_hosted_zone=str(dkim.get("SigningHostedZone") or "dkim.amazonses.com"),
    )


def delete_identity(settings: Settings, domain: str) -> None:
    try:
        client(settings).delete_email_identity(EmailIdentity=domain)
    except Exception as exc:
        translated = _translate(exc)
        if isinstance(translated, SesRejected) and translated.code == "NotFoundException":
            return
        raise translated from exc


def send(
    settings: Settings,
    *,
    sender: str,
    to: str,
    subject: str,
    html: str,
    text: str,
    headers: dict[str, str] | None = None,
) -> str:
    """Send one email. Returns the SES message id.

    A text part is required rather than optional. A multipart message without
    one is scored worse by every filter, is unreadable to a screen reader, and
    M11 already produces the text alternative — making it optional here would
    be inviting a caller to skip it.

    `headers` carries the List-Unsubscribe pair that RFC 8058 and Gmail's bulk
    sender rules require. M18 fills it; this accepts it now so the send path
    does not have to change when it does.
    """
    if not text.strip():
        raise ValueError("refusing to send without a text/plain alternative")

    content: dict[str, Any] = {
        "Simple": {
            "Subject": {"Data": subject, "Charset": "UTF-8"},
            "Body": {
                "Text": {"Data": text, "Charset": "UTF-8"},
                "Html": {"Data": html, "Charset": "UTF-8"},
            },
        }
    }
    if headers:
        content["Simple"]["Headers"] = [
            {"Name": name, "Value": value} for name, value in headers.items()
        ]

    kwargs: dict[str, Any] = {
        "FromEmailAddress": sender,
        "Destination": {"ToAddresses": [to]},
        "Content": content,
    }
    if settings.ses_configuration_set:
        kwargs["ConfigurationSetName"] = settings.ses_configuration_set

    try:
        response = client(settings).send_email(**kwargs)
    except Exception as exc:
        raise _translate(exc) from exc
    return str(response["MessageId"])
