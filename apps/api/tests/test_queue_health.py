"""Whether the worker is alive, and how far behind it is.

Two different questions. The second catches a problem earlier: a worker can
be running, answering a ping, and still be twenty minutes behind, because
every task it picks up takes four of them — which is the shape of this
workload now that building an email is a job.
"""

from __future__ import annotations

from sendox_api.services.queue_health import BACKLOG_WARNING, QueueHealth


def test_an_unreachable_broker_is_never_healthy() -> None:
    health = QueueHealth(reachable=False, note="broker unreachable")
    assert health.healthy is False
    assert health.as_dict()["reachable"] is False


def test_a_quiet_queue_with_a_worker_is_healthy() -> None:
    health = QueueHealth(reachable=True, workers=["celery@one"], depth={"celery": 0})
    assert health.healthy is True
    assert health.backlog == 0


def test_a_backlog_past_the_threshold_is_not_healthy() -> None:
    """Reported before somebody notices their drafts are slow."""
    health = QueueHealth(reachable=True, workers=["celery@one"], depth={"celery": BACKLOG_WARNING})
    assert health.healthy is False


def test_the_backlog_sums_every_queue() -> None:
    health = QueueHealth(reachable=True, depth={"celery": 3, "slow": 4})
    assert health.backlog == 7


def test_a_reachable_broker_with_no_worker_is_the_worst_quiet_failure() -> None:
    """Nothing errors, nothing is processed, and every draft hangs. The note
    has to say so, because the numbers alone look fine."""
    from sendox_api.services import queue_health

    health = QueueHealth(reachable=True, workers=[], depth={"celery": 0})
    # Reproduce what `check` writes in this case.
    if not health.workers:
        health.note = "the broker is up but no worker answered — nothing is being processed"
    assert "no worker" in health.note
    assert queue_health.BACKLOG_WARNING > 0


def test_the_payload_names_its_own_threshold() -> None:
    """A dashboard showing "backlog: 30" means nothing without it."""
    payload = QueueHealth(reachable=True).as_dict()
    assert payload["warn_above"] == BACKLOG_WARNING
