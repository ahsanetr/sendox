"""Whether the worker is alive, and how far behind it is.

Two different questions, and the second is the one that catches a problem
early. A worker can be running, answering a ping, and still be twenty
minutes behind because every task it picks up takes four of them — which is
exactly the shape of this workload now that building an email is a job.

Depth comes from Redis rather than from Celery's inspect API, because
`llen` on the queue key is a number the broker already knows and does not
require a round trip to every worker. Liveness does need the round trip,
and is given a short timeout: a health endpoint that waits on a dead worker
is a health endpoint that reports the whole service as dead.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import structlog

from sendox_api.config import Settings

log = structlog.get_logger(__name__)

# Celery's default queue name. Named here rather than reached for inline so
# that adding a second queue is one edit in one place.
QUEUES = ("celery",)

# A worker that has not answered in this long is reported as unreachable.
# Kept short on purpose: this runs inside a health endpoint.
PING_TIMEOUT_SECONDS = 1.5

# Above this, something is wrong — either the worker is down or the work is
# arriving faster than it can be done. Either way it is worth saying so on
# the System page rather than waiting for somebody to notice slow drafts.
BACKLOG_WARNING = 25


@dataclass
class QueueHealth:
    reachable: bool
    workers: list[str] = field(default_factory=list)
    depth: dict[str, int] = field(default_factory=dict)
    note: str = ""

    @property
    def backlog(self) -> int:
        return sum(self.depth.values())

    @property
    def healthy(self) -> bool:
        return self.reachable and self.backlog < BACKLOG_WARNING

    def as_dict(self) -> dict[str, object]:
        return {
            "reachable": self.reachable,
            "healthy": self.healthy,
            "workers": self.workers,
            "depth": self.depth,
            "backlog": self.backlog,
            "warn_above": BACKLOG_WARNING,
            "note": self.note,
        }


def depth(settings: Settings) -> dict[str, int]:
    """How many tasks are waiting, per queue.

    Read straight off the broker. A queue key that does not exist yet means
    nothing has ever been enqueued, which is zero rather than an error.
    """
    import redis

    client = redis.Redis.from_url(settings.redis_url, socket_timeout=PING_TIMEOUT_SECONDS)
    try:
        return {name: int(client.llen(name) or 0) for name in QUEUES}
    finally:
        client.close()


def check(settings: Settings) -> QueueHealth:
    """Is the worker there, and is it keeping up?"""
    try:
        waiting = depth(settings)
    except Exception as exc:  # noqa: BLE001 - a health check reports, never raises
        log.info("queue.unreachable", error=str(exc)[:200])
        return QueueHealth(reachable=False, note=f"broker unreachable: {str(exc)[:120]}")

    workers: list[str] = []
    try:
        from sendox_api.worker import celery_app

        replies = celery_app.control.ping(timeout=PING_TIMEOUT_SECONDS) or []
        workers = [name for reply in replies for name in reply]
    except Exception as exc:  # noqa: BLE001 - same
        log.info("queue.ping_failed", error=str(exc)[:200])

    health = QueueHealth(reachable=True, workers=workers, depth=waiting)
    if not workers:
        health.note = "the broker is up but no worker answered — nothing is being processed"
    elif health.backlog >= BACKLOG_WARNING:
        health.note = f"{health.backlog} tasks waiting, which is more than usual"
    return health


__all__ = ["BACKLOG_WARNING", "QueueHealth", "check", "depth"]
