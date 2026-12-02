"""Sentry, started once per process and only where it is wanted.

Three processes need this and they need different things from it. The API is a
web app, so it wants the FastAPI integration and HTTP transaction names. The
worker and Beat are Celery, so they want the Celery integration and task names
— and Celery forks and spawns, so the only safe place to call `init` is inside
a startup signal rather than at import time.

**An empty DSN means off.** Locally nothing is set, and a laptop should not
need a Sentry account to run the stack, so `start` returns `False` and nothing
is installed. That is the common case in development and must stay silent.

What we deliberately do not send:

- **No PII.** `send_default_pii=False` keeps request bodies, cookies, headers
  and the user's address out of the payload. The database holds merchant
  contact lists; a crash report is not the place for any of it.
- **No profiles.** `profiles_sample_rate=0.0`.
- **No metrics.** There is no working switch for this: `enable_metrics` was
  turned into a no-op in sentry-sdk 2.68 and passing it only logs a warning on
  every boot (`client.py` says so in as many words). Metrics in 2.x are
  emitted when code calls `sentry_sdk.metrics.*`, which this codebase never
  does — so `before_send_metric` is the enforcement, and it drops anything a
  dependency might emit on our behalf.
"""

from __future__ import annotations

import logging
import os

import structlog

from sendox_api.config import Settings

log = structlog.get_logger(__name__)

# Ten per cent of requests get a performance trace. Enough to see a slow
# endpoint, small enough that the free plan's quota is spent on errors.
TRACES_SAMPLE_RATE = 0.1

# Warnings become breadcrumbs — the context leading up to a failure. Only
# errors become events, because a warning on its own is not worth an alert.
BREADCRUMB_LEVEL = logging.WARNING
EVENT_LEVEL = logging.ERROR

# True once `init` has run in this process, so a second call is a no-op rather
# than a second client. Celery can emit more than one startup signal.
_started = False


def _drop_metric(_metric: object, _hint: object) -> None:
    """Discard every metric. See the module docstring for why this is the
    mechanism rather than `enable_metrics=False`."""
    return None


def start(settings: Settings, *, service: str) -> bool:
    """Initialise Sentry for this process. Returns whether it was started.

    `service` is "api", "worker" or "beat" and decides which integration is
    installed. It is also sent as a tag, because "which process raised this"
    is the first question asked of any error here and the three share an image.
    """
    global _started

    if not settings.sentry_dsn:
        return False
    if _started:
        return True

    import sentry_sdk
    from sentry_sdk.integrations.logging import LoggingIntegration

    integrations: list[object] = [
        LoggingIntegration(level=BREADCRUMB_LEVEL, event_level=EVENT_LEVEL),
    ]

    if service == "api":
        from sentry_sdk.integrations.fastapi import FastApiIntegration
        from sentry_sdk.integrations.starlette import StarletteIntegration

        # FastAPI's integration builds on Starlette's; both are listed because
        # transaction names come from the Starlette router and the dependency
        # spans come from FastAPI.
        integrations.extend([StarletteIntegration(), FastApiIntegration()])
    else:
        from sentry_sdk.integrations.celery import CeleryIntegration

        integrations.append(CeleryIntegration())

    sentry_sdk.init(
        dsn=settings.sentry_dsn,
        # The Railway environment, so production and a PR environment do not
        # land in one pile. Falls back to our own setting off-platform.
        environment=os.environ.get("RAILWAY_ENVIRONMENT_NAME") or settings.env,
        # The deployed commit. Without it every regression is attributed to
        # "unknown" and Sentry cannot tell you which deploy introduced it.
        release=os.environ.get("RAILWAY_GIT_COMMIT_SHA"),
        integrations=integrations,  # type: ignore[arg-type]
        traces_sample_rate=TRACES_SAMPLE_RATE,
        profiles_sample_rate=0.0,
        # Merchant contact data lives in this database. None of it belongs in
        # an error report.
        send_default_pii=False,
        before_send_metric=_drop_metric,
    )
    sentry_sdk.set_tag("service", service)

    _started = True
    log.info(
        "sentry.started",
        service=service,
        environment=os.environ.get("RAILWAY_ENVIRONMENT_NAME") or settings.env,
        release=(os.environ.get("RAILWAY_GIT_COMMIT_SHA") or "unset")[:12],
        traces_sample_rate=TRACES_SAMPLE_RATE,
    )
    return True


def _reset_for_tests() -> None:
    """Forget that `init` ran, so a test can exercise `start` more than once."""
    global _started
    _started = False


__all__ = ["BREADCRUMB_LEVEL", "EVENT_LEVEL", "TRACES_SAMPLE_RATE", "start"]
