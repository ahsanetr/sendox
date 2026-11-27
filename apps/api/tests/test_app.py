import pytest
from fastapi import Request
from fastapi.testclient import TestClient

from sendox_api.config import Settings
from sendox_api.dependencies import is_local
from sendox_api.main import create_app

from .helpers import STRONG_PASSWORD, unique_email


def test_root_identifies_the_service(client: TestClient) -> None:
    response = client.get("/")
    assert response.status_code == 200
    assert response.json()["service"] == "sendox-api"


def test_openapi_schema_builds(client: TestClient) -> None:
    """Catches route/response-model mistakes without needing live services."""
    response = client.get("/openapi.json")
    assert response.status_code == 200
    assert "/health/ready" in response.json()["paths"]


# ------------------------------------------------- the developer surface


def _from_internet(client: TestClient, path: str, **kwargs: object) -> int:
    """The same request as it arrives through the tunnel."""
    return client.get(path, headers={"host": "api.sendox.online"}, **kwargs).status_code  # type: ignore[arg-type]


def test_the_dev_endpoints_are_not_served_to_the_internet(client: TestClient) -> None:
    """The tunnel makes this build public while it runs.

    `/dev/ai/ping` spends real money on the Anthropic key and
    `DELETE /dev/vectors` drops the knowledge base, so neither may depend on
    somebody remembering to stop a tunnel.
    """
    assert _from_internet(client, "/dev/ai/status") == 404
    assert _from_internet(client, "/dev/vectors/stats") == 404


def test_the_dev_endpoints_are_served_to_this_machine(client: TestClient) -> None:
    """The guard must not cost a developer the tooling it protects."""
    assert client.get("/dev/ai/status").status_code == 200


def test_the_schema_is_not_published_to_the_internet(client: TestClient) -> None:
    """An index of every endpoint, including the ones above."""
    assert _from_internet(client, "/docs") == 404
    assert _from_internet(client, "/openapi.json") == 404
    assert client.get("/docs").status_code == 200
    assert client.get("/openapi.json").status_code == 200


def test_a_refused_request_does_not_admit_the_route_exists(client: TestClient) -> None:
    """404, not 403. A refusal that distinguishes "forbidden" from "absent"
    tells a stranger exactly what to come back for."""
    response = client.get("/dev/ai/status", headers={"host": "api.sendox.online"})
    assert response.status_code == 404
    assert "dev" not in response.text.lower()


def test_the_verification_token_is_never_returned_to_the_internet() -> None:
    """Otherwise signup is "anyone gets a verified account", and a verified
    account can run the agents on our Anthropic key."""
    settings = Settings(env="test", log_level="WARNING")
    with TestClient(create_app(settings), base_url="http://api.sendox.online") as public:
        created = public.post(
            "/auth/register",
            json={"email": unique_email("stranger"), "password": STRONG_PASSWORD},
        )
    assert created.status_code == 201, created.text
    assert created.json()["dev_verification_token"] is None


def test_the_verification_token_is_returned_to_this_machine(client: TestClient) -> None:
    created = client.post(
        "/auth/register",
        json={"email": unique_email("local"), "password": STRONG_PASSWORD},
    )
    assert created.status_code == 201, created.text
    assert created.json()["dev_verification_token"]


@pytest.mark.parametrize(
    ("host", "local"),
    [
        ("localhost", True),
        ("localhost:8000", True),
        ("127.0.0.1:8000", True),
        ("[::1]:8000", True),
        ("api.sendox.online", False),
        ("sendox.online", False),
        ("", False),
        # A hostname that merely contains a loopback name is not one.
        ("localhost.evil.test", False),
        ("notlocalhost", False),
    ],
)
def test_which_hosts_count_as_this_machine(host: str, local: bool) -> None:
    request = Request({"type": "http", "headers": [(b"host", host.encode())]})
    assert is_local(request) is local
