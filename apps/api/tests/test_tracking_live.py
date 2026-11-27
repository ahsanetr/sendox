"""An open and a click, through the real endpoints, into the real database.

The phase's exit criterion is "open and click on a real email land in the DB",
and nothing short of this proves it: the pixel is fetched by an anonymous
request, the row it writes is written under FORCE'd row-level security, and
the tenant context that makes that write legal comes from the signed token and
nowhere else. A unit test with a fake session cannot tell you whether the
policy accepts the insert.

It also pins the isolation claim: a token for one workspace, replayed against
the endpoints, must not write or read anything in another.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator

import pytest
import sqlalchemy
from fastapi.testclient import TestClient
from sqlalchemy import text

from sendox_api.config import Settings
from sendox_api.db import global_session, tenant_session
from sendox_api.models import (
    EmailRender,
    EventKind,
    Message,
    MessageChannel,
    MessageStatus,
    RunStatus,
    Send,
    SendRun,
    SendStatus,
    Tenant,
    TrackingEvent,
)
from sendox_api.services import tracking

GMAIL_PROXY = "Mozilla/5.0 (via ggpht.com GoogleImageProxy)"
IPHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 17_1 like Mac OS X) AppleWebKit/605.1.15"

HTML = """<html><body>
  <h1>The first cold snap is here</h1>
  <a href="https://northpeak.example.com/jackets">Shop the jackets</a>
  <a href="https://northpeak.example.com/boots">See the boots</a>
  <a href="{unsubscribe_url}">Unsubscribe</a>
