"""Workspaces, roles, invitations and isolation (scope M1 FE-4/5/7).

The questions these answer are the ones a multi-tenant SaaS gets wrong quietly:
can a non-member reach a workspace, can a viewer act like an admin, can a
workspace lose its last owner, and does deleting an account take someone else's
data with it.
"""

import pytest
import sqlalchemy
from fastapi.testclient import TestClient

from sendox_api.config import Settings
from sendox_api.db import get_sessionmaker
from tests.helpers import delete_account, first_workspace, register_and_verify, unique_email

pytestmark = pytest.mark.integration


def _database_up(settings: Settings) -> bool:
    try:
        with get_sessionmaker(settings)() as session:
            session.execute(sqlalchemy.text("SELECT 1"))
        return True
    except sqlalchemy.exc.SQLAlchemyError:
        return False


@pytest.fixture(autouse=True)
def _needs_database(settings: Settings) -> None:
    if not _database_up(settings):
        pytest.skip("Postgres not running — start it with `make up` or `make up-native`")


def _invite(client: TestClient, owner, workspace_id: str, email: str, role: str) -> str:
    """Invite someone and return the token the email would have carried."""
    response = client.post(
        f"/workspaces/{workspace_id}/invitations",
        json={"email": email, "role": role},
        headers=owner.auth,
    )
    assert response.status_code == 201, response.text
    token: str = response.json()["dev_invitation_token"]
    return token


def test_the_creator_of_a_workspace_is_its_owner(client: TestClient) -> None:
    account = register_and_verify(client, prefix="owner", workspace_name="Northwind Supply")

    workspace = first_workspace(client, account)

    assert workspace["name"] == "Northwind Supply"
    # Only the prefix is asserted: a workspace of this name may already exist in
    # the shared development database, in which case the slug gains a suffix.
    # Uniqueness itself is covered by test_slugs_stay_unique_across_workspaces.
    assert workspace["slug"].startswith("northwind-supply")
    assert workspace["role"] == "owner"
    delete_account(client, account)


def test_slugs_stay_unique_across_workspaces_of_the_same_name(client: TestClient) -> None:
    first = register_and_verify(client, prefix="a", workspace_name="Duplicate Name")
    second = register_and_verify(client, prefix="b", workspace_name="Duplicate Name")

    slugs = {
        first_workspace(client, first)["slug"],
        first_workspace(client, second)["slug"],
    }

    assert len(slugs) == 2
    delete_account(client, first)
    delete_account(client, second)


def test_a_non_member_cannot_see_that_a_workspace_exists(client: TestClient) -> None:
    """404 rather than 403: existence itself should not leak."""
    owner = register_and_verify(client, prefix="owner", workspace_name="Private Brand")
    outsider = register_and_verify(client, prefix="outsider")
    workspace_id = first_workspace(client, owner)["id"]

    response = client.get(f"/workspaces/{workspace_id}", headers=outsider.auth)

    assert response.status_code == 404
    delete_account(client, owner)
    delete_account(client, outsider)


def test_each_account_lists_only_its_own_workspaces(client: TestClient) -> None:
    first = register_and_verify(client, prefix="first", workspace_name="First Brand")
    second = register_and_verify(client, prefix="second", workspace_name="Second Brand")

    names = {w["name"] for w in client.get("/auth/me", headers=first.auth).json()["workspaces"]}

    assert names == {"First Brand"}
    delete_account(client, first)
    delete_account(client, second)


def test_an_invitation_grants_access_only_after_it_is_accepted(client: TestClient) -> None:
    owner = register_and_verify(client, prefix="owner", workspace_name="Northwind")
    invitee = register_and_verify(client, prefix="invitee")
    workspace_id = first_workspace(client, owner)["id"]
    token = _invite(client, owner, workspace_id, invitee.email, "viewer")

    before = client.get(f"/workspaces/{workspace_id}", headers=invitee.auth)
    accepted = client.post("/invitations/accept", json={"token": token}, headers=invitee.auth)
    after = client.get(f"/workspaces/{workspace_id}", headers=invitee.auth)

    assert before.status_code == 404
    assert accepted.status_code == 200
    assert after.status_code == 200
    assert after.json()["role"] == "viewer"
    delete_account(client, invitee)
    delete_account(client, owner)


