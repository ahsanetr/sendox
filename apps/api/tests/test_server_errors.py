"""An unhandled 500 must still be readable by the browser that caused it.

Starlette's last-resort handler sits outside every middleware the application
adds, `CORSMiddleware` included, so a handler that raises produces a 500 with
no `Access-Control-Allow-Origin`. The browser then refuses to let the page
read the response, the fetch rejects as a CORS failure, and the console says
`ERR_FAILED`.

That cost real time: "Build the email" failed while the database was
unreachable, and what reached the merchant was a CORS error on an endpoint
whose CORS configuration was fine — so the looking started in the wrong layer.
The actual message, `password authentication failed for user "postgres"`, was
only in the server log.

These assert the header is present on a 500, which is only true if the
middleware sits *inside* `CORSMiddleware` — and `add_middleware` makes the
last one added the outermost, so the ordering is easy to get backwards.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from sendox_api.config import Settings
from sendox_api.errors import MESSAGE
from sendox_api.main import create_app

ORIGIN = "http://localhost:3000"


@pytest.fixture
def failing_client(settings: Settings) -> TestClient:
    """The real app, plus one route that raises."""
    app = create_app(settings)

    @app.get("/_test/boom")
    async def boom() -> dict[str, str]:
        raise RuntimeError("the database is on fire")

    @app.get("/_test/fine")
    async def fine() -> dict[str, str]:
        return {"status": "ok"}

    # `raise_server_exceptions=False` makes the client behave like a browser:
    # it returns the 500 the server produced instead of re-raising it here.
    return TestClient(app, base_url="http://localhost", raise_server_exceptions=False)


def test_an_unhandled_error_returns_500_with_cors_headers(
    failing_client: TestClient,
) -> None:
    """The headline: without the header the browser cannot read this at all."""
    response = failing_client.get("/_test/boom", headers={"Origin": ORIGIN})

    assert response.status_code == 500
    assert response.headers.get("access-control-allow-origin") == ORIGIN, (
        "a 500 without this header reaches the browser as a CORS failure, "
        "which hides the actual error"
    )
    assert response.headers.get("access-control-allow-credentials") == "true"


def test_the_body_is_json_and_says_nothing_internal(failing_client: TestClient) -> None:
    """A stack trace is for Sentry. The exception text named an internal IP."""
    response = failing_client.get("/_test/boom", headers={"Origin": ORIGIN})

    assert response.json() == {"detail": MESSAGE}
    body = response.text.lower()
    assert "traceback" not in body
    assert "the database is on fire" not in body, "the exception text reached the client"


def test_a_normal_response_is_unchanged(failing_client: TestClient) -> None:
    """The middleware wraps every request, including the rendered-email view,
    so it must not alter a response that did not fail."""
    response = failing_client.get("/_test/fine", headers={"Origin": ORIGIN})

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert response.headers.get("access-control-allow-origin") == ORIGIN


def test_an_http_exception_is_still_handled_normally(failing_client: TestClient) -> None:
    """404s and 401s go through Starlette's own handling, not this."""
    response = failing_client.get("/auth/me", headers={"Origin": ORIGIN})

    assert response.status_code == 401
    assert response.headers.get("access-control-allow-origin") == ORIGIN


def test_a_disallowed_origin_still_gets_no_header(settings: Settings) -> None:
    """The middleware must not become a way around the allow-list.

    It produces an ordinary response and lets `CORSMiddleware` decide — so an
    origin that is not permitted gets a 500 with no header, exactly as it
    would get no header on a 200.
    """
    app = create_app(settings)

    @app.get("/_test/boom")
    async def boom() -> dict[str, str]:
        raise RuntimeError("nope")

    client = TestClient(app, base_url="http://localhost", raise_server_exceptions=False)
    response = client.get("/_test/boom", headers={"Origin": "https://evil.example"})

    assert response.status_code == 500
    assert "access-control-allow-origin" not in response.headers


def test_the_error_is_reported_not_swallowed(
    failing_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Catching the exception stops anything further out from seeing it, so
    this handler is the only thing left that can report it."""
    captured: list[BaseException] = []

    import sentry_sdk

    monkeypatch.setattr(sentry_sdk, "capture_exception", lambda exc: captured.append(exc))

    failing_client.get("/_test/boom", headers={"Origin": ORIGIN})

    assert len(captured) == 1
    assert isinstance(captured[0], RuntimeError)
