"""Every queue a task is routed to must have something draining it.

This exists because the opposite happened. `sendox.review_render` is routed to
a `qa` queue, and the local worker target passed no `-Q` at all — so it drained
the default queue, every review sat in Redis, and the December evaluation found
no reviews for emails it had just built. Nothing reported it: a queue with no
consumer is indistinguishable from a quiet one.

So the routing table is the source of truth, and the deployment has to answer
to it. These tests read the queue names out of `worker.task_routes` and then
look for each one in the places that actually start a worker: the Railway
service definitions, the image's own default command, and the Makefile. A
queue added without a consumer fails here rather than in production, where it
would fail silently and for weeks.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from sendox_api.worker import celery_app

REPO = Path(__file__).resolve().parents[3]
RAILWAY = REPO / ".railway" / "railway.ts"
MAKEFILE = REPO / "Makefile"
QA_IMAGE = REPO / "apps" / "api" / "Dockerfile.qa"

# The queue Celery uses when a task is routed nowhere.
DEFAULT = "celery"


def routed_queues() -> set[str]:
    routes = celery_app.conf.task_routes or {}
    return {str(route["queue"]) for route in routes.values() if route.get("queue")}


def drained_in(text: str) -> set[str]:
    """Every queue named by a `-Q a,b` anywhere in a file."""
    found: set[str] = set()
    for match in re.finditer(r"-Q[\"',\s]+([a-z0-9_,\s\"']+)", text):
        for name in re.split(r"[,\s\"']+", match.group(1)):
            if name:
                found.add(name)
    return found


def test_there_is_at_least_one_routed_queue() -> None:
    """If this fails the rest of the file is vacuously true."""
    assert routed_queues()


@pytest.mark.parametrize("queue", sorted(routed_queues()))
def test_a_railway_service_drains_every_routed_queue(queue: str) -> None:
    """The deployment has to answer to the routing table."""
    assert RAILWAY.is_file(), "the Railway configuration is not where this expects it"

    assert queue in drained_in(RAILWAY.read_text(encoding="utf-8")), (
        f"no Railway service passes -Q {queue}; tasks routed there would sit in "
        "Redis with nothing reporting it"
    )


@pytest.mark.parametrize("queue", sorted(routed_queues()))
def test_a_make_target_drains_every_routed_queue(queue: str) -> None:
    """And a developer can run one locally, which is how the gap was found."""
    assert queue in drained_in(MAKEFILE.read_text(encoding="utf-8")), (
        f"no make target passes -Q {queue}, so nothing drains it on a laptop"
    )


def test_the_default_queue_is_drained_explicitly() -> None:
    """`-Q celery` rather than nothing.

    A worker with no `-Q` drains the default queue only, which is the same
    behaviour — until a queue is added, when "no `-Q`" starts looking like
    "everything" to whoever reads it. Saying it means the next person adding a
    queue has to decide where it belongs.
    """
    assert DEFAULT in drained_in(MAKEFILE.read_text(encoding="utf-8"))
    assert DEFAULT in drained_in(RAILWAY.read_text(encoding="utf-8"))


def test_the_browser_image_defaults_to_the_queues_that_need_a_browser() -> None:
    """Both side queues photograph things, and only this image has Chromium."""
    command = drained_in(QA_IMAGE.read_text(encoding="utf-8"))

    assert {"qa", "library"} <= command


def test_the_image_that_imports_references_can_rasterise_a_pdf() -> None:
    """A reference can arrive as a PDF, and `pdftoppm` is how its first page
    becomes a picture. Without poppler the import fails with a message about a
    missing binary, which is honest and still a failure."""
    assert "poppler-utils" in QA_IMAGE.read_text(encoding="utf-8")
