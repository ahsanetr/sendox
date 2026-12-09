"""Registration, verification, sign-in and password handling (scope M1 FE-1/2/3).

Integration tests: they exercise the real database, because most of what matters
here — single-use tokens, uniqueness, cascading deletes — is enforced there.
"""

import pytest
import sqlalchemy
from fastapi.testclient import TestClient

from sendox_api.config import Settings
from sendox_api.db import get_sessionmaker
from sendox_api.main import create_app
from tests.helpers import STRONG_PASSWORD, delete_account, register_and_verify, unique_email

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


def test_registration_creates_an_unverified_account(client: TestClient) -> None:
    response = client.post(
        "/auth/register",
        json={"email": unique_email(), "password": STRONG_PASSWORD, "full_name": "Test Person"},
    )

    assert response.status_code == 201
    body = response.json()
    assert body["user"]["email_verified"] is False
    assert body["dev_verification_token"]


def test_sign_in_is_refused_until_the_address_is_confirmed(client: TestClient) -> None:
    email = unique_email()
    client.post("/auth/register", json={"email": email, "password": STRONG_PASSWORD})

    response = client.post("/auth/login", json={"email": email, "password": STRONG_PASSWORD})

    # 403, not 401: the credentials were right, the account is simply not ready.
    assert response.status_code == 403
    assert "confirm" in response.json()["detail"].lower()


def test_confirming_the_address_also_signs_the_user_in(client: TestClient) -> None:
    email = unique_email()
    created = client.post("/auth/register", json={"email": email, "password": STRONG_PASSWORD})
    token = created.json()["dev_verification_token"]

    response = client.post("/auth/verify-email", json={"token": token})

    assert response.status_code == 200
    assert response.json()["user"]["email_verified"] is True
    assert response.json()["access_token"]


def test_a_verification_link_works_only_once(client: TestClient) -> None:
    created = client.post(
        "/auth/register", json={"email": unique_email(), "password": STRONG_PASSWORD}
    )
    token = created.json()["dev_verification_token"]
    client.post("/auth/verify-email", json={"token": token})

    replayed = client.post("/auth/verify-email", json={"token": token})

    assert replayed.status_code == 400


def test_the_session_cookie_is_not_readable_by_page_scripts(client: TestClient) -> None:
    created = client.post(
        "/auth/register", json={"email": unique_email(), "password": STRONG_PASSWORD}
    )
    response = client.post(
        "/auth/verify-email", json={"token": created.json()["dev_verification_token"]}
    )

    cookie_header = response.headers["set-cookie"].lower()
    assert "httponly" in cookie_header
    assert "samesite=lax" in cookie_header


@pytest.mark.parametrize(
    ("password", "expected"),
    [
        ("Short1", "at least"),
        ("alllowercase1", "upper and lower"),
        ("NoDigitsHere", "digit"),
    ],
)
def test_weak_passwords_are_refused_with_a_reason(
    client: TestClient, password: str, expected: str
) -> None:
    response = client.post("/auth/register", json={"email": unique_email(), "password": password})

    assert response.status_code == 422
    assert any(expected in problem for problem in _problems(response.json()["detail"]))


def _problems(detail: object) -> list[str]:
    """Pydantic and our own validation report errors differently; flatten both."""
    if isinstance(detail, list):
        return [item if isinstance(item, str) else str(item.get("msg", item)) for item in detail]
    return [str(detail)]


def test_an_address_cannot_be_registered_twice(client: TestClient) -> None:
    email = unique_email()
    client.post("/auth/register", json={"email": email, "password": STRONG_PASSWORD})

    response = client.post("/auth/register", json={"email": email, "password": STRONG_PASSWORD})

    assert response.status_code == 409


def test_the_wrong_password_is_refused(client: TestClient) -> None:
    account = register_and_verify(client)

    response = client.post("/auth/login", json={"email": account.email, "password": "Wrong2026xx"})

    assert response.status_code == 401
    delete_account(client, account)


def test_a_reset_request_reveals_nothing_about_unknown_addresses(client: TestClient) -> None:
    """Otherwise the endpoint becomes a way to discover who has an account."""
    known = register_and_verify(client)

    for_known = client.post(
        "/auth/forgot-password", json={"email": known.email, "password": "unused"}
    )
    for_unknown = client.post(
        "/auth/forgot-password", json={"email": unique_email(), "password": "unused"}
    )

    assert for_known.status_code == for_unknown.status_code == 200
    assert for_known.json()["status"] == for_unknown.json()["status"]
    assert for_unknown.json()["dev_reset_token"] is None
    delete_account(client, known)


def test_resetting_the_password_invalidates_the_old_one(client: TestClient) -> None:
    account = register_and_verify(client)
    requested = client.post(
        "/auth/forgot-password", json={"email": account.email, "password": "unused"}
    )

    reset = client.post(
        "/auth/reset-password",
        json={"token": requested.json()["dev_reset_token"], "password": "Replacement2026"},
    )
    client.cookies.clear()

    assert reset.status_code == 200
    assert (
        client.post(
            "/auth/login", json={"email": account.email, "password": account.password}
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/auth/login", json={"email": account.email, "password": "Replacement2026"}
        ).status_code
        == 200
    )
    client.cookies.clear()


