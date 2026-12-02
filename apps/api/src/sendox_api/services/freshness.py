"""Whether the running process is still the code on disk.

This has now cost four debugging sessions. Twice it was the Celery worker
holding a module from before a fix; once the API answering 404 for a route
that existed; and once — the expensive one — the Design Agent producing
emails from the three fixed layouts while the composer that replaced them
sat on disk, unreachable, because the server had started three hours before
it was written.

Every time, the symptom pointed at the code and the code was fine. A stale
process is invisible from the outside: it answers, it logs, it is simply
running something else.

So the process reports when it started and how new its own source is. The
check is a file-modification time, which is cheap, and it is only ever a
hint — it cannot tell a comment from a rewrite — but "your server predates
the thing you are testing" is the one sentence that would have saved all
four.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import structlog

log = structlog.get_logger(__name__)

# When the interpreter began. Close enough to when the modules were
# imported, and it needs no import-time bookkeeping to be correct.
STARTED = time.time()

# Directory names that are not source, and whose churn says nothing about
# whether this process is behind. Matched against the path's own parts,
# never as a substring of the absolute path — "var" appears in
# `/private/var/folders/...`, which made every file look ignorable and the
# whole check silently answer "no source found".
IGNORED = frozenset({"__pycache__", ".venv", "var", "versions", ".pytest_cache", "node_modules"})


@dataclass(frozen=True)
class Freshness:
    started_at: str
    newest_source_at: str | None
    stale: bool
    hint: str
    # The commit this process was built from. Railway injects it; locally
    # there is none, and saying so beats inventing one.
    commit: str | None = None

    def as_dict(self) -> dict[str, object]:
        return {
            "started_at": self.started_at,
            "newest_source_at": self.newest_source_at,
            "stale": self.stale,
            "hint": self.hint,
            "commit": self.commit,
        }


def _commit() -> str | None:
    """The deployed commit, short.

    Railway sets `RAILWAY_GIT_COMMIT_SHA`. On a laptop nothing does, and a
    missing value is the honest answer — reading `git rev-parse` here would
    report the working tree rather than what is running, which is exactly
    the confusion this module exists to prevent.
    """
    import os

    sha = os.environ.get("RAILWAY_GIT_COMMIT_SHA") or os.environ.get("GIT_COMMIT_SHA")
    return sha[:12] if sha else None


def _newest_source(root: Path) -> float | None:
    newest: float | None = None
    for path in root.rglob("*.py"):
        if IGNORED.intersection(path.relative_to(root).parts):
            continue
        try:
            changed = path.stat().st_mtime
        except OSError:
            continue
        if newest is None or changed > newest:
            newest = changed
    return newest


def check(root: Path | None = None) -> Freshness:
    """Is this process running code older than what is on disk?"""
    source = root or Path(__file__).resolve().parents[1]
    newest = _newest_source(source)

    def stamp(value: float) -> str:
        return datetime.fromtimestamp(value, UTC).isoformat(timespec="seconds")

    if newest is None:
        return Freshness(stamp(STARTED), None, False, "no source files found to compare", _commit())

    stale = newest > STARTED
    if stale:
        minutes = int((newest - STARTED) / 60)
        hint = (
            f"this process started {minutes} minutes before the newest source "
            f"file changed, so it is running older code. Restart the API and "
            f"the Celery worker."
        )
    else:
        hint = "running the code on disk"
    return Freshness(stamp(STARTED), stamp(newest), stale, hint, _commit())


def warn_if_stale() -> None:
    """Log once at startup, so a stale worker says so in its own output."""
    state = check()
    if state.stale:
        log.warning("process.stale", **state.as_dict())
