"""The send pipeline: the guards, the rate limiter, and what happens on failure.

The guards get the most tests, because they are the only thing standing
between an unapproved draft and somebody's inbox, and because every one of
them is a rule that a later caller will be tempted to route around. A guard
inside `plan` survives a new caller; a check in the router does not.

Nothing here sends. `deliver_one` is exercised against a stub SES whose
failures are the ones SES actually produces — a throttle, a rejection, an
outage — because what matters is not that boto3 works but that a transient
failure is retried and a permanent one is not.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from sendox_api.clients import ses
from sendox_api.config import Settings
from sendox_api.models import (
    EmailRender,
    RunStatus,
    Send,
    SendRun,
    SendStatus,
)
from sendox_api.services import rate_limit, sender
from sendox_api.services.sender import CannotSend


def run_row(**overrides: Any) -> SendRun:
    base: dict[str, Any] = {
        "status": RunStatus.SENDING,
        "sender": "Northpeak <no-reply@northpeak.test>",
        "subject": "The first cold snap",
        "total": 3,
        "sent_count": 0,
        "failed_count": 0,
        "suppressed_count": 0,
        "message_id": uuid.uuid4(),
    }
    return SendRun(**(base | overrides))


def send_row(**overrides: Any) -> Send:
    base: dict[str, Any] = {
        "run_id": uuid.uuid4(),
        "email": "reader@example.test",
        "status": SendStatus.QUEUED,
        "attempts": 0,
    }
    return Send(**(base | overrides))


def render_row(**overrides: Any) -> EmailRender:
    base: dict[str, Any] = {
        "message_id": uuid.uuid4(),
        "layout_id": "announcement",
        "html": "<html>hello</html>",
        "text": "hello\n",
    }
    return EmailRender(**(base | overrides))


# --------------------------------------------------------------- the states


def test_a_run_knows_how_far_through_it_is() -> None:
    run = run_row(total=10, sent_count=4, failed_count=1, suppressed_count=2)

    assert run.done == 7
    assert run.is_running


@pytest.mark.parametrize(
    ("status", "running"),
    [
        (RunStatus.QUEUED, True),
        (RunStatus.SENDING, True),
        (RunStatus.PAUSED, False),
        (RunStatus.SENT, False),
        (RunStatus.STOPPED, False),
        (RunStatus.FAILED, False),
    ],
)
def test_only_queued_and_sending_dispatch(status: RunStatus, running: bool) -> None:
    """The worker's loop condition. A paused run that still reads as running
    keeps sending after somebody pressed the button."""
    assert run_row(status=status).is_running is running


def test_suppressed_is_terminal_but_is_not_a_failure() -> None:
    """A pipeline that counts "we correctly declined to email this person" as
    an error produces runs that look broken while behaving perfectly."""
    from sendox_api.models import TERMINAL

    assert SendStatus.SUPPRESSED in TERMINAL
    assert SendStatus.QUEUED not in TERMINAL


def test_the_statuses_ses_reports_later_are_already_declared() -> None:
    """M18 writes these from SNS. Declaring them now means `bounced` is not
    invented twice with two meanings."""
    assert {SendStatus.DELIVERED, SendStatus.BOUNCED, SendStatus.COMPLAINED} <= set(SendStatus)


# ----------------------------------------------------------- delivering one


class StubSes:
    """SES, as far as `deliver_one` can tell."""

    def __init__(self, outcome: Exception | str) -> None:
        self.outcome = outcome
        self.calls = 0

    def __call__(self, *args: Any, **kwargs: Any) -> str:
        self.calls += 1
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


def _deliver(monkeypatch: pytest.MonkeyPatch, outcome: Exception | str, **send_kwargs: Any):
    stub = StubSes(outcome)
    monkeypatch.setattr(ses, "send", stub)
    monkeypatch.setattr(sender.ses, "send", stub)
    run, send, render = run_row(), send_row(**send_kwargs), render_row()
    done = sender.deliver_one(Settings(env="test"), _NoSession(), run, send, render, None)
    return run, send, done, stub


class _NoSession:
    """`deliver_one` touches the session only through the rows it is handed."""

    def __getattr__(self, name: str) -> Any:  # pragma: no cover - defensive
        raise AssertionError(f"deliver_one should not call session.{name}")


def test_a_successful_send_records_the_ses_id(monkeypatch: pytest.MonkeyPatch) -> None:
    run, send, done, _ = _deliver(monkeypatch, "0108-abc")

    assert done
    assert send.status is SendStatus.SENT
    assert send.ses_message_id == "0108-abc"
    assert send.sent_at is not None
    assert run.sent_count == 1


def test_a_permanent_rejection_is_not_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    """Retrying a permanent error burns quota against a result that cannot
    change."""
    run, send, done, stub = _deliver(
        monkeypatch, ses.SesRejected("MessageRejected", "Email address is not verified")
    )

    assert done
    assert send.status is SendStatus.FAILED
    assert run.failed_count == 1
    assert stub.calls == 1


def test_a_transient_failure_leaves_the_row_queued(monkeypatch: pytest.MonkeyPatch) -> None:
    run, send, done, _ = _deliver(monkeypatch, ses.SesUnavailable("Throttling"))

    assert not done
    assert send.status is SendStatus.QUEUED
    assert send.attempts == 1
    assert run.failed_count == 0


def test_a_transient_failure_gives_up_after_the_attempt_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run, send, done, _ = _deliver(
        monkeypatch, ses.SesUnavailable("Throttling"), attempts=sender.MAX_ATTEMPTS - 1
    )

    assert done
    assert send.status is SendStatus.FAILED
    assert run.failed_count == 1


def test_missing_credentials_are_treated_as_transient(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A deployment that has not been finished is a thing somebody fixes in a
    minute. Failing three thousand rows permanently over it is not recoverable."""
    _, send, done, _ = _deliver(monkeypatch, ses.SesNotConfigured("no keys"))

    assert not done
    assert send.status is SendStatus.QUEUED