def test_changing_the_password_requires_the_current_one(client: TestClient) -> None:
    account = register_and_verify(client)

    refused = client.post(
        "/auth/change-password",
        json={"current_password": "Wrong2026xx", "new_password": "Replacement2026"},
        headers=account.auth,
    )
    accepted = client.post(
        "/auth/change-password",
        json={"current_password": account.password, "new_password": "Replacement2026"},
        headers=account.auth,
    )

    assert refused.status_code == 400
    assert accepted.status_code == 200
    delete_account(client, account)


def test_endpoints_require_a_session(client: TestClient) -> None:
    assert client.get("/auth/me").status_code == 401
    assert client.get("/auth/me", headers={"Authorization": "Bearer nonsense"}).status_code == 401


def test_a_deleted_account_cannot_be_used(client: TestClient) -> None:
    account = register_and_verify(client)

    removed = client.delete("/auth/me", headers=account.auth)

    assert removed.status_code == 200
    assert client.get("/auth/me", headers=account.auth).status_code == 401


def test_development_only_tokens_are_absent_in_production(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The dev token shortcut must never reach a real deployment."""
    # This serves real requests against a production app, so its startup runs
    # the connection-privilege guard — and the only role available here can
    # bypass RLS (CI's is the bootstrap superuser). The guard is stubbed rather
    # than given a production escape hatch: a setting that disables it is the
    # kind of thing that ends up set in production by accident. What is under
    # test is the dev-token flag, not the database arrangement, which
    # test_db_roles.py covers from both sides.
    # Patched in `main`, not in `db`: main imports the function by name, so
    # the lifespan resolves it from main's namespace.
    from sendox_api import main as main_module

    monkeypatch.setattr(main_module, "assert_cannot_bypass_rls", lambda _s: None)

    production = create_app(
        Settings(
            env="production",
            log_level="WARNING",
            jwt_secret="a" * 48,  # production refuses the dev defaults
            encryption_key="b" * 48,
        )
    )
    with TestClient(production) as production_client:
        response = production_client.post(
            "/auth/register", json={"email": unique_email(), "password": STRONG_PASSWORD}
        )

    assert response.status_code == 201
    assert response.json()["dev_verification_token"] is None
    assert response.json()["dev_hint"] is None


# ------------------------------------------------------------------ signing out


def test_signing_out_ends_the_session_on_the_server(client: TestClient) -> None:
    """The bug: logout cleared the cookie and the token went on working for a week."""
    account = register_and_verify(client, prefix="signout")
    assert client.get("/auth/me", headers=account.auth).status_code == 200

    assert client.post("/auth/logout", headers=account.auth).status_code == 200

    # The same token, presented again — as a copy of it would be.
    assert client.get("/auth/me", headers=account.auth).status_code == 401


def test_signing_out_of_one_session_leaves_another_signed_in(client: TestClient) -> None:
    """Signing out on a shared computer must not sign the phone out too."""
    account = register_and_verify(client, prefix="twosessions")
    second = client.post(
        "/auth/login", json={"email": account.email, "password": account.password}
    ).json()["access_token"]
    assert second != account.token

    client.post("/auth/logout", headers=account.auth)

    assert client.get("/auth/me", headers=account.auth).status_code == 401
    assert client.get("/auth/me", headers={"Authorization": f"Bearer {second}"}).status_code == 200


def test_signing_out_with_no_session_is_not_an_error(client: TestClient) -> None:
    client.cookies.clear()
    assert client.post("/auth/logout").status_code == 200
    assert (
        client.post("/auth/logout", headers={"Authorization": "Bearer not-a-token"}).status_code
        == 200
    )


def test_the_cookie_is_cleared_with_the_attributes_it_was_set_with(client: TestClient) -> None:
    response = client.post("/auth/logout")
    cleared = response.headers["set-cookie"].lower()

    assert "max-age=0" in cleared
    assert "httponly" in cleared
    assert "samesite=lax" in cleared


def test_a_signed_out_list_that_cannot_be_reached_does_not_lock_everyone_out() -> None:
    """A Redis outage must not be an authentication outage."""
    from datetime import UTC, datetime, timedelta

    from sendox_api.config import Settings
    from sendox_api.services import session_revocation

    nowhere = Settings(env="test", log_level="WARNING", redis_url="redis://127.0.0.1:1/0")

    assert session_revocation.is_revoked(nowhere, "any-token") is False
    assert (
        session_revocation.revoke(nowhere, "any-token", datetime.now(UTC) + timedelta(hours=1))
        is False
    )


# ------------------------------------------------- a website at registration


def test_a_website_at_registration_becomes_the_first_workspace(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Named after the site, and read only once the address is confirmed."""
    from sendox_api import tasks

    queued: list[str] = []
    monkeypatch.setattr(tasks.run_sandbox_pipeline, "delay", lambda tenant: queued.append(tenant))

    created = client.post(
        "/auth/register",
        json={
            "email": unique_email(),
            "password": STRONG_PASSWORD,
            "website": "www.northwind-supply.com/collections/all",
        },
    )
    assert created.status_code == 201
    # Anybody can type an address; nothing is fetched for one nobody has proved.
    assert queued == []

    confirmed = client.post(
        "/auth/verify-email", json={"token": created.json()["dev_verification_token"]}
    )
    assert confirmed.status_code == 200

    spaces = client.get("/auth/me").json()["workspaces"]
    assert [space["name"] for space in spaces] == ["Northwind Supply"]
    assert queued == [spaces[0]["id"]]
    assert client.delete("/auth/me").status_code == 200


@pytest.mark.parametrize("website", ["localhost:3000", "not a website", "ftp://shop.com"])
def test_a_website_that_cannot_be_read_is_refused_before_an_account_is_made(
    client: TestClient, website: str
) -> None:
    address = unique_email()
    refused = client.post(
        "/auth/register",
        json={"email": address, "password": STRONG_PASSWORD, "website": website},
    )
    assert refused.status_code == 422
    # The address is still free: a typo in the website did not use it up.
    again = client.post("/auth/register", json={"email": address, "password": STRONG_PASSWORD})
    assert again.status_code == 201


# ------------------------------------------------------- sign in with Google


def _google(
    monkeypatch: pytest.MonkeyPatch, settings: Settings, email: str, **claims: object
) -> None:
    """Stand in for Google: what `tokeninfo` would answer for a good token."""
    from sendox_api.clients import google_identity

    monkeypatch.setattr(settings, "google_client_id", "sendox-test.apps.googleusercontent.com")
    answer = {
        "aud": "sendox-test.apps.googleusercontent.com",
        "iss": "https://accounts.google.com",
        "email": email,
        "email_verified": "true",
        "name": "Google Person",
        **claims,
    }

    async def verify(current: Settings, credential: str) -> google_identity.GoogleIdentity:
        return google_identity.identity_from(current, answer)

    monkeypatch.setattr(google_identity, "verify", verify)


CREDENTIAL = "a-google-id-token-long-enough-to-pass"


def test_google_is_not_offered_until_it_is_configured(client: TestClient) -> None:
    assert client.get("/auth/google").json() == {"client_id": None}
    refused = client.post("/auth/google", json={"credential": CREDENTIAL})
    assert refused.status_code == 503


def test_a_first_google_sign_in_creates_a_confirmed_account(
    client: TestClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    address = unique_email("google")
    _google(monkeypatch, settings, address)

    first = client.post("/auth/google", json={"credential": CREDENTIAL})
    assert first.status_code == 200
    assert first.json()["created"] is True
    assert first.json()["user"]["email_verified"] is True
    assert client.get("/auth/me").json()["user"]["email"] == address

    # The second time it is the same account, not another.
    second = client.post("/auth/google", json={"credential": CREDENTIAL})
    assert second.json()["created"] is False
    assert second.json()["user"]["id"] == first.json()["user"]["id"]
    assert client.delete("/auth/me").status_code == 200


@pytest.mark.parametrize(
    "claims",
    [
        {"aud": "somebody-elses-app.apps.googleusercontent.com"},
        {"iss": "https://accounts.example.com"},
        {"email_verified": "false"},
    ],
)
def test_a_google_token_we_should_not_trust_is_refused(
    client: TestClient,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    claims: dict[str, object],
) -> None:
    from sendox_api.clients import google_identity

    _google(monkeypatch, settings, unique_email("google"), **claims)

    async def verify(current: Settings, credential: str) -> google_identity.GoogleIdentity:
        answer = {
            "aud": "sendox-test.apps.googleusercontent.com",
            "iss": "https://accounts.google.com",
            "email": unique_email("google"),
            "email_verified": "true",
            **claims,
        }
        return google_identity.identity_from(current, answer)

    monkeypatch.setattr(google_identity, "verify", verify)
    refused = client.post("/auth/google", json={"credential": CREDENTIAL})
    assert refused.status_code == 401
    assert client.get("/auth/me").status_code == 401


def test_google_takes_over_an_account_nobody_confirmed(
    client: TestClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A stranger who registered the address first must not keep a way in."""
    address = unique_email("google")
    client.post("/auth/register", json={"email": address, "password": STRONG_PASSWORD})

    _google(monkeypatch, settings, address)
    assert client.post("/auth/google", json={"credential": CREDENTIAL}).status_code == 200
    client.post("/auth/logout")

    stranger = client.post("/auth/login", json={"email": address, "password": STRONG_PASSWORD})
    assert stranger.status_code == 401

    _google(monkeypatch, settings, address)
    client.post("/auth/google", json={"credential": CREDENTIAL})
    assert client.delete("/auth/me").status_code == 200
