"""Database engine, sessions, and the tenant-isolation contract.

Row-level security is enforced in Postgres, not in application code: every
tenant-scoped table has a policy comparing `tenant_id` against the
`app.current_tenant_id` session setting. A query that forgets to filter by tenant
returns nothing rather than another brand's data.

`tenant_session` is therefore the only correct way to touch tenant-scoped tables.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache
from uuid import UUID

import structlog
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from sendox_api.config import Settings

TENANT_SETTING = "app.current_tenant_id"
USER_SETTING = "app.current_user_id"


@lru_cache
def _engine_for(database_url: str) -> Engine:
    return create_engine(database_url, pool_pre_ping=True, future=True)


def runtime_url(settings: Settings) -> str:
    """The URL the application serves requests on.

    Distinct from `database_url`, which is the privileged one used for
    migrations and for the nightly dump. On Railway the provided URL connects
    as `postgres` — superuser, and `rolbypassrls = true` — so row-level
    security applied only because every session helper runs `SET LOCAL ROLE
    sendox_app` first. That is one forgotten helper away from a query that
    reads every tenant's rows, and `RESET ROLE` undoes it from inside a
    transaction.

    Pointing this at a role that cannot bypass RLS moves the boundary from
    "the application remembers to drop privileges" to "the connection never
    had them". Unset, behaviour is exactly as before, which keeps a laptop
    and the test suite working with one URL.
    """
    return settings.app_database_url or settings.database_url


def get_engine(settings: Settings) -> Engine:
    return _engine_for(runtime_url(settings))


def migration_engine(settings: Settings) -> Engine:
    """The engine Alembic runs on: the privileged URL, always.

    Separate from `get_engine` because they want opposite things. The runtime
    wants the least privilege that can serve a request; a migration has to
    create roles, attach policies and alter tables it does not own.

    This exists because conflating them broke every deploy. `alembic/env.py`
    called `get_engine`, which was quietly redirected to `APP_DATABASE_URL`
    when the runtime dropped to `sendox_app` — so the next migration to touch
    a table failed with `must be owner of table brand_pages` and the deploy
    stopped. The runtime role must never be able to do this, which is the
    whole point of it, so the migration needs its own way in.
    """
    return _engine_for(settings.database_url)


@lru_cache
def _sessionmaker_for(database_url: str) -> sessionmaker[Session]:
    return sessionmaker(bind=_engine_for(database_url), expire_on_commit=False)


def get_sessionmaker(settings: Settings) -> sessionmaker[Session]:
    return _sessionmaker_for(runtime_url(settings))


def _assume_app_role(session: Session, settings: Settings) -> None:
    """Switch to the non-superuser application role.

    The connection role owns the schema and (under the postgres Docker image) is
    the bootstrap superuser, for whom row-level security is skipped entirely.
    Switching roles is what makes the policies bite. LOCAL scopes it to the
    transaction, so a pooled connection never carries the role into a later one.

    The role name is an identifier, not a value, so it cannot be bound as a
    parameter; it is validated instead.
    """
    role = settings.db_app_role
    if not role.replace("_", "").isalnum():
        raise ValueError(f"unsafe db_app_role: {role!r}")
    session.execute(text(f"SET LOCAL ROLE {role}"))


def _set_context(
    session: Session, *, tenant_id: UUID | None = None, user_id: UUID | None = None
) -> None:
    """Publish who is asking and which workspace they are in.

    Policies read both. is_local=true scopes each setting to the current
    transaction, so a pooled connection can never leak one request's context into
    the next.
    """
    for key, value in ((TENANT_SETTING, tenant_id), (USER_SETTING, user_id)):
        session.execute(
            text("SELECT set_config(:key, :value, true)"),
            {"key": key, "value": str(value) if value else ""},
        )


def adopt_tenant(session: Session, tenant_id: UUID, user_id: UUID | None = None) -> None:
    """Switch an already-open session into a workspace's context mid-transaction.

    Needed for exactly one situation: creating a workspace. The owner's membership
    row cannot be inserted without tenant context — the policy's WITH CHECK
    rejects it — yet the context cannot be set before the workspace has an id.
    Setting it between the two inserts resolves that without exempting the insert
    from row-level security.

    Safe because the underlying set_config is transaction-local: the context ends
    when this transaction does and cannot leak into the next request on a pooled
    connection.
    """
    _set_context(session, tenant_id=tenant_id, user_id=user_id)


@contextmanager
def tenant_session(
    settings: Settings, tenant_id: UUID, user_id: UUID | None = None
) -> Iterator[Session]:
    """A session that can only see one workspace's rows."""
    with get_sessionmaker(settings)() as session:
        _assume_app_role(session, settings)
        _set_context(session, tenant_id=tenant_id, user_id=user_id)
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise


@contextmanager
def user_session(settings: Settings, user_id: UUID) -> Iterator[Session]:
    """A session scoped to one person, across every workspace they belong to.

    Needed for the operations that are legitimately cross-tenant: listing the
    workspaces someone can switch between, and erasing an account. Rather than
    exempting those queries from row-level security, the database carries a second
    policy on `memberships` permitting a row whose user_id matches this context —
    so "you may see your own memberships" is enforced in Postgres, like everything
    else, instead of trusted to a WHERE clause.

    It grants no access to workspace *content*: only `memberships` has that policy.
    """
    with get_sessionmaker(settings)() as session:
        _assume_app_role(session, settings)
        _set_context(session, user_id=user_id)
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise


