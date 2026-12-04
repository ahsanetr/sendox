"""Request-scoped dependencies.

Settings are read off ``app.state`` rather than the module-level cache so that an
app built with ``create_app(settings)`` — tests, or any future second app in one
process — actually uses the settings it was given.

The auth dependencies below are the single place a request turns into "who is this
and what may they do here", so no route re-implements it.
"""

import uuid
from typing import Annotated

from fastapi import Cookie, Depends, Header, HTTPException, Path, Request, status

from sendox_api.config import Settings
from sendox_api.db import global_session, tenant_session, user_session
from sendox_api.models import MemberRole, Membership, Tenant, User
from sendox_api.security import InvalidToken, decode_access_token
from sendox_api.services import session_revocation, workspaces
from sendox_api.services.errors import InsufficientRole, NotAMember

UNAUTHENTICATED = HTTPException(
    status.HTTP_401_UNAUTHORIZED,
    detail="sign in to continue",
    headers={"WWW-Authenticate": "Bearer"},
)


# Hostnames that can only be reached from this machine. A request arriving
# through the tunnel carries the public hostname instead, so comparing against
# this set answers "did this come from the internet" without a second port or
# a second process.
LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "[::1]", "0.0.0.0"})


def local_only(request: Request) -> None:
    """Refuse anything that did not come from this machine.

    The development build is reachable from the internet whenever the tunnel
    is up — it is the same process serving localhost:8000 and the public
    hostname — so "not production" is the wrong question to gate developer
    tooling on. There is a third state, and this is it: a development build
    with a public address.

    What this protects is concrete. `/dev/ai/ping` spends real money on the
    Anthropic key, `DELETE /dev/vectors` drops the knowledge base, and the
    registration endpoint hands back the email-verification token, which turns
    signup into "anyone on the internet gets an account and can run the
    agents". None of those should depend on remembering to stop a tunnel.

    404 rather than 403: a refusal that distinguishes "exists but forbidden"
    from "does not exist" tells a stranger what to come back for.
    """
    host = (request.headers.get("host") or "").rsplit(":", 1)[0].strip("[]")
    if host not in {h.strip("[]") for h in LOOPBACK_HOSTS}:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Not Found")


def is_local(request: Request) -> bool:
    """The same question, as a value rather than a guard."""
    host = (request.headers.get("host") or "").rsplit(":", 1)[0].strip("[]")
    return host in {h.strip("[]") for h in LOOPBACK_HOSTS}


def get_request_settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


SettingsDep = Annotated[Settings, Depends(get_request_settings)]


def _bearer(authorization: str | None) -> str | None:
    if not authorization:
        return None
    scheme, _, token = authorization.partition(" ")
    return token.strip() if scheme.lower() == "bearer" and token.strip() else None


def current_user(
    settings: SettingsDep,
    authorization: Annotated[str | None, Header()] = None,
    sendox_session: Annotated[str | None, Cookie()] = None,
) -> User:
    """The signed-in user, from an Authorization header or the session cookie.

    Both are accepted: the browser uses an httpOnly cookie (nothing readable by
    page scripts), while scripts and the API docs use a bearer token.
    """
    token = _bearer(authorization) or sendox_session
    if not token:
        raise UNAUTHENTICATED

    try:
        claims = decode_access_token(settings, token)
    except InvalidToken as exc:
        raise UNAUTHENTICATED from exc

    # A well-signed, unexpired token that its owner signed out of. Checked
    # after the signature, so a forged token never costs a lookup.
    if session_revocation.is_revoked(settings, token):
        raise UNAUTHENTICATED

    with global_session(settings) as session:
        user = session.get(User, claims.user_id)
        if user is None or not user.is_active:
            raise UNAUTHENTICATED
        session.expunge(user)
    return user


CurrentUser = Annotated[User, Depends(current_user)]


class WorkspaceContext:
    """A verified membership in one workspace, plus the data to act on it.

    Holding the ids rather than live ORM objects keeps this safe to pass around
    after its session has closed; handlers open the session they need.
    """

    def __init__(self, user: User, tenant: Tenant, role: MemberRole) -> None:
        self.user = user
        self.user_id: uuid.UUID = user.id
        self.tenant = tenant
        self.tenant_id: uuid.UUID = tenant.id
        self.role = role

    def require(self, role: MemberRole) -> None:
        workspaces.require_role(self.role, role)


def workspace_context(
    settings: SettingsDep,
    user: CurrentUser,
    workspace_id: Annotated[uuid.UUID, Path()],
) -> WorkspaceContext:
    """Resolve and authorise the workspace named in the path.

    Membership is read through a user-scoped session, so a non-member gets a 404
    from the database's own policy rather than from a condition we remembered to
    write.
    """
    with user_session(settings, user.id) as session:
        membership = session.execute(
            Membership.__table__.select().where(
                Membership.tenant_id == workspace_id, Membership.user_id == user.id
            )
        ).first()
        if membership is None:
            raise HTTPException(
                status.HTTP_404_NOT_FOUND, detail="workspace not found"
            ) from NotAMember(str(workspace_id))
        role = MemberRole(membership.role)

    with global_session(settings) as session:
        tenant = session.get(Tenant, workspace_id)
        if tenant is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="workspace not found")
        session.expunge(tenant)

    return WorkspaceContext(user=user, tenant=tenant, role=role)


Workspace = Annotated[WorkspaceContext, Depends(workspace_context)]


def platform_admin(user: CurrentUser, settings: SettingsDep) -> User:
    """The current user, if they operate this installation.

    404 rather than 403, and the router is left out of the schema: an
    ordinary merchant should not be able to tell that an operator dashboard
    exists here, let alone probe it. A refusal that distinguishes "you may
    not" from "there is nothing here" is a map.

    The list is read from configuration, never from the database — see
    `Settings.platform_admins` for why.
    """
    allowed = settings.platform_admin_emails
    if not allowed or user.email.lower() not in allowed:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Not Found")
    return user


PlatformAdmin = Annotated[User, Depends(platform_admin)]


def require_role(role: MemberRole) -> object:
    """Dependency factory: `Depends(require_role(MemberRole.ADMIN))`."""

    def guard(workspace: Workspace) -> WorkspaceContext:
        try:
            workspace.require(role)
        except InsufficientRole as exc:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                detail=f"this action requires the {exc.required} role; you are {exc.actual}",
            ) from exc
        return workspace

    return Depends(guard)


__all__ = [
    "CurrentUser",
    "PlatformAdmin",
    "SettingsDep",
    "Workspace",
    "WorkspaceContext",
    "current_user",
    "get_request_settings",
    "is_local",
    "local_only",
    "require_role",
    "tenant_session",
]
