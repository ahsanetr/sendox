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

# `env="production"` makes `Settings` refuse the development defaults, which
# is what it is for — so a production Settings in a test carries throwaway
# values that are merely not those defaults.
NOT_THE_DEFAULTS = {
    "jwt_secret": "test-only-jwt-secret-long-enough-for-hs256-abcdefghijkl",
    "encryption_key": "test-only-encryption-key-not-the-shipped-default-mnopqr",
}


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
    neither can use the application role.

    The first version of this test only checked `backup`, despite its name, and
    missed that `alembic/env.py` called `get_engine` — which had been redirected
    to the application URL. Every deploy then failed on the next migration with
    `must be owner of table brand_pages`, and nothing in the suite noticed. So
    the migration engine is asserted here by the same name the migration uses.
    """
    settings = Settings(  # type: ignore[arg-type]
        env="test", database_url=PRIVILEGED, app_database_url=APPLICATION
    )
    assert settings.database_url == PRIVILEGED

    from sendox_api.db import migration_engine
    from sendox_api.services.backup import _source_url

    assert _source_url(settings) == PRIVILEGED
    assert "sendox_app" not in str(migration_engine(settings).url)
    assert migration_engine(settings).url.username == "admin"


def test_the_migration_and_runtime_engines_are_different() -> None:
    """They want opposite things: least privilege to serve, ownership to alter.

    Conflating them is what broke the deploys, so this pins them apart rather
    than trusting a comment.
    """
    from sendox_api.db import get_engine, migration_engine

    settings = Settings(  # type: ignore[arg-type]
        env="test", database_url=PRIVILEGED, app_database_url=APPLICATION
    )
    assert str(get_engine(settings).url) != str(migration_engine(settings).url)
    assert get_engine(settings).url.username == "sendox_app"
    assert migration_engine(settings).url.username == "admin"


def test_alembic_env_uses_the_migration_engine() -> None:
    """The actual regression: env.py imported the runtime engine.

    Asserted against the file rather than by importing it, because importing
    `alembic/env.py` runs the migrations.
    """
    from pathlib import Path

    env = Path(__file__).resolve().parents[1] / "alembic" / "env.py"
    source = env.read_text()
    assert "migration_engine(settings)" in source
    assert "engine = get_engine(settings)" not in source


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


# ------------------------------------------------- the production guard


def test_the_guard_is_silent_outside_production(monkeypatch: pytest.MonkeyPatch) -> None:
    """A laptop and the test suite connect as the schema owner on purpose.

    The privileged answer is forced here rather than taken from whatever role
    this machine happens to use. Without that, the test passes on a developer
    whose local role is unprivileged and proves nothing about the gate — which
    is exactly what the first version of it did.
    """
    from sendox_api import db
    from sendox_api.db import assert_cannot_bypass_rls

    monkeypatch.setattr(db, "connection_role", lambda _s: ("postgres", True))
    for env in ("development", "test"):
        assert_cannot_bypass_rls(Settings(env=env))  # type: ignore[arg-type]


def test_the_guard_refuses_a_connection_that_can_bypass_rls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The whole point: a privileged connection must not serve traffic."""
    from sendox_api import db
    from sendox_api.db import InsecureDatabaseRole, assert_cannot_bypass_rls

    monkeypatch.setattr(db, "connection_role", lambda _s: ("postgres", True))
    settings = Settings(env="production", **NOT_THE_DEFAULTS)  # type: ignore[arg-type]
    with pytest.raises(InsecureDatabaseRole) as caught:
        assert_cannot_bypass_rls(settings)
    # The message has to name the fix, not just the fault.
    assert "APP_DATABASE_URL" in str(caught.value)
    assert "postgres" in str(caught.value)


def test_the_guard_allows_a_connection_that_cannot(monkeypatch: pytest.MonkeyPatch) -> None:
    from sendox_api import db
    from sendox_api.db import assert_cannot_bypass_rls

    monkeypatch.setattr(db, "connection_role", lambda _s: ("sendox_app", False))
    assert_cannot_bypass_rls(Settings(env="production", **NOT_THE_DEFAULTS))  # type: ignore[arg-type]


def test_an_unreachable_database_does_not_stop_the_boot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cannot tell is not the same as wrong.

    Refusing to start when the question is unanswerable turns a brief Postgres
    blip into an outage needing a human. The readiness probe reports that.
    """
    from sendox_api import db
    from sendox_api.db import assert_cannot_bypass_rls

    def explode(_s: object) -> None:
        raise OSError("connection refused")

    monkeypatch.setattr(db, "get_sessionmaker", explode)
    assert_cannot_bypass_rls(Settings(env="production", **NOT_THE_DEFAULTS))  # type: ignore[arg-type]


def test_building_a_production_app_does_not_check_the_connection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Constructing an app is not serving with it.

    The suite builds a production app to assert the dev routes and dev-only
    tokens are absent, and that has no business opening a connection. CI
    caught this where a laptop could not: its `sendox` role is the bootstrap
    superuser and a developer's is not, so the guard fired in CI only.
    """
    from sendox_api import db
    from sendox_api.main import create_app

    monkeypatch.setattr(db, "connection_role", lambda _s: ("postgres", True))
    create_app(Settings(env="production", **NOT_THE_DEFAULTS))  # type: ignore[arg-type]


def test_starting_a_production_app_does_check_it(monkeypatch: pytest.MonkeyPatch) -> None:
    """Moving it to the lifespan must not quietly disable it."""
    from fastapi.testclient import TestClient

    from sendox_api import db
    from sendox_api.db import InsecureDatabaseRole
    from sendox_api.main import create_app

    monkeypatch.setattr(db, "connection_role", lambda _s: ("postgres", True))
    app = create_app(Settings(env="production", **NOT_THE_DEFAULTS))  # type: ignore[arg-type]

    # Entering the context manager is what runs the lifespan.
    with pytest.raises(InsecureDatabaseRole), TestClient(app):
        pass
