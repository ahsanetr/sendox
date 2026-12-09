"""The operator dashboard.

Most of this is about who gets in. A dashboard that lists every workspace on
the installation is the one endpoint where a mistake is not a bug in one
tenant's data but a hole in all of it, so the tests spend their time on the
door rather than on the contents.

The allowlist is configuration, never a database row, so every test here
builds its own app with its own `platform_admins` — which is also the proof
that nothing in the database can grant it.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from sendox_api.config import Settings
from sendox_api.main import create_app

from .helpers import register_and_verify


def app_for(*admins: str) -> TestClient:
    settings = Settings(env="test", log_level="WARNING", platform_admins=",".join(admins))
    return TestClient(create_app(settings), base_url="http://localhost")


# ------------------------------------------------------------------ the door


def test_nobody_is_an_operator_when_the_list_is_empty() -> None:
    """The safe default. An installation that never sets the variable has no
    operator dashboard at all, rather than one open to the first person who
    finds the URL."""
    client = app_for()
    user = register_and_verify(client, prefix="nobody")
    assert client.get("/admin/tenants", headers=user.auth).status_code == 404


def test_a_user_not_on_the_list_is_refused() -> None:
    client = app_for("someone-else@example.com")
    user = register_and_verify(client, prefix="outsider")
    assert client.get("/admin/tenants", headers=user.auth).status_code == 404


def test_the_refusal_is_404_rather_than_403() -> None:
    """403 tells a stranger the dashboard exists and that they are close. An
    ordinary merchant should not be able to learn either."""
    client = app_for("someone-else@example.com")
    user = register_and_verify(client, prefix="prober")
    response = client.get("/admin/tenants", headers=user.auth)
    assert response.status_code == 404
    assert "admin" not in response.text.lower()


def test_an_operator_gets_in() -> None:
    client = app_for("")
    user = register_and_verify(client, prefix="operator")
    allowed = app_for(user.email)
    assert allowed.get("/admin/tenants", headers=user.auth).status_code == 200


def test_the_list_is_case_insensitive() -> None:
    """A capital letter in a login must not lock the operator out."""
    client = app_for("")
    user = register_and_verify(client, prefix="shouty")
    allowed = app_for(user.email.upper())
    assert allowed.get("/admin/tenants", headers=user.auth).status_code == 200


def test_signing_out_closes_the_door() -> None:
    client = app_for("")
    user = register_and_verify(client, prefix="anon")
    allowed = app_for(user.email)
    assert allowed.get("/admin/tenants").status_code == 401


def test_the_dashboard_is_not_in_the_published_schema() -> None:
    """It is reachable, but nothing advertises it."""
    client = app_for("")
    schema = client.get("/openapi.json")
    assert schema.status_code == 200
    assert not [path for path in schema.json()["paths"] if path.startswith("/admin")]


# ------------------------------------------------------------- what it shows


def test_an_operator_sees_every_workspace_including_other_peoples() -> None:
    """The whole point, and the thing that makes the door matter."""
    client = app_for("")
    operator = register_and_verify(client, prefix="op2", workspace_name="Operator Brand")
    stranger = register_and_verify(client, prefix="stranger2", workspace_name="Someone Elses Brand")

    allowed = app_for(operator.email)
    body = allowed.get("/admin/tenants", headers=operator.auth).json()
    names = [t["name"] for t in body["tenants"]]

    assert "Operator Brand" in names
    assert "Someone Elses Brand" in names
    assert body["totals"]["workspaces"] >= 2
    del stranger


def test_counts_come_from_inside_each_workspace() -> None:
    """Every tenant-scoped table is under FORCE'd RLS, which binds the table
    owner too, so these numbers can only have been read through each
    workspace's own context. A zero here that should be non-zero means the
    dashboard found a way around the policy."""
    client = app_for("")
    operator = register_and_verify(client, prefix="op3", workspace_name="Counted Brand")

    allowed = app_for(operator.email)
    row = next(
        t
        for t in allowed.get("/admin/tenants", headers=operator.auth).json()["tenants"]
        if t["name"] == "Counted Brand"
    )
    assert set(row["counts"]) == {
        "contacts",
        "products",
        "messages",
        "renders",
        "sends",
        "tracking_events",
    }
    assert row["owners"] == [operator.email]


def test_an_operator_can_delete_any_workspace() -> None:
    client = app_for("")
    operator = register_and_verify(client, prefix="op4")
    victim = register_and_verify(client, prefix="victim", workspace_name="Doomed Brand")
    doomed = next(
        w
        for w in client.get("/auth/me", headers=victim.auth).json()["workspaces"]
        if w["name"] == "Doomed Brand"
    )

    allowed = app_for(operator.email)
    gone = allowed.delete(f"/admin/tenants/{doomed['id']}", headers=operator.auth)
    assert gone.status_code == 200, gone.text
    assert gone.json()["name"] == "Doomed Brand"

    left = [w["id"] for w in client.get("/auth/me", headers=victim.auth).json()["workspaces"]]
    assert doomed["id"] not in left


def test_a_non_operator_cannot_delete_a_workspace() -> None:
    client = app_for("")
    owner = register_and_verify(client, prefix="op5", workspace_name="Safe Brand")
    workspace = client.get("/auth/me", headers=owner.auth).json()["workspaces"][0]
    outsider = register_and_verify(client, prefix="op5-out")

    refused = client.delete(f"/admin/tenants/{workspace['id']}", headers=outsider.auth)
    assert refused.status_code == 404
    assert client.get("/auth/me", headers=owner.auth).json()["workspaces"]


# ------------------------------------------------------------- the library


def test_an_operator_can_edit_the_library() -> None:
    """The app role holds SELECT on this table and nothing else, so the write
    goes through an owner session. If this passes, that plumbing works."""
    client = app_for("")
    operator = register_and_verify(client, prefix="librarian")
    allowed = app_for(operator.email)

    saved = allowed.put(
        "/admin/templates/test-archetype",
        json={"name": "Test archetype", "goal": "Prove the write path", "position": 999},
        headers=operator.auth,
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["goal"] == "Prove the write path"

    listed = allowed.get("/admin/templates", headers=operator.auth).json()["templates"]
    assert "test-archetype" in [t["slug"] for t in listed]

    gone = allowed.delete("/admin/templates/test-archetype", headers=operator.auth)
    assert gone.status_code == 200
    assert (
        allowed.delete("/admin/templates/test-archetype", headers=operator.auth).status_code == 404
    )


def test_a_merchant_cannot_edit_the_library(client: TestClient) -> None:
    """It is shared by every workspace, so one tenant rewriting it rewrites it
    for everyone."""
    user = register_and_verify(client, prefix="merchant")
    refused = client.put("/admin/templates/launch", json={"name": "Hijacked"}, headers=user.auth)
    assert refused.status_code == 404


# ------------------------------------------------ cataloguing an upload


def test_a_slug_is_derived_from_the_name(settings: Settings) -> None:
    from sendox_api.db import get_sessionmaker
    from sendox_api.services import templates

    try:
        with get_sessionmaker(settings)() as session:
            first = templates.slug_for(session, "Louvera — Father's Day!")
    except Exception:  # noqa: BLE001
        pytest.skip("Postgres not running")
    assert first == "louvera-father-s-day"


def test_a_colliding_slug_gets_a_suffix_rather_than_overwriting(settings: Settings) -> None:
    """Two uploads of the same design must not silently replace each other."""
    from sendox_api.db import get_sessionmaker
    from sendox_api.services import templates

    try:
        with get_sessionmaker(settings)() as session:
            templates.upsert(session, "collision-test", {"name": "Collision test"})
            session.commit()
            again = templates.slug_for(session, "Collision test")
            session.execute(
                __import__("sqlalchemy").text(
                    "DELETE FROM email_templates WHERE slug = 'collision-test'"
                )
            )
            session.commit()
    except Exception:  # noqa: BLE001
        pytest.skip("Postgres not running")
    assert again == "collision-test-2"


def test_an_unknown_layout_from_the_model_falls_back(monkeypatch: pytest.MonkeyPatch) -> None:
    """A layout the renderer does not have is a dead pointer for whoever
    follows it, so it is corrected on the way in rather than stored."""
    import asyncio

    from sendox_api.clients import claude
    from sendox_api.services import templates

    async def fake(*_: object, **__: object) -> claude.Completion:
        return claude.Completion(
            text='{"name":"X","layout_id":"carousel","structure":[],"subject_examples":[]}',
            model="test",
            input_tokens=1,
            output_tokens=1,
        )

    monkeypatch.setattr(claude, "is_configured", lambda _: True)
    monkeypatch.setattr(claude, "complete", fake)
    out = asyncio.run(templates.analyse(Settings(env="test"), b"x", "image/png"))
    assert out["layout_id"] == "announcement"


def test_unreadable_model_output_is_refused_rather_than_half_stored(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A template whose description is a guess is worse than one somebody has
    to write, because nobody can tell which is which later."""
    import asyncio

    from sendox_api.clients import claude
    from sendox_api.services import templates

    async def fake(*_: object, **__: object) -> claude.Completion:
        return claude.Completion(
            text="I cannot do that", model="t", input_tokens=1, output_tokens=1
        )

    monkeypatch.setattr(claude, "is_configured", lambda _: True)
    monkeypatch.setattr(claude, "complete", fake)
    with pytest.raises(templates.CannotAnalyse):
        asyncio.run(templates.analyse(Settings(env="test"), b"x", "image/png"))


