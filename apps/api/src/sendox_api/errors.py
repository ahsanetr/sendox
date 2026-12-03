"""Turning an unhandled exception into a response the browser can read.

Starlette's own last-resort handler sits *outside* every middleware the
application adds, `CORSMiddleware` included. So when a request handler raises,
the 500 that comes back carries no `Access-Control-Allow-Origin` header — and
a browser refuses to let the page read a cross-origin response without one.
The fetch rejects as a CORS failure, the console says `ERR_FAILED`, and the
actual error is invisible from the client.

That is not a cosmetic problem. "Build the email" failed during a database
outage, and what the merchant saw was a CORS error on an endpoint whose CORS
configuration was correct — so the first hour of looking went to the wrong
layer entirely. The real message was
`password authentication failed for user "postgres"`, sitting in the server
log where the person clicking the button could not see it.

This middleware is installed *inside* `CORSMiddleware`, so the response it
produces passes back out through it and gets the header. The body stays
deliberately vague — a stack trace is for Sentry, not for the internet — but
the status is honest, and a 500 that says 500 is debuggable in a way that a
phantom CORS error is not.
"""

from __future__ import annotations

from typing import Any

import structlog
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

log = structlog.get_logger(__name__)

# What the client is told. Deliberately not the exception: the message would
# reach a browser console, and "connection to server at 10.167.134.80 failed"
# names internal infrastructure.
MESSAGE = "Something went wrong on our side. The error has been reported."


class ServerErrorsStayReadable:
    """Catch anything the routers let through and answer with JSON.

    Pure ASGI rather than `BaseHTTPMiddleware`, which buffers the response and
    interferes with streaming and background tasks — this one has to sit in
    front of every request, including the rendered-email view, so it must not
    change how a normal response is sent.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        started = False

        async def watched_send(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, receive, watched_send)
        except Exception as exc:
            # Reported here rather than relying on something further out: this
            # handler stops the exception propagating, so anything that would
            # have caught it above us never sees it.
            _report(exc, scope)

            if started:
                # The status line is already on the wire and cannot be
                # replaced. Re-raise and let the server abort the response —
                # there is no honest way to turn it into a 500 now.
                raise

            response = JSONResponse({"detail": MESSAGE}, status_code=500)
            await response(scope, receive, send)


def _report(exc: BaseException, scope: Scope) -> None:
    try:
        request = Request(scope)
        log.error(
            "request.unhandled",
            method=request.method,
            path=request.url.path,
            error=f"{type(exc).__name__}: {exc}"[:400],
            exc_info=exc,
        )
    except Exception:  # noqa: BLE001 - logging must not mask the original
        pass

    try:
        import sentry_sdk

        sentry_sdk.capture_exception(exc)
    except Exception:  # noqa: BLE001 - reporting is best-effort
        pass


def install(app: Any) -> None:
    """Add the middleware so that it ends up inside `CORSMiddleware`.

    Order matters and is easy to get backwards. `add_middleware` inserts at
    the front of the stack, so the **last** one added is the **outermost**.
    This must therefore be added *before* `CORSMiddleware`, which then wraps
    it and gets to put its header on the 500.
    """
    app.add_middleware(ServerErrorsStayReadable)


__all__ = ["MESSAGE", "ServerErrorsStayReadable", "install"]
