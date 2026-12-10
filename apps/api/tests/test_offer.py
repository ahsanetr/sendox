"""The one question asked before a sale email is written.

Nine of eleven emails in the December evaluation were blocked, and
twenty-seven of the thirty-nine blockers were one sentence: the email states
a discount nothing can back up. The brief said *an email for the sale on
Duvet Covers*, the catalogue had no `compare_at_price` because the sale ran
on a discount code, and the copywriter supplied a figure of its own.

So: ask, once, before anything is written — and only when there is genuinely
nothing to go on. A question that fires on a newsletter is worse than no
question, because it trains the merchant to dismiss it.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from sendox_api.config import Settings
from sendox_api.services import offer

# ------------------------------------------------------------ the detection


@pytest.mark.parametrize(
    "brief",
    [
        "An email for the sale on Duvet Covers",
        "Clearance on last season's bedding",
        "A promo for new customers",
        "Salg på dynetrekk",
        "Spar på sengetøy denne uken",
        "Our best deal of the year",
    ],
)
def test_a_brief_that_promises_money_off_is_recognised(brief: str) -> None:
    assert offer.mentions_a_sale(brief)


@pytest.mark.parametrize(
    "brief",
    [
        "A newsletter about the cold snap",
        "A note introducing our new coffee blend",
        "An email offering styling advice",
    ],
)
def test_a_brief_with_no_offer_in_it_is_left_alone(brief: str) -> None:
    """ "Coffee" contains "off" and "offering" contains "offer"; a word list
    without boundaries asks the coffee newsletter what its discount is."""
    assert not offer.mentions_a_sale(brief)


def test_a_brief_that_rules_a_discount_out_is_not_asking_for_one() -> None:
    """The evaluation's own newsletter brief mentions a discount only to
    exclude it, and was read as a sale."""
    assert not offer.mentions_a_sale("A newsletter with no offer and no discount")
    assert not offer.mentions_a_sale("Et nyhetsbrev uten rabatt")


@pytest.mark.parametrize(
    "brief",
    [
        "20% off everything",
        "Save 200 kr on bundles",
        "Spar 150 NOK",
        "£15 off your first order",
        "Take %30 off",
    ],
)
def test_a_brief_that_says_how_much_needs_no_question(brief: str) -> None:
    assert offer.states_a_figure(brief)


def test_a_number_in_a_product_name_is_not_an_offer() -> None:
    """ "the sale on Shadow Palette 2" names a product, not a reduction."""
    assert not offer.states_a_figure("A sale email for Shadow Palette 2")


def test_an_answer_becomes_part_of_the_brief() -> None:
    """Which is what makes it quotable: the claim checker treats the
    merchant's own brief as a source for the claims it cannot check."""
    folded = offer.with_answer("An email for the sale on Duvet Covers", "25%")

    assert folded == "An email for the sale on Duvet Covers. The discount is 25%."


def test_an_empty_answer_leaves_the_brief_as_it_was() -> None:
    assert offer.with_answer("A sale email", "  ") == "A sale email"


# ---------------------------------------------------------------- the route


