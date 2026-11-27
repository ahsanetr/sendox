"""The two endpoints a recipient's mail client hits (scope M17).

Unauthenticated by necessity: the caller is Gmail's image proxy, or a phone
following a link, and neither has a session. The signed token in the path is
the entire credential, and it names only one send inside one workspace.

**These routes never fail.** The pixel answers 200 with its GIF whether the
token is garbage, the workspace is deleted or Postgres is unreachable; the
recording is wrapped so that a database problem costs a statistic rather than
putting a broken-image icon in a customer's inbox. The click redirect is the
one exception — with no stored destination there is nothing to redirect to,
and sending the recipient to a plausible-looking guess would be worse than
telling them the link is dead.

Mounted at the app root rather than under a versioned prefix. These URLs are
printed inside emails that live in inboxes for years, so the path is a
permanent commitment and a version number in it is a promise to break them.
"""

import structlog
from fastapi import APIRouter, Header, Path, Request, Response, status
from fastapi.responses import RedirectResponse

from sendox_api.db import tenant_session
from sendox_api.dependencies import SettingsDep
from sendox_api.models import EventKind, Send, SendRun
from sendox_api.services import tracking

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/t", tags=["tracking"])

# Nothing about a tracking hit may be cached. A cached pixel is every open
# after the first one silently lost; a cached redirect is every click.
NO_STORE = {
    "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0, private",
    "Pragma": "no-cache",
    "Expires": "0",
}


def _pixel() -> Response:
    return Response(content=tracking.PIXEL_GIF, media_type="image/gif", headers=NO_STORE)


def _client_ip(request: Request, forwarded_for: str | None) -> str | None:
    """The caller's address, preferring what the proxy in front of us saw.

    `X-Forwarded-For` is spoofable by anyone talking to this service directly,
    which is acceptable here precisely because the value is truncated to a
    network and never used for a decision — only to tell a datacentre from a
    domestic line when a merchant asks why an open looks odd.
    """
    if forwarded_for:
        return forwarded_for
    return request.client.host if request.client else None


@router.api_route(
    "/o/{token}.gif",
    methods=["GET", "HEAD"],
    summary="Open beacon — records an open and returns a 1x1 GIF",
    include_in_schema=False,
)
def open_pixel(
    request: Request,
    settings: SettingsDep,
    token: str = Path(..., max_length=128),
    user_agent: str = Header(default=""),
    x_forwarded_for: str | None = Header(default=None),
) -> Response:
    identity = tracking.verify(settings, token)
    if identity is None:
        # Indistinguishable from success, on purpose. A caller must not be able
        # to use this endpoint to learn which tokens are real.
        return _pixel()

    tenant_id, send_id = identity
    try:
        with tenant_session(settings, tenant_id) as session:
            send = session.get(Send, send_id)
            if send is None:
                # The signature was ours, so the row was deleted or belongs to
                # another workspace — the second being what RLS makes
                # indistinguishable from the first, which is the point.
                return _pixel()
            tracking.record(
                session,
                tenant_id=tenant_id,
                send_id=send.id,
                kind=EventKind.OPEN,
                user_agent=user_agent,
                client_ip=_client_ip(request, x_forwarded_for),
            )
    except Exception as exc:  # noqa: BLE001 - a lost open beats a broken image
        log.warning("tracking.open_not_recorded", error=str(exc))

    return _pixel()


@router.get(
    "/c/{token}/{position}",
    summary="Click redirect — records a click and forwards to the stored URL",
    include_in_schema=False,
)
def click(
    request: Request,
    settings: SettingsDep,
    token: str = Path(..., max_length=128),
    position: int = Path(..., ge=0, le=999),
    user_agent: str = Header(default=""),
    x_forwarded_for: str | None = Header(default=None),
) -> Response:
    identity = tracking.verify(settings, token)
    if identity is None:
        return _dead_link()

    tenant_id, send_id = identity
    destination: str | None = None
    try:
        with tenant_session(settings, tenant_id) as session:
            send = session.get(Send, send_id)
            if send is None:
                return _dead_link()
            run = session.get(SendRun, send.run_id)
            if run is None or run.render_id is None:
                return _dead_link()

            link = tracking.link_at(session, run.render_id, position)
            if link is None:
                return _dead_link()

            destination = link.url
            tracking.record(
                session,
                tenant_id=tenant_id,
                send_id=send.id,
                kind=EventKind.CLICK,
                link_id=link.id,
                user_agent=user_agent,
                client_ip=_client_ip(request, x_forwarded_for),
            )
    except Exception as exc:  # noqa: BLE001
        log.warning("tracking.click_not_recorded", error=str(exc))
        # If the destination was read before the failure, the recipient still
        # gets where they were going. Losing the statistic is the cheap half.
        if destination is None:
            return _dead_link()

    # 302, not 301: a permanently-cached redirect is every subsequent click
    # from that device invisible, and browsers honour 301 aggressively.
    return RedirectResponse(destination, status_code=status.HTTP_302_FOUND, headers=dict(NO_STORE))


def _dead_link() -> Response:
    """No stored destination, so there is nowhere honest to send them.

    Deliberately not a redirect to the marketing site: a recipient who clicked
    a product link and landed on a homepage assumes the product is gone. A
    plain 404 at least tells them the link, not the shop, is broken.
    """
    return Response(
        content=(
            "<!doctype html><title>Link expired</title>"
            "<p>This link is no longer valid. It may be from an old email.</p>"
        ),
        media_type="text/html; charset=utf-8",
        status_code=status.HTTP_404_NOT_FOUND,
        headers=NO_STORE,
    )


__all__ = ["router"]