</body></html>"""


class Fixture:
    def __init__(self, tenant_id: uuid.UUID, run_id: uuid.UUID, send_ids: list[uuid.UUID]) -> None:
        self.tenant_id = tenant_id
        self.run_id = run_id
        self.send_ids = send_ids


@pytest.fixture
def campaign(settings: Settings) -> Iterator[Fixture]:
    """A workspace with one sent run of two recipients.

    Built directly rather than through the API because the API path needs an
    approved message, a verified domain and a live SES; all of that is covered
    in the M16 tests and none of it is what this file is about.
    """
    try:
        with global_session(settings) as session:
            tenant = Tenant(
                name=f"Tracking Test {uuid.uuid4().hex[:8]}", slug=uuid.uuid4().hex[:20]
            )
            session.add(tenant)
            session.flush()
            tenant_id = tenant.id
    except sqlalchemy.exc.SQLAlchemyError:
        pytest.skip("no database")

    with tenant_session(settings, tenant_id) as session:
        message = Message(
            tenant_id=tenant_id,
            channel=MessageChannel.EMAIL,
            status=MessageStatus.APPROVED,
            subject_variants=["The first cold snap is here"],
        )
        session.add(message)
        session.flush()

        render = EmailRender(
            tenant_id=tenant_id,
            message_id=message.id,
            layout_id="announcement",
            html=HTML,
            text="The first cold snap is here\n",
        )
        session.add(render)
        session.flush()

        run = SendRun(
            tenant_id=tenant_id,
            message_id=message.id,
            render_id=render.id,
            sender="Northpeak <no-reply@northpeak.example.com>",
            subject=message.subject_variants[0],
            status=RunStatus.SENT,
            total=2,
            sent_count=2,
        )
        session.add(run)
        session.flush()

        sends = [
            Send(
                tenant_id=tenant_id,
                run_id=run.id,
                email=f"reader-{index}@example.com",
                status=SendStatus.SENT,
            )
            for index in range(2)
        ]
        session.add_all(sends)
        session.flush()

        tracking.ensure_links(session, render)
        fixture = Fixture(tenant_id, run.id, [send.id for send in sends])

    yield fixture

    # Cascades through runs, sends, links and events.
    with global_session(settings) as session:
        session.execute(text("DELETE FROM tenants WHERE id = :id"), {"id": str(fixture.tenant_id)})


def _token(settings: Settings, campaign: Fixture, index: int = 0) -> str:
    return tracking.sign(settings, campaign.tenant_id, campaign.send_ids[index])


def _events(settings: Settings, campaign: Fixture) -> list[TrackingEvent]:
    with tenant_session(settings, campaign.tenant_id) as session:
        return list(
            session.scalars(
                sqlalchemy.select(TrackingEvent).order_by(TrackingEvent.created_at)
            ).all()
        )


# ----------------------------------------------------------------- the links


def test_the_links_in_the_render_were_catalogued(settings: Settings, campaign: Fixture) -> None:
    with tenant_session(settings, campaign.tenant_id) as session:
        links = list(session.scalars(sqlalchemy.select(tracking.TrackedLink)))
    urls = {link.url for link in links}
    assert urls == {
        "https://northpeak.example.com/jackets",
        "https://northpeak.example.com/boots",
    }, "the unsubscribe link must not be catalogued"


def test_cataloguing_the_same_render_twice_reuses_the_positions(
    settings: Settings, campaign: Fixture
) -> None:
    """A click URL in an email sent last month must still resolve today."""
    with tenant_session(settings, campaign.tenant_id) as session:
        render = session.scalars(sqlalchemy.select(EmailRender)).one()
        first = [(link.position, link.url) for link in tracking.ensure_links(session, render)]
        second = [(link.position, link.url) for link in tracking.ensure_links(session, render)]
    assert first == second


# ------------------------------------------------------------------ an open


def test_an_open_lands_in_the_database(
    client: TestClient, settings: Settings, campaign: Fixture
) -> None:
    response = client.get(
        f"/t/o/{_token(settings, campaign)}.gif",
        headers={"User-Agent": IPHONE, "X-Forwarded-For": "203.0.113.47"},
    )
    assert response.status_code == 200

    events = _events(settings, campaign)
    assert len(events) == 1
    event = events[0]
    assert event.kind is EventKind.OPEN
    assert event.send_id == campaign.send_ids[0]
    assert event.machine is False
    assert event.client_network == "203.0.113.0/24"
    assert "203.0.113.47" not in event.client_network


def test_a_proxy_prefetch_is_recorded_as_a_machine(
    client: TestClient, settings: Settings, campaign: Fixture
) -> None:
    """Recorded, because it is evidence the mail arrived. Flagged, because it
    is not evidence a person read it."""
    client.get(f"/t/o/{_token(settings, campaign)}.gif", headers={"User-Agent": GMAIL_PROXY})
    assert _events(settings, campaign)[0].machine is True


def test_two_opens_from_one_recipient_are_two_events_and_one_person(
    client: TestClient, settings: Settings, campaign: Fixture
) -> None:
    token = _token(settings, campaign)
    for _ in range(3):
        client.get(f"/t/o/{token}.gif", headers={"User-Agent": IPHONE})

    assert len(_events(settings, campaign)) == 3
    with tenant_session(settings, campaign.tenant_id) as session:
        report = tracking.engagement(session, campaign.run_id)
    assert (report.opens, report.openers) == (3, 1)


# ------------------------------------------------------------------ a click


def test_a_click_redirects_to_the_stored_url_and_is_recorded(
    client: TestClient, settings: Settings, campaign: Fixture
) -> None:
    response = client.get(
        f"/t/c/{_token(settings, campaign)}/0",
        headers={"User-Agent": IPHONE},
        follow_redirects=False,
    )
    assert response.status_code == 302
    assert response.headers["location"] == "https://northpeak.example.com/jackets"
    assert "no-store" in response.headers["cache-control"]

    events = _events(settings, campaign)
    assert len(events) == 1
    assert events[0].kind is EventKind.CLICK
    assert events[0].link_id is not None


def test_each_position_resolves_to_its_own_destination(
    client: TestClient, settings: Settings, campaign: Fixture
) -> None:
    token = _token(settings, campaign)
    first = client.get(f"/t/c/{token}/0", follow_redirects=False).headers["location"]
    second = client.get(f"/t/c/{token}/1", follow_redirects=False).headers["location"]
    assert first != second
    assert {first, second} == {
        "https://northpeak.example.com/jackets",
        "https://northpeak.example.com/boots",
    }


def test_a_position_that_does_not_exist_is_a_dead_link(
    client: TestClient, settings: Settings, campaign: Fixture
) -> None:
    response = client.get(f"/t/c/{_token(settings, campaign)}/9", follow_redirects=False)
    assert response.status_code == 404
    assert "location" not in response.headers
    assert _events(settings, campaign) == []


# --------------------------------------------------------------- isolation


def test_a_token_cannot_write_into_another_workspace(
    client: TestClient, settings: Settings, campaign: Fixture
) -> None:
    """The signature authenticates the tenant, so a forged pairing fails.

    Re-signing one workspace's send id under another workspace's id produces a
    valid signature over a pairing that does not exist, and the row lookup
    then happens inside the *claimed* tenant's context — where row-level
    security makes the send invisible. Nothing is written.
    """
    stranger = uuid.uuid4()
    forged = tracking.sign(settings, stranger, campaign.send_ids[0])

    assert client.get(f"/t/o/{forged}.gif").status_code == 200
    assert client.get(f"/t/c/{forged}/0", follow_redirects=False).status_code == 404
    assert _events(settings, campaign) == []


def test_the_engagement_report_counts_only_this_run(settings: Settings, campaign: Fixture) -> None:
    with tenant_session(settings, campaign.tenant_id) as session:
        report = tracking.engagement(session, uuid.uuid4())
    assert report.delivered == 0
    assert report.openers == 0


# --------------------------------------------------------- the whole picture


def test_a_campaign_reports_people_and_machines_separately(
    client: TestClient, settings: Settings, campaign: Fixture
) -> None:
    """Two recipients. One reads it and clicks; the other's provider prefetches.

    The honest report is one opener, one clicker, one machine open — not two
    openers, which is what a system that trusted the pixel would say.
    """
    reader = _token(settings, campaign, 0)
    prefetched = _token(settings, campaign, 1)

    client.get(f"/t/o/{reader}.gif", headers={"User-Agent": IPHONE})
    client.get(f"/t/c/{reader}/0", headers={"User-Agent": IPHONE}, follow_redirects=False)
    client.get(f"/t/o/{prefetched}.gif", headers={"User-Agent": GMAIL_PROXY})

    with tenant_session(settings, campaign.tenant_id) as session:
        report = tracking.engagement(session, campaign.run_id)

    assert report.delivered == 2
    assert (report.opens, report.openers) == (1, 1)
    assert report.machine_opens == 1
    assert (report.clicks, report.clickers) == (1, 1)
    assert report.open_rate == pytest.approx(0.5)
    assert report.click_to_open == pytest.approx(1.0)

    assert [(link.label, link.people) for link in report.links] == [("Shop the jackets", 1)]


def test_the_email_a_recipient_receives_carries_their_own_token(
    settings: Settings, campaign: Fixture
) -> None:
    """The point of per-recipient rewriting: two people, two tokens, and each
    token resolves to its own send."""
    with tenant_session(settings, campaign.tenant_id) as session:
        render = session.scalars(sqlalchemy.select(EmailRender)).one()
        links = tracking.ensure_links(session, render)
        bodies = [
            tracking.personalise(
                settings,
                render.html,
                token=tracking.sign(settings, campaign.tenant_id, send_id),
                links=links,
            )
            for send_id in campaign.send_ids
        ]

    assert bodies[0] != bodies[1]
    for body, send_id in zip(bodies, campaign.send_ids, strict=True):
        assert "{unsubscribe_url}" in body, "the unsubscribe link must survive untouched"
        assert "northpeak.example.com/jackets" not in body
        token = body.split(f"{tracking.OPEN_PATH}/")[1].split(".gif")[0]
        assert tracking.verify(settings, token) == (campaign.tenant_id, send_id)