@pytest.fixture
def written(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Capture the brief the copywriter is handed, without calling a model."""
    seen: list[str] = []

    from sendox_api.clients import claude
    from sendox_api.routers import messages as route

    monkeypatch.setattr(claude, "is_configured", lambda settings: True)
    monkeypatch.setattr(route.claude, "is_configured", lambda settings: True)

    async def fake_write(
        settings: Settings, session: Session, tenant_id: Any, brief: Any, **kwargs: Any
    ) -> Any:
        seen.append(brief.goal)
        raise RuntimeError("stop here: the brief is what this test is about")

    monkeypatch.setattr(route.copywriter, "open_draft", fake_write)
    return seen


def _workspace(client: TestClient, prefix: str) -> tuple[str, dict[str, str]]:
    from tests.helpers import first_workspace, register_and_verify

    owner = register_and_verify(client, prefix=prefix, workspace_name="Northwind")
    return first_workspace(client, owner)["id"], owner.auth


def test_a_sale_brief_with_no_figure_is_asked_before_anything_is_written(
    client: TestClient, written: list[str]
) -> None:
    """An empty catalogue cannot back a reduction, so this is the case."""
    workspace, auth = _workspace(client, "askme")

    answer = client.post(
        f"/workspaces/{workspace}/messages",
        json={"goal": "An email for the sale on Duvet Covers"},
        headers=auth,
    )

    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["status"] == "question"
    assert body["question"]["field"] == "discount"
    assert body["question"]["ask"] == "What's the discount?"
    # And nothing was written: the point is to ask first, not to ask after
    # paying for a draft that states a number nobody can honour.
    assert written == []


def test_the_answer_is_folded_into_the_brief_the_copywriter_is_given(
    client: TestClient, written: list[str]
) -> None:
    workspace, auth = _workspace(client, "answered")

    client.post(
        f"/workspaces/{workspace}/messages",
        json={"goal": "An email for the sale on Duvet Covers", "discount": "25% with code JUL"},
        headers=auth,
    )

    assert written == ["An email for the sale on Duvet Covers. The discount is 25% with code JUL."]


def test_a_merchant_who_names_no_figure_still_gets_their_email(
    client: TestClient, written: list[str]
) -> None:
    """The second honest way out: the sale is on, no number is claimed."""
    workspace, auth = _workspace(client, "nofigure")

    client.post(
        f"/workspaces/{workspace}/messages",
        json={"goal": "An email for the sale on Duvet Covers", "without_figures": True},
        headers=auth,
    )

    # And the copywriter is told so in the brief, not merely left unasked:
    # "write a sale email" with no figure available is the exact prompt that
    # produced twenty-seven invented discounts.
    assert len(written) == 1
    assert written[0].startswith("An email for the sale on Duvet Covers.")
    assert "do not state any percentage" in written[0]


def test_a_brief_that_is_not_a_sale_is_never_interrupted(
    client: TestClient, written: list[str]
) -> None:
    workspace, auth = _workspace(client, "plain")

    client.post(
        f"/workspaces/{workspace}/messages",
        json={"goal": "A newsletter about the cold snap"},
        headers=auth,
    )

    assert written == ["A newsletter about the cold snap"]


def test_a_brief_that_already_states_the_discount_is_never_interrupted(
    client: TestClient, written: list[str]
) -> None:
    workspace, auth = _workspace(client, "stated")

    client.post(
        f"/workspaces/{workspace}/messages",
        json={"goal": "An email for 20% off Duvet Covers"},
        headers=auth,
    )

    assert written == ["An email for 20% off Duvet Covers"]


def test_the_queue_is_asked_the_same_question_as_the_button(
    client: TestClient, written: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A guard on the synchronous path only is a guard the queue walks
    around, and the queue is where the long jobs go."""
    sent: list[tuple[Any, ...]] = []
    from sendox_api.tasks import write_message as task

    monkeypatch.setattr(task, "delay", lambda *args: sent.append(args))
    workspace, auth = _workspace(client, "queued")

    answer = client.post(
        f"/workspaces/{workspace}/messages",
        json={"goal": "An email for the sale on Duvet Covers", "queue": True},
        headers=auth,
    )

    assert answer.json()["status"] == "question"
    assert sent == []


def test_a_catalogue_that_can_back_a_reduction_is_not_asked(
    client: TestClient, written: list[str], settings: Settings
) -> None:
    """The question exists because a discount-code sale leaves no trace in
    the catalogue. A shop with a former price on the shelf needs no telling —
    the claim checker can read the reduction off the product itself."""
    import uuid as _uuid

    from sendox_api.db import tenant_session
    from sendox_api.models import Product

    workspace, auth = _workspace(client, "marked")
    tenant_id = _uuid.UUID(workspace)

    with tenant_session(settings, tenant_id, None) as session:
        session.add(
            Product(
                tenant_id=tenant_id,
                shopify_product_id="duvet-1",
                title="Duvet Cover - Sand",
                price=499.0,
                compare_at_price=699.0,
                on_sale=True,
                variants=[],
                options={},
            )
        )
        session.commit()

    # A fresh session, because `SET LOCAL ROLE` and the tenant `set_config`
    # are transaction-local: after that commit the first session can no
    # longer see its own row, which is the isolation working.
    with tenant_session(settings, tenant_id, None) as session:
        assert offer.catalogue_backs_a_discount(session) is True

    client.post(
        f"/workspaces/{workspace}/messages",
        json={"goal": "An email for the sale on Duvet Covers"},
        headers=auth,
    )

    assert written == ["An email for the sale on Duvet Covers"]