@contextmanager
def global_session(settings: Settings) -> Iterator[Session]:
    """A session with no tenant context.

    Correct for the globally-scoped tables (`tenants`, `users`) and for creating a
    workspace before it has an id to scope to. Tenant-scoped tables deliberately
    appear empty here — that is RLS working, not a bug.
    """
    with get_sessionmaker(settings)() as session:
        _assume_app_role(session, settings)
        _set_context(session)
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise


@contextmanager
def owner_session(settings: Settings) -> Iterator[Session]:
    """A privileged session, for the operator-managed shared library.

    `email_templates` is read-only to the application role on purpose: the
    initial migration grants it SELECT and revokes the rest, because those
    rows are shown to every workspace's moodboards and a compromised
    application session must not be able to rewrite what every merchant is
    shown.

    Which left the operator routes with nowhere to write from. They used
    `get_sessionmaker`, and that is an owner session only on a laptop — in
    production `app_database_url` points at `sendox_app`, so uploading a
    template would have failed with "permission denied for table
    email_templates" the first time anybody tried it there. Found while
    building the library importer, whose approval step writes the same table.

    So this connects on the privileged URL, like Alembic and the nightly
    dump, and is used *only* by operator paths that are already behind the
    operator check. Never for a request on a merchant's behalf.
    """
    with _sessionmaker_for(settings.database_url)() as session:
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise


def current_tenant(session: Session) -> UUID | None:
    """Read back the tenant context, for assertions and debugging."""
    return _read_uuid_setting(session, TENANT_SETTING)


def current_user_id(session: Session) -> UUID | None:
    return _read_uuid_setting(session, USER_SETTING)


def _read_uuid_setting(session: Session, key: str) -> UUID | None:
    raw = session.execute(text("SELECT current_setting(:key, true)"), {"key": key}).scalar()
    return UUID(raw) if raw else None


def session_role(session: Session) -> tuple[str, bool]:
    """The effective role and whether it is a superuser.

    If this ever reports a superuser, tenant isolation is not being enforced.
    """
    row = session.execute(
        text("SELECT current_user, (SELECT rolsuper FROM pg_roles WHERE rolname = current_user)")
    ).one()
    return str(row[0]), bool(row[1])


def connection_role(session: Session) -> tuple[str, bool]:
    """The role the connection authenticated as, before any `SET ROLE`.

    Reported separately because `session_role` cannot see it: `SET LOCAL ROLE`
    changes `current_user`, so a connection that authenticated as a superuser
    reports the harmless assumed role and looks correct. `session_user` is the
    login role and does not change.

    This is the difference between "isolation is enforced by the connection"
    and "isolation is enforced by the application remembering to drop
    privileges", and only the first survives a query that forgets to.
    """
    row = session.execute(
        text(
            "SELECT session_user, "
            "(SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname = session_user)"
        )
    ).one()
    return str(row[0]), bool(row[1])


class InsecureDatabaseRole(RuntimeError):
    """The runtime connection can read past every row-level security policy."""


def assert_cannot_bypass_rls(settings: Settings) -> None:
    """In production, refuse to start on a connection that bypasses RLS.

    The failure this prevents is silent. Every policy in the schema can be in
    place, `/status/database` can report the application role, and tenant
    isolation can still be one forgotten `SET LOCAL ROLE` away from nothing —
    because a superuser connection is exempt from policies rather than
    filtered by them. A process that cannot serve safely should not serve.

    Two deliberate exemptions:

    - **Only in production.** The test suite and a laptop connect as the
      schema owner on purpose: Alembic needs it, and requiring two roles to
      run the stack locally would be a tax paid daily for a property that
      only matters once.
    - **Only on a definite answer.** A database that cannot be reached leaves
      the question unanswered, and refusing to boot then would turn a brief
      Postgres blip into an outage that needs a human. That case logs and
      continues; the readiness probe is what reports an unreachable database.
    """
    if not settings.is_production:
        return

    try:
        with get_sessionmaker(settings)() as session:
            role, privileged = connection_role(session)
    except Exception as exc:  # noqa: BLE001 - cannot tell is not the same as wrong
        log = structlog.get_logger(__name__)
        log.warning("db.role_check_skipped", error=str(exc)[:200])
        return

    if privileged:
        raise InsecureDatabaseRole(
            f"the runtime database connection is {role!r}, which can bypass row-level "
            "security, so tenant isolation would rest on every query remembering to "
            "drop privileges. Set APP_DATABASE_URL to a role that is neither SUPERUSER "
            "nor BYPASSRLS (sendox_app)."
        )

    structlog.get_logger(__name__).info("db.role_checked", connection_role=role)


def checkpoint(session: Session, settings: Settings) -> None:
    """Commit mid-session without losing the tenant context.

    `SET LOCAL ROLE` and `set_config(..., is_local=true)` are both scoped to the
    **transaction**, which is what stops a pooled connection carrying one
    request's context into the next. The cost is that an ordinary
    `session.commit()` inside a `tenant_session` silently drops both: the role
    reverts and `app.current_tenant_id` goes empty, so the next statement is
    either unfiltered or — if the policy is doing its job — matches nothing at
    all. The symptom is a baffling `StaleDataError: expected to update 1 row(s);
    0 were matched` on a row that is plainly there.

    Anything that must survive the caller's later rollback has to commit early,
    and generation does: the prompt log is written before the model is called so
    a crash still leaves a record of the attempt. Use this instead of
    `session.commit()` for that, and the context is reasserted immediately after
    the new transaction opens.
    """
    tenant_id = current_tenant(session)
    user_id = current_user_id(session)
    session.commit()
    _assume_app_role(session, settings)
    _set_context(session, tenant_id=tenant_id, user_id=user_id)
