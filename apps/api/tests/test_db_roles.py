"""Which role the application connects as, and why it matters.

Row-level security does not apply to a superuser, nor to a role with
`BYPASSRLS`. Until now the connection on Railway was `postgres` — both — and
isolation held only because every session helper runs `SET LOCAL ROLE
sendox_app` first. That is a real distinction and not a theoretical one: one
query issued outside the helpers, or a `RESET ROLE` reached through an
injection, reads every tenant's rows.

So these cover the two halves. `runtime_url` must prefer a dedicated
application URL when one exists and fall back when it does not, and
`connection_role` must report the *login* role rather than the assumed one —
because the assumed one always looks correct.
"""

from __future__ import annotations

import pytest
from sqlalchemy import text

from sendox_api.config import Settings
from sendox_api.db import (
    connection_role,
    get_sessionmaker,
    global_session,
    runtime_url,
    session_role,
)

PRIVILEGED = "postgresql+psycopg://admin:secret@db.example:5432/sendox"
APPLICATION = "postgresql+psycopg://sendox_app:other@db.example:5432/sendox"


def test_runtime_url_falls_back_to_the_privileged_one() -> None:
    """One URL still runs a laptop and the test suite."""
    settings = Settings(env="test", database_url=PRIVILEGED)  # type: ignore[arg-type]
    assert runtime_url(settings) == PRIVILEGED


def test_runtime_url_prefers_the_application_url() -> None:
    settings = Settings(  # type: ignore[arg-type]
        env="test", database_url=PRIVILEGED, app_database_url=APPLICATION
    )
    assert runtime_url(settings) == APPLICATION


def test_migrations_and_backups_keep_the_privileged_url() -> None:
    """Alembic creates roles and policies and `pg_dump` must read past them, so
    neither can use the application role."""
    settings = Settings(  # type: ignore[arg-type]
        env="test", database_url=PRIVILEGED, app_database_url=APPLICATION
    )
    assert settings.database_url == PRIVILEGED
    from sendox_api.services.backup import _source_url

    assert _source_url(settings) == PRIVILEGED


def test_sessions_are_built_from_the_runtime_url() -> None:
    """The engine the app serves on is the one `runtime_url` names."""
    settings = Settings(  # type: ignore[arg-type]
        env="test", database_url=PRIVILEGED, app_database_url=APPLICATION
    )
    maker = get_sessionmaker(settings)
    assert "sendox_app" in str(maker.kw["bind"].url)


def test_the_effective_role_is_the_application_role(settings: Settings) -> None:
    """What `/status/database` has always reported."""
    try:
        with global_session(settings) as session:
            role, is_super = session_role(session)
    except Exception:  # noqa: BLE001 - no database here; covered in CI
        pytest.skip("no database")
    assert role == settings.db_app_role
    assert is_super is False


def test_the_connection_role_is_reported_separately(settings: Settings) -> None:
    """`session_role` cannot see it, because SET LOCAL ROLE changes
    current_user — so a superuser connection reports the assumed role and
    looks correct."""
    try:
        with global_session(settings) as session:
            # Asked independently, so this cannot agree with the code under
            # test by accident.
            expected_login = session.execute(text("SELECT session_user")).scalar()
            expected_effective = session.execute(text("SELECT current_user")).scalar()
            login, privileged = connection_role(session)
            effective, _ = session_role(session)
    except Exception:  # noqa: BLE001
        pytest.skip("no database")

    assert login == expected_login, "connection_role must report the login role"
    assert effective == expected_effective
    # The two differ inside a session helper, because the helper assumed a
    # role. Reporting `current_user` for both is the bug this guards: it makes
    # a superuser connection look like it was never privileged.
    assert effective == settings.db_app_role
    assert login != effective, "SET LOCAL ROLE should have changed current_user"
    assert isinstance(privileged, bool)


def test_set_local_role_does_not_outlive_its_transaction(settings: Settings) -> None:
    """LOCAL is what stops a pooled connection carrying the role onward.

    Without it, one request's assumed role would silently become the next
    request's starting state.
    """
    try:
        maker = get_sessionmaker(settings)
        with maker() as session:
            before = session.execute(text("SELECT current_user")).scalar()
            session.execute(text(f"SET LOCAL ROLE {settings.db_app_role}"))
            during = session.execute(text("SELECT current_user")).scalar()
            session.rollback()
            after = session.execute(text("SELECT current_user")).scalar()
    except Exception:  # noqa: BLE001
        pytest.skip("no database")

    assert during == settings.db_app_role
    assert after == before, "the role leaked past its transaction"