def test_every_attempt_is_counted(monkeypatch: pytest.MonkeyPatch) -> None:
    _, send, _, _ = _deliver(monkeypatch, ses.SesUnavailable("x"), attempts=1)

    assert send.attempts == 2


# ------------------------------------------------------------- the controls


class FakeSession:
    """Enough of a Session for the pause/resume/stop paths."""

    def __init__(self, sends: list[Send] | None = None) -> None:
        self._sends = sends or []
        self.flushed = 0

    def flush(self) -> None:
        self.flushed += 1

    def scalars(self, _statement: Any) -> list[Send]:
        return [s for s in self._sends if s.status is SendStatus.QUEUED]


def test_pausing_a_running_run_keeps_the_queue() -> None:
    run = run_row(status=RunStatus.SENDING)
    queued = [send_row(status=SendStatus.QUEUED) for _ in range(3)]
    sender.pause(FakeSession(queued), run)  # type: ignore[arg-type]

    assert run.status is RunStatus.PAUSED
    assert all(s.status is SendStatus.QUEUED for s in queued)


def test_pausing_something_that_is_not_running_is_refused() -> None:
    with pytest.raises(CannotSend, match="sent"):
        sender.pause(FakeSession(), run_row(status=RunStatus.SENT))  # type: ignore[arg-type]


def test_resuming_puts_it_back_in_the_queue() -> None:
    run = run_row(status=RunStatus.PAUSED, stop_reason="checking something")
    sender.resume(FakeSession(), run)  # type: ignore[arg-type]

    assert run.status is RunStatus.QUEUED
    assert run.stop_reason == ""


def test_resuming_something_that_was_stopped_is_refused() -> None:
    """Stop is the irreversible one. If resume worked on it, there would be no
    way to say "do not send the rest" and mean it."""
    with pytest.raises(CannotSend, match="stopped"):
        sender.resume(FakeSession(), run_row(status=RunStatus.STOPPED))  # type: ignore[arg-type]


