"""Transactional email — verification links, password resets.

**Two transports, and the choice is made by what is configured.** When AWS
credentials are present this goes through the SES API, the same path campaign
email already takes; otherwise it falls back to SMTP, which Mailpit answers
in a Docker stack.

That fallback used to be the only path, and on a machine running the native
stack it pointed at a port with nothing behind it. Every verification email
this installation has ever tried to send failed with a connection refused
that only appeared in a worker log — so signup looked like it worked and the
link never arrived. The SES client was sitting right there, already sending
campaigns successfully through a verified domain.

**`mail_from` must be on a verified domain.** SES rejects anything else, and
it is the one piece of configuration this needs that SMTP did not.

Sending happens in a worker, never in a request: a slow mail server must not
slow down a signup.
"""

import smtplib
import ssl
from dataclasses import dataclass
from email.message import EmailMessage

import structlog

from sendox_api.clients import ses
from sendox_api.config import Settings

log = structlog.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class Outgoing:
    to: str
    subject: str
    text: str


# Domains reserved so that they can never belong to anybody (RFC 2606 and
# RFC 6761). Every account the test suite makes lives at one of these, which
# is what makes "is this test data" a question with a certain answer.
RESERVED_DOMAINS = ("example.com", "example.org", "example.net")
RESERVED_SUFFIXES = (".test", ".example", ".invalid", ".localhost")
# A mail catcher on this machine or beside it in compose. Anything else is a
# server that delivers.
LOCAL_SMTP_HOSTS = ("localhost", "127.0.0.1", "::1", "mailpit", "mailhog")


def refusal(settings: Settings, to: str) -> str | None:
    """Why this message must not be sent, or `None` if it may be.

    Asked by the task at the moment of sending rather than by whoever queued
    it, because the two are different processes with different configuration:
    12,434 messages to test addresses were once found waiting on a developer's
    broker, queued by the test suite, and the only thing that stopped them
    being sent was that no worker happened to be running.
    """
    domain = to.rsplit("@", 1)[-1].strip().strip(">").lower()
    if domain in RESERVED_DOMAINS or domain.endswith(RESERVED_SUFFIXES):
        return f"{domain} is a reserved test domain"
    if settings.env == "test":
        return "this process is configured for tests"
    if not settings.is_production:
        if ses.is_configured(settings):
            return "a real mail service is configured outside production"
        if settings.smtp_host.strip().lower() not in LOCAL_SMTP_HOSTS:
            return f"{settings.smtp_host} is not a local mail catcher, and this is not production"
    return None


def send(settings: Settings, message: Outgoing) -> None:
    """Deliver one message, by whichever transport is configured."""
    if ses.is_configured(settings):
        _send_via_ses(settings, message)
        return
    _send_via_smtp(settings, message)


def _send_via_ses(settings: Settings, message: Outgoing) -> None:
    """The same client campaigns use.

    A plain-text body with a minimal HTML part, because these are links to
    click rather than anything to look at — and an HTML-only transactional
    email is one a text client cannot act on.
    """
    html = '<html><body><pre style="font:14px/1.5 sans-serif">{}</pre></body></html>'.format(
        message.text.replace("&", "&amp;").replace("<", "&lt;")
    )
    identifier = ses.send(
        settings,
        sender=settings.mail_from,
        to=message.to,
        subject=message.subject,
        html=html,
        text=message.text,
    )
    log.info("email.sent", to=message.to, subject=message.subject, transport="ses", id=identifier)


def _send_via_smtp(settings: Settings, message: Outgoing) -> None:
    email = EmailMessage()
    email["From"] = settings.mail_from
    email["To"] = message.to
    email["Subject"] = message.subject
    email.set_content(message.text)

    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=15) as server:
        # Mailpit accepts plaintext; SES requires STARTTLS and credentials.
        if settings.smtp_use_tls:
            server.starttls(context=ssl.create_default_context())
        if settings.smtp_username and settings.smtp_password:
            server.login(settings.smtp_username, settings.smtp_password)
        server.send_message(email)

    log.info("email.sent", to=message.to, subject=message.subject, transport="smtp")


def verification_email(settings: Settings, to: str, token: str) -> Outgoing:
    link = f"{settings.web_base_url}/account/verify?token={token}"
    return Outgoing(
        to=to,
        subject="Confirm your Sendox email address",
        text=(
            "Welcome to Sendox.\n\n"
            f"Confirm your email address to activate your account:\n{link}\n\n"
            "The link expires in 24 hours. If you did not sign up, ignore this email.\n"
        ),
    )


def password_reset_email(settings: Settings, to: str, token: str) -> Outgoing:
    link = f"{settings.web_base_url}/account/reset?token={token}"
    return Outgoing(
        to=to,
        subject="Reset your Sendox password",
        text=(
            "Someone asked to reset the password for this Sendox account.\n\n"
            f"Set a new password:\n{link}\n\n"
            "The link expires in one hour. If this was not you, no action is needed "
            "and your password is unchanged.\n"
        ),
    )


def invitation_email(
    settings: Settings, to: str, token: str, workspace: str, role: str, inviter: str
) -> Outgoing:
    link = f"{settings.web_base_url}/account/invite?token={token}"
    return Outgoing(
        to=to,
        subject=f"{inviter} invited you to {workspace} on Sendox",
        text=(
            f"{inviter} has invited you to join the {workspace} workspace on Sendox "
            f"as {role}.\n\n"
            f"Accept the invitation:\n{link}\n\n"
            "The link expires in 7 days.\n"
        ),
    )