def test_an_invitation_cannot_be_redeemed_by_someone_else(client: TestClient) -> None:
    """A leaked link must not work for whoever finds it."""
    owner = register_and_verify(client, prefix="owner", workspace_name="Northwind")
    invitee = register_and_verify(client, prefix="invitee")
    bystander = register_and_verify(client, prefix="bystander")
    workspace_id = first_workspace(client, owner)["id"]
    token = _invite(client, owner, workspace_id, invitee.email, "editor")

    response = client.post("/invitations/accept", json={"token": token}, headers=bystander.auth)

    assert response.status_code == 403
    assert invitee.email in response.json()["detail"]
    for account in (bystander, invitee, owner):
        delete_account(client, account)


def test_an_invitation_preview_needs_no_account(client: TestClient) -> None:
    owner = register_and_verify(client, prefix="owner", workspace_name="Northwind")
    workspace_id = first_workspace(client, owner)["id"]
    token = _invite(client, owner, workspace_id, "newcomer@example.com", "editor")

    response = client.post("/invitations/preview", json={"token": token})

    assert response.status_code == 200
    assert response.json()["workspace"] == "Northwind"
    assert response.json()["role"] == "editor"
    delete_account(client, owner)


def test_an_invitation_token_works_only_once(client: TestClient) -> None:
    owner = register_and_verify(client, prefix="owner", workspace_name="Northwind")
    invitee = register_and_verify(client, prefix="invitee")
    workspace_id = first_workspace(client, owner)["id"]
    token = _invite(client, owner, workspace_id, invitee.email, "viewer")
    client.post("/invitations/accept", json={"token": token}, headers=invitee.auth)

    replayed = client.post("/invitations/accept", json={"token": token}, headers=invitee.auth)

    assert replayed.status_code == 400
    delete_account(client, invitee)
    delete_account(client, owner)


@pytest.mark.parametrize(
    ("method", "path", "payload"),
    [
        ("patch", "", {"name": "Renamed"}),
        ("post", "/invitations", {"email": "someone@example.com", "role": "viewer"}),
        ("get", "/audit", None),
    ],
)
def test_a_viewer_cannot_perform_privileged_actions(
    client: TestClient, method: str, path: str, payload: dict[str, str] | None
) -> None:
    owner = register_and_verify(client, prefix="owner", workspace_name="Northwind")
    viewer = register_and_verify(client, prefix="viewer")
    workspace_id = first_workspace(client, owner)["id"]
    token = _invite(client, owner, workspace_id, viewer.email, "viewer")
    client.post("/invitations/accept", json={"token": token}, headers=viewer.auth)

    request = getattr(client, method)
    url = f"/workspaces/{workspace_id}{path}"
    response = (
        request(url, json=payload, headers=viewer.auth)
        if payload
        else request(url, headers=viewer.auth)
    )

    assert response.status_code == 403
    assert "viewer" in response.json()["detail"]
    delete_account(client, viewer)
    delete_account(client, owner)


def test_an_admin_cannot_promote_anyone_to_owner(client: TestClient) -> None:
    """Ownership is the one role an admin must not be able to hand out."""
    owner = register_and_verify(client, prefix="owner", workspace_name="Northwind")
    admin = register_and_verify(client, prefix="admin")
    workspace_id = first_workspace(client, owner)["id"]
    token = _invite(client, owner, workspace_id, admin.email, "admin")
    client.post("/invitations/accept", json={"token": token}, headers=admin.auth)

    response = client.patch(
        f"/workspaces/{workspace_id}/members/{admin.user_id}",
        json={"role": "owner"},
        headers=admin.auth,
    )

    assert response.status_code == 403
    delete_account(client, admin)
    delete_account(client, owner)