def test_stopping_cancels_everything_still_queued() -> None:
    """A run that says `stopped` while holding rows a worker would pick up is
    a run that keeps sending after somebody pressed stop."""
    run = run_row(status=RunStatus.SENDING)
    queued = [send_row(status=SendStatus.QUEUED) for _ in range(3)]
    queued.append(send_row(status=SendStatus.SENT))
    sender.stop(FakeSession(queued), run, reason="wrong list")  # type: ignore[arg-type]

    assert run.status is RunStatus.STOPPED
    assert run.stop_reason == "wrong list"
    assert run.finished_at is not None
    assert [s.status for s in queued] == [SendStatus.CANCELLED] * 3 + [SendStatus.SENT]


def test_stopping_an_already_finished_run_is_refused() -> None:
    with pytest.raises(CannotSend, match="already"):
        sender.stop(FakeSession(), run_row(status=RunStatus.SENT))  # type: ignore[arg-type]


def test_a_stop_with_no_reason_still_records_one() -> None:
    run = run_row(status=RunStatus.SENDING)
    sender.stop(FakeSession(), run)  # type: ignore[arg-type]

    assert run.stop_reason


# ------------------------------------------------------------ rate limiting


class FakeRedis:
    """A Redis whose Lua evaluation is a Python token bucket.

    Testing against the real script needs a Redis; testing the *contract* —
    allow until the bucket empties, then report a wait — does not, and the
    script itself is exercised by the integration test below.
    """

    def __init__(self, tokens: int) -> None:
        self.tokens = tokens

    def eval(self, _script: str, _n: int, _key: str, rate: str, burst: str, _ttl: str):
        if self.tokens > 0:
            self.tokens -= 1
            return [1, 0]
        return [0, int(1000 / float(rate))]


def test_the_bucket_allows_up_to_the_burst_then_says_how_long_to_wait() -> None:
    """Returning only False makes every caller invent the same sleep, so they
    all wake together and collide again."""
    client = FakeRedis(tokens=2)
    key = rate_limit.bucket_key("tenant")

    assert rate_limit.acquire(client, key, rate=1.0, burst=2).allowed
    assert rate_limit.acquire(client, key, rate=1.0, burst=2).allowed
    refused = rate_limit.acquire(client, key, rate=1.0, burst=2)
    assert not refused.allowed
    assert refused.wait_seconds == pytest.approx(1.0)


def test_a_redis_that_is_down_lets_the_send_through() -> None:
    """Deliberate. A Redis outage silently halting every campaign is a worse
    failure than sending slightly too fast, which SES throttles and the caller
    retries."""

    class Broken:
        def eval(self, *args: Any) -> Any:
            raise ConnectionError("redis is down")

    assert rate_limit.acquire(Broken(), "k", rate=1.0, burst=1).allowed


def test_a_zero_rate_refuses_rather_than_dividing_by_it() -> None:
    assert not rate_limit.acquire(FakeRedis(5), "k", rate=0, burst=1).allowed


def test_the_bucket_is_per_tenant() -> None:
    """One brand sending to fifty thousand must not starve another brand's
    six-recipient test."""
    assert rate_limit.bucket_key("a") != rate_limit.bucket_key("b")


@pytest.mark.integration
def test_the_real_lua_bucket_refills_over_time() -> None:
    """The script itself, against a real Redis. Skipped when there is none.

    The arithmetic lives in Lua precisely so it is atomic, and a Python
    reimplementation in a test would not exercise the thing that matters.
    """
    import time

    import redis as redis_lib

    client = redis_lib.Redis.from_url("redis://localhost:6379/15")
    try:
        client.ping()
    except Exception:  # noqa: BLE001
        pytest.skip("Redis not running")

    key = f"sendox:test:bucket:{uuid.uuid4()}"
    client.delete(key)

    assert rate_limit.acquire(client, key, rate=2.0, burst=1).allowed
    refused = rate_limit.acquire(client, key, rate=2.0, burst=1)
    assert not refused.allowed
    assert 0 < refused.wait_ms <= 500

    time.sleep(refused.wait_seconds + 0.05)
    assert rate_limit.acquire(client, key, rate=2.0, burst=1).allowed
    client.delete(key)
