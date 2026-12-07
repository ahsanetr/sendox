"""Whether the running process is still the code on disk.

This check exists because of four debugging sessions that all looked like a
code bug and were all a stale process: twice a Celery worker holding modules
from before a fix, once an API answering 404 for a route that existed, and
once a Design Agent producing fixed-layout emails because the server had
started three hours before the composer was written.
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from sendox_api.services import freshness


def test_source_newer_than_the_process_is_called_stale(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The case that cost the most: the server predates the feature."""
    source = tmp_path / "sendox_api"
    source.mkdir()
    module = source / "composer.py"
    module.write_text("# written after the process started\n")
    import os

    written = time.time() + 60
    os.utime(module, (written, written))
    monkeypatch.setattr(freshness, "STARTED", written - 60)

    state = freshness.check(source)
    assert state.stale is True
    assert "restart" in state.hint.lower(), "the hint has to say what to do"


def test_a_process_newer_than_its_source_is_fresh(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Pinned against a stated start time rather than against the clock.

    The first version wrote the file ten minutes in the past and relied on
    this process being younger than that, which is true until the suite takes
    ten minutes — and it did once, under load, failing a test about staleness
    for reasons that had nothing to do with staleness. The comparison is what
    is being tested, so the comparison is what the test controls.
    """
    source = tmp_path / "sendox_api"
    source.mkdir()
    old = source / "settings.py"
    old.write_text("# written before\n")
    import os

    written = time.time() - 600
    os.utime(old, (written, written))
    monkeypatch.setattr(freshness, "STARTED", written + 1)

    assert freshness.check(source).stale is False


def test_build_artefacts_do_not_count_as_source(tmp_path: Path) -> None:
    """`__pycache__` is rewritten constantly and says nothing about whether
    the process is behind. Counting it would mark everything stale forever."""
    source = tmp_path / "sendox_api"
    (source / "__pycache__").mkdir(parents=True)
    noise = source / "__pycache__" / "thing.cpython-313.py"
    noise.write_text("# compiled\n")
    import os

    future = time.time() + 60
    os.utime(noise, (future, future))

    assert freshness.check(source).stale is False


def test_an_empty_tree_is_not_reported_as_stale(tmp_path: Path) -> None:
    """Nothing to compare is not evidence of being behind."""
    source = tmp_path / "sendox_api"
    source.mkdir()
    state = freshness.check(source)
    assert state.stale is False
    assert state.newest_source_at is None


def test_the_live_endpoint_reports_it(client) -> None:  # type: ignore[no-untyped-def]
    """Reported where a probe already looks, so nobody has to know to ask."""
    body = client.get("/health/live").json()
    assert body["status"] == "ok"
    assert "stale" in body["code"]
    assert "hint" in body["code"]