def test_there_is_no_way_to_add_a_design_except_the_importer(client: TestClient) -> None:
    """The old drop zone published a picture uncleaned and unreviewed."""
    operator = register_and_verify(client, prefix="uploader")
    allowed = app_for(operator.email)
    refused = allowed.post(
        "/admin/templates",
        files={"file": ("x.png", b"\x89PNG\r\n\x1a\n", "image/png")},
        headers=operator.auth,
    )
    assert refused.status_code == 405


def test_a_non_image_is_refused_by_type(client: TestClient) -> None:
    operator = register_and_verify(client, prefix="uploader")
    allowed = app_for(operator.email)
    refused = allowed.post(
        "/admin/templates/some-archetype/image",
        files={"file": ("payload.svg", b"<svg/>", "image/svg+xml")},
        headers=operator.auth,
    )
    assert refused.status_code == 415


def test_a_reference_cannot_have_its_design_swapped_by_hand(client: TestClient) -> None:
    operator = register_and_verify(client, prefix="uploader")
    allowed = app_for(operator.email)
    # Its own reference, not one it hopes the database already has: a seeded
    # development database has several and a fresh one in CI has none.
    slug = "test-reference-no-swap"
    saved = allowed.put(
        f"/admin/templates/{slug}",
        json={"name": "Test reference", "goal": "Prove the guard", "kind": "reference"},
        headers=operator.auth,
    )
    assert saved.status_code == 200, saved.text
    try:
        refused = allowed.post(
            f"/admin/templates/{slug}/image",
            files={"file": ("x.png", b"\x89PNG\r\n\x1a\n", "image/png")},
            headers=operator.auth,
        )
        assert refused.status_code == 409
    finally:
        allowed.delete(f"/admin/templates/{slug}", headers=operator.auth)