def test_a_workspace_cannot_lose_its_last_owner(client: TestClient) -> None:
    owner = register_and_verify(client, prefix="owner", workspace_name="Northwind")
    workspace_id = first_workspace(client, owner)["id"]

    demoted = client.patch(
        f"/workspaces/{workspace_id}/members/{owner.user_id}",
        json={"role": "admin"},
        headers=owner.auth,
    )
    removed = client.delete(
        f"/workspaces/{workspace_id}/members/{owner.user_id}", headers=owner.auth
    )

    assert demoted.status_code == 409
    assert removed.status_code == 409
    delete_account(client, owner)


def test_an_owner_can_update_settings_and_it_is_audited(client: TestClient) -> None:
    owner = register_and_verify(client, prefix="owner", workspace_name="Northwind")
    workspace_id = first_workspace(client, owner)["id"]

    updated = client.patch(
        f"/workspaces/{workspace_id}",
        json={"name": "Northwind Supply Co", "timezone": "Asia/Karachi"},
        headers=owner.auth,
    )
    entries = client.get(f"/workspaces/{workspace_id}/audit", headers=owner.auth).json()

    assert updated.json()["name"] == "Northwind Supply Co"
    assert updated.json()["timezone"] == "Asia/Karachi"
    actions = [entry["action"] for entry in entries]
    assert "workspace.created" in actions
    assert "workspace.updated" in actions
    delete_account(client, owner)


def test_the_audit_log_is_scoped_to_one_workspace(client: TestClient) -> None:
    """Two workspaces owned by the same person must not share history."""
    owner = register_and_verify(client, prefix="owner", workspace_name="First Brand")
    second = client.post("/workspaces", json={"name": "Second Brand"}, headers=owner.auth).json()
    first_id = first_workspace(client, owner)["id"]
    client.patch(f"/workspaces/{first_id}", json={"name": "First Renamed"}, headers=owner.auth)

    second_entries = client.get(f"/workspaces/{second['id']}/audit", headers=owner.auth).json()

    targets = {entry["target"] for entry in second_entries}
    assert "first-brand" not in targets
    assert all(entry["action"] != "workspace.updated" for entry in second_entries)
    delete_account(client, owner)


def test_deleting_an_account_keeps_workspaces_that_others_still_use(
    client: TestClient,
) -> None:
    owner = register_and_verify(client, prefix="owner", workspace_name="Shared Brand")
    member = register_and_verify(client, prefix="member", workspace_name="Solo Brand")
    workspace_id = first_workspace(client, owner)["id"]
    token = _invite(client, owner, workspace_id, member.email, "editor")
    client.post("/invitations/accept", json={"token": token}, headers=member.auth)

    removed = client.delete("/auth/me", headers=member.auth).json()
    client.cookies.clear()
    remaining = client.get(f"/workspaces/{workspace_id}/members", headers=owner.auth).json()

    # Their own solo workspace is purged; the shared one survives without them.
    assert removed["workspaces_deleted"] == 1
    assert removed["memberships_removed"] == 2
    assert [m["email"] for m in remaining] == [owner.email]
    delete_account(client, owner)


