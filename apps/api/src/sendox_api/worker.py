"""Celery application.

Shares the API's codebase on purpose: workers need the same models, settings and
service clients, and a second package would mean duplicating all of it.
"""

from typing import Any

from celery import Celery
from celery.schedules import crontab
from celery.signals import beat_init, celeryd_init

from sendox_api import observability
from sendox_api.config import get_settings
from sendox_api.db import assert_cannot_bypass_rls
from sendox_api.services import freshness

settings = get_settings()

# A worker holding modules from before a fix is the single most common way
# a change here appears not to have worked. It says so in its own log, at
# startup, where somebody debugging it is already looking.
freshness.warn_if_stale()

# The queue the visual QA loop runs on. Named here because three places need
# to agree about it: the router below, the worker that drains it, and the
# task that enqueues onto it.
QA_QUEUE = "qa"

# Importing a library reference holds a browser open twice and makes two vision
# calls, so it gets its own queue for the same reason QA does: a batch of
# thirty-three files must not sit in front of every merchant's send and sync.
LIBRARY_QUEUE = "library"

celery_app = Celery(
    "sendox",
    broker=settings.redis_url,
    backend=settings.redis_url,
    include=["sendox_api.tasks"],
)

celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="UTC",
    enable_utc=True,
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    result_expires=3600,
    # Looking at an email holds a browser open for a minute or two and a few
    # hundred megabytes with it. On the shared queue, four of those at once
    # would starve every send, sync and crawl behind them — so the QA work
    # goes to its own queue, drained by its own worker at concurrency one.
    # Everything else keeps the default queue and its four threads.
    task_routes={
        "sendox.review_render": {"queue": QA_QUEUE},
        "sendox.import_library_file": {"queue": LIBRARY_QUEUE},
        "sendox.redraw_library_import": {"queue": LIBRARY_QUEUE},
    },
    # Periodic jobs land here as phases need them (e.g. the 15-minute Shopify
    # incremental sync in phase 2.1).
    beat_schedule={
        "heartbeat": {
            "task": "sendox.heartbeat",
            "schedule": crontab(minute="*/15"),
        },
        # 02:30 UTC: after the day's work, before anybody is looking.
        "nightly-backup": {
            "task": "sendox.backup_database",
            "schedule": crontab(hour="2", minute="30"),
        },
    },
)


# Sentry is started from a startup signal rather than at import time, because
# this module is imported by the API as well — `sendox_api.tasks` is reachable
# from a request handler — and the API installs the FastAPI integration
# instead. Importing must therefore install nothing.
#
# Two signals, not one. `celeryd_init` fires for a worker; Beat never emits it,
# and it has its own `beat_init`. Wiring only the first leaves Beat silently
# unreported, which is the process you would least notice had stopped.


@celeryd_init.connect
def _start_sentry_for_worker(**_: Any) -> None:
    observability.start(settings, service="worker")
    assert_cannot_bypass_rls(settings)


@beat_init.connect
def _start_sentry_for_beat(**_: Any) -> None:
    observability.start(settings, service="beat")
    assert_cannot_bypass_rls(settings)
