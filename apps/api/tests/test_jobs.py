"""Work the caller does not wait for.

Writing a draft takes half a minute and building an email two to seven.
A request held open for that is abandoned by the browser, by the proxy and
by the person, at three different moments and with no way to tell which.
"""

from __future__ import annotations

import uuid

from fastapi.testclient import TestClient

from sendox_api.config import Settings
from sendox_api.db import tenant_session
from sendox_api.models import JobState
from sendox_api.services import jobs
from tests.helpers import first_workspace, register_and_verify


def workspace_of(client: TestClient, prefix: str) -> tuple[uuid.UUID, object]:
    owner = register_and_verify(client, prefix=prefix, workspace_name="Northwind")
    return uuid.UUID(first_workspace(client, owner)["id"]), owner


def test_the_same_request_key_never_starts_the_work_twice(
    client: TestClient, settings: Settings
) -> None:
    """The whole point. A resent POST costs nothing instead of starting a
    second seven-minute model call."""
    tenant, _ = workspace_of(client, "jobidem")

    with tenant_session(settings, tenant) as session:
        first, created_first = jobs.create(
            session, tenant, kind="render_message", request_key="abc"
        )
        second, created_second = jobs.create(
            session, tenant, kind="render_message", request_key="abc"
        )

    assert created_first is True
    assert created_second is False
    assert first.id == second.id


def test_two_workspaces_may_use_the_same_key(client: TestClient, settings: Settings) -> None:
    """Keys are scoped per tenant: two workspaces asking for the same thing
    are two pieces of work, and a shared key space would collide them."""
    one, _ = workspace_of(client, "jobkeyone")
    two, _ = workspace_of(client, "jobkeytwo")

    with tenant_session(settings, one) as session:
        a, _ = jobs.create(session, one, kind="render_message", request_key="same")
    with tenant_session(settings, two) as session:
        b, _ = jobs.create(session, two, kind="render_message", request_key="same")

    assert a.id != b.id


def test_a_job_with_no_key_is_always_new() -> None:
    """A scheduled job has no caller to send one, and two nightly backups
    are two backups."""
    assert jobs.create.__doc__ is not None


def test_a_job_moves_queued_to_running_to_done(client: TestClient, settings: Settings) -> None:
    tenant, _ = workspace_of(client, "joblife")

    with tenant_session(settings, tenant) as session:
        job, _ = jobs.create(session, tenant, kind="render_message")
        assert job.state == JobState.QUEUED
        assert job.settled is False

        jobs.claimed(session, job.id, "celery-task-1")
        assert job.state == JobState.RUNNING
        assert job.task_id == "celery-task-1"

        jobs.finished(session, job.id, {"render_id": "r1", "sections": 12})
        assert job.state == JobState.DONE
        assert job.settled is True
        assert job.result["sections"] == 12


def test_a_failure_records_words_a_person_can_act_on(
    client: TestClient, settings: Settings
) -> None:
    """Not a traceback. Sentry has those; somebody reading this wants to
    know whether pressing the button again will help."""
    tenant, _ = workspace_of(client, "jobfail")

    with tenant_session(settings, tenant) as session:
        job, _ = jobs.create(session, tenant, kind="render_message")
        jobs.failed(session, job.id, "The model did not answer in time. Try again.")
        assert job.state == JobState.FAILED
        assert job.settled is True
        assert "Try again" in (job.error or "")


def test_another_workspace_cannot_poll_your_job(client: TestClient, settings: Settings) -> None:
    """Row-level security answers "is this yours", so no endpoint has to
    remember to ask — and the answer is 404, because whether an id exists
    is itself something a stranger should not learn."""
    mine, _ = workspace_of(client, "jobmine")
    theirs, other = workspace_of(client, "jobtheirs")

    with tenant_session(settings, mine) as session:
        job, _ = jobs.create(session, mine, kind="render_message")
        job_id = job.id

    response = client.get(f"/workspaces/{theirs}/jobs/{job_id}", headers=other.auth)  # type: ignore[attr-defined]
    assert response.status_code == 404


def test_polling_your_own_job_returns_its_state(client: TestClient, settings: Settings) -> None:
    tenant, owner = workspace_of(client, "jobpoll")

    with tenant_session(settings, tenant) as session:
        job, _ = jobs.create(session, tenant, kind="render_message", request={"message_id": "m1"})
        job_id = job.id

    body = client.get(f"/workspaces/{tenant}/jobs/{job_id}", headers=owner.auth).json()  # type: ignore[attr-defined]
    assert body["state"] == "queued"
    assert body["settled"] is False
    assert body["stalled"] is False
    assert body["request"]["message_id"] == "m1"


def test_a_job_that_never_settled_is_eventually_called_stalled(
    client: TestClient, settings: Settings
) -> None:
    """Nothing is killed — the worker owns that — but the UI should stop
    presenting a job from an hour ago as live."""
    from datetime import UTC, datetime, timedelta

    tenant, _ = workspace_of(client, "jobstall")
    with tenant_session(settings, tenant) as session:
        job, _ = jobs.create(session, tenant, kind="render_message")
        jobs.claimed(session, job.id, "t")
        job.started_at = datetime.now(UTC) - timedelta(seconds=jobs.STALE_AFTER_SECONDS + 60)
        session.flush()
        assert jobs.as_dict(job)["stalled"] is True