def test_the_suite_teardown_spares_workspaces_it_did_not_create(
    client: TestClient, settings: Settings
) -> None:
    """A developer's workspace must survive a test run. Two did not.

    The teardown deletes the suite's `@example.com` users, which cascades
    their memberships away. It then deleted every *memberless* tenant — which
    catches a real workspace whose only member was such an account, and takes
    its connected Shopify store with it. A live store connection was destroyed
    that way, by running the tests.

    The snapshot added in response did not fix it, and this test was part of
    why. `memberships` has FORCE'd row-level security, so a session with no
    tenant context reads it as **empty**, and `NOT EXISTS (SELECT 1 FROM
    memberships ...)` is therefore true of every tenant that has ever existed.
    `tenants` carries no RLS to stop the delete landing. So the rule removed
    everything outside its keep list — and this test, running that statement
    with a keep list holding only its own tenant, wiped every other workspace
    in the database on each run. It asserted the guarantee while violating it.

    The teardown no longer asks about memberships. It deletes tenants that
    were not present when the session started, and nothing else. This asserts
    both halves of that, and keeps every bystander in the keep list so the
    test cannot repeat the damage it was written to catch.
    """
    import sqlalchemy as sa

    from sendox_api.db import get_sessionmaker

    owner = register_and_verify(client, prefix="survivor", workspace_name="Keep Me")
    survivor_id = first_workspace(client, owner)["id"]

    # Everything present now stands in for the session-start snapshot.
    with get_sessionmaker(settings)() as session:
        pre_existing = [str(r[0]) for r in session.execute(sa.text("SELECT id FROM tenants"))]
    assert survivor_id in pre_existing

    # A workspace created after that snapshot is the suite's own litter.
    newcomer = register_and_verify(client, prefix="newcomer", workspace_name="Throwaway")
    newcomer_id = first_workspace(client, newcomer)["id"]

    # Make the survivor memberless, exactly as cascading a deleted user would.
    # Under the old rule this is precisely what condemned it.
    with get_sessionmaker(settings)() as session:
        session.execute(sa.text("DELETE FROM memberships WHERE tenant_id = :t"), {"t": survivor_id})
        session.commit()

    # The teardown's statement, verbatim.
    with get_sessionmaker(settings)() as session:
        session.execute(
            sa.text("DELETE FROM tenants WHERE id <> ALL(:keep)"),
            {"keep": pre_existing},
        )
        session.commit()
        remaining = {str(r[0]) for r in session.execute(sa.text("SELECT id FROM tenants"))}

    assert survivor_id in remaining, "a pre-existing workspace was deleted by the purge"
    assert newcomer_id not in remaining, "the suite's own tenant was left behind"

    with get_sessionmaker(settings)() as session:
        session.execute(sa.text("DELETE FROM tenants WHERE id = :t"), {"t": survivor_id})
        session.commit()


# ------------------------------------------------------- deleting a workspace


def test_deleting_a_sandbox_needs_no_confirmation(client: TestClient) -> None:
    """A sandbox was built from a stranger's public pages minutes ago and
    holds nothing a person typed. Asking to confirm something genuinely
    disposable is how confirmation prompts stop being read — and then the one
    that mattered gets clicked through too."""
    owner = register_and_verify(client, prefix="sandbox-owner")
    created = client.post(
        "/sandbox/brands",
        json={"url": "example.com", "name": "Throwaway"},
        headers=owner.auth,
    )
    assert created.status_code == 202, created.text
    workspace_id = created.json()["workspace"]["id"]

    gone = client.delete(f"/workspaces/{workspace_id}", headers=owner.auth)
    assert gone.status_code == 200, gone.text
    assert gone.json()["deleted"] is True

    remaining = client.get("/auth/me", headers=owner.auth).json()["workspaces"]
    assert workspace_id not in [w["id"] for w in remaining]


def test_deleting_a_real_workspace_requires_its_slug(client: TestClient) -> None:
    """This ends contacts, drafts, sends and tracking history at once, and the
    cascades make it irreversible the moment it commits."""
    owner = register_and_verify(client, prefix="del-owner", workspace_name="Keep This")
    workspace = first_workspace(client, owner)

    refused = client.delete(f"/workspaces/{workspace['id']}", headers=owner.auth)
    assert refused.status_code == 409
    assert workspace["slug"] in refused.json()["detail"]

    wrong = client.delete(f"/workspaces/{workspace['id']}?confirm=not-the-slug", headers=owner.auth)
    assert wrong.status_code == 409

    # Still there after both refusals.
    assert client.get(f"/workspaces/{workspace['id']}", headers=owner.auth).status_code == 200

    gone = client.delete(
        f"/workspaces/{workspace['id']}?confirm={workspace['slug']}", headers=owner.auth
    )
    assert gone.status_code == 200, gone.text


