"""The two answers to "please confirm": it is true, or take it out."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from sendox_api.config import Settings
from sendox_api.db import tenant_session
from sendox_api.models import Message
from sendox_api.services import claim_check, validation


@pytest.fixture
def no_model(monkeypatch: pytest.MonkeyPatch) -> None:
    """The shape-based layer is what these claims are found by; no model needed."""

    async def nothing(*_: Any, **__: Any) -> tuple[list[Any], None, str]:
        return [], None, ""

    monkeypatch.setattr(claim_check, "extract", nothing)


def _draft(client: TestClient, settings: Settings, prefix: str) -> tuple[str, str, dict[str, str]]:
    from tests.helpers import first_workspace, register_and_verify

    owner = register_and_verify(client, prefix=prefix, workspace_name="Northwind")
    workspace = first_workspace(client, owner)["id"]
    with tenant_session(settings, uuid.UUID(workspace)) as session:
        message = Message(
            tenant_id=uuid.UUID(workspace),
            goal="An email about the new colours",
            subject_variants=["New colours are here"],
            body={
                "hook": "New colours are here.",
                "value": "Everything is 20% off this week. The range is wider than ever.",
            },
        )
        session.add(message)
        session.flush()
        made = str(message.id)
    return workspace, made, owner.auth


def test_an_unstated_discount_asks_and_confirming_it_answers(
    client: TestClient, settings: Settings, no_model: None
) -> None:
    workspace, message, auth = _draft(client, settings, "confirmer")
    base = f"/workspaces/{workspace}/messages/{message}"

    first = client.post(f"{base}/validation", headers=auth).json()
    asked = [f for f in first["findings"] if f["severity"] == "confirm"]
    assert first["verdict"] == "confirm" and not first["approvable"]
    assert [f["quote"] for f in asked] == ["20% off"]

    # Approving past a question is refused, and says what to do instead.
    refused = client.post(f"{base}/approve", json={"note": ""}, headers=auth)
    assert refused.status_code == 409
    assert "confirm or remove" in refused.json()["detail"]

    after = client.post(f"{base}/claims/confirm", json={"quote": "20% off"}, headers=auth)
    assert after.status_code == 200, after.text
    assert not [f for f in after.json()["findings"] if f["severity"] == "confirm"]
    assert after.json()["approvable"]


def test_removing_a_claim_takes_its_sentence_out_of_the_draft(
    client: TestClient, settings: Settings, no_model: None
) -> None:
    workspace, message, auth = _draft(client, settings, "remover")
    base = f"/workspaces/{workspace}/messages/{message}"

    after = client.post(f"{base}/claims/remove", json={"quote": "20% off"}, headers=auth)
    assert after.status_code == 200, after.text
    assert not [f for f in after.json()["findings"] if f["severity"] == "confirm"]

    with tenant_session(settings, uuid.UUID(workspace)) as session:
        row = session.get(Message, uuid.UUID(message))
        assert row is not None
        assert row.body["value"] == "The range is wider than ever."
        assert validation.parts_of(row).everything.count("20%") == 0