def test_only_an_owner_may_delete_a_workspace(client: TestClient) -> None:
    """Admin can do everything else here. Not this."""
    owner = register_and_verify(client, prefix="del-owner2", workspace_name="Shared Brand")
    workspace = first_workspace(client, owner)
    admin = register_and_verify(client, prefix="del-admin")

    invited = client.post(
        f"/workspaces/{workspace['id']}/invitations",
        json={"email": admin.email, "role": "admin"},
        headers=owner.auth,
    )
    assert invited.status_code == 201, invited.text
    token = invited.json()["dev_invitation_token"]
    accepted = client.post("/invitations/accept", json={"token": token}, headers=admin.auth)
    assert accepted.status_code == 200, accepted.text

    refused = client.delete(
        f"/workspaces/{workspace['id']}?confirm={workspace['slug']}", headers=admin.auth
    )
    assert refused.status_code == 403
    assert client.get(f"/workspaces/{workspace['id']}", headers=owner.auth).status_code == 200


def test_a_stranger_cannot_delete_a_workspace(client: TestClient) -> None:
    owner = register_and_verify(client, prefix="del-owner3", workspace_name="Private Brand")
    workspace = first_workspace(client, owner)
    stranger = register_and_verify(client, prefix="del-stranger")

    refused = client.delete(
        f"/workspaces/{workspace['id']}?confirm={workspace['slug']}", headers=stranger.auth
    )
    assert refused.status_code in (403, 404)
    assert client.get(f"/workspaces/{workspace['id']}", headers=owner.auth).status_code == 200


# ------------------------------------------------- inviting somebody a second time


def test_inviting_the_same_address_again_sends_a_fresh_invitation(client: TestClient) -> None:
    """The bug: a second invite was refused, so nothing was sent for a week."""
    owner = register_and_verify(client, prefix="owner", workspace_name="Second Try Co")
    workspace_id = first_workspace(client, owner)["id"]
    invitee = register_and_verify(client, prefix="invitee")
    url = f"/workspaces/{workspace_id}/invitations"

    first = client.post(url, json={"email": invitee.email, "role": "viewer"}, headers=owner.auth)
    again = client.post(url, json={"email": invitee.email, "role": "editor"}, headers=owner.auth)

    assert first.status_code == 201 and first.json()["resent"] is False
    assert again.status_code == 201 and again.json()["resent"] is True
    # Still one open invitation, not two.
    assert len(client.get(url, headers=owner.auth).json()) == 1

    # The first link is dead; the second works, with the role it was re-sent with.
    old, new = first.json()["dev_invitation_token"], again.json()["dev_invitation_token"]
    assert client.post("/invitations/preview", json={"token": old}).status_code == 400
    accepted = client.post("/invitations/accept", json={"token": new}, headers=invitee.auth)
    assert accepted.status_code == 200
    assert accepted.json()["role"] == "editor"

    delete_account(client, invitee)
    delete_account(client, owner)


def test_the_inviter_is_given_the_link_the_email_carries(client: TestClient) -> None:
    owner = register_and_verify(client, prefix="owner", workspace_name="Link Co")
    workspace_id = first_workspace(client, owner)["id"]

    body = client.post(
        f"/workspaces/{workspace_id}/invitations",
        json={"email": unique_email("linked"), "role": "viewer"},
        headers=owner.auth,
    ).json()

    assert body["invite_link"].endswith(f"/account/invite?token={body['dev_invitation_token']}")
    delete_account(client, owner)


def test_a_withdrawn_invitation_stops_working(client: TestClient) -> None:
    owner = register_and_verify(client, prefix="owner", workspace_name="Withdrawn Co")
    workspace_id = first_workspace(client, owner)["id"]
    url = f"/workspaces/{workspace_id}/invitations"
    created = client.post(
        url, json={"email": unique_email("gone"), "role": "viewer"}, headers=owner.auth
    ).json()

    withdrawn = client.delete(f"{url}/{created['invitation']['id']}", headers=owner.auth)

    assert withdrawn.status_code == 200
    assert client.get(url, headers=owner.auth).json() == []
    token = created["dev_invitation_token"]
    assert client.post("/invitations/preview", json={"token": token}).status_code == 400
    # Withdrawing it twice is a 404, not a crash.
    assert (
        client.delete(f"{url}/{created['invitation']['id']}", headers=owner.auth).status_code == 404
    )
    delete_account(client, owner)
