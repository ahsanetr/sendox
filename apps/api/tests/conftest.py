import uuid
from collections.abc import Iterator

import pytest
import sqlalchemy
from fastapi.testclient import TestClient
from sqlalchemy import text

from sendox_api.clients import chroma
from sendox_api.config import Settings
from sendox_api.db import get_sessionmaker
from sendox_api.main import create_app

# Every account a test creates uses this domain, which gives the cleanup below a
# precise handle and can never match a real user.
TEST_EMAIL_DOMAIN = "example.com"


class Queued:
    """What a test gets back from `.delay()`: an id, and nothing on a broker."""

    def __init__(self, name: str, args: tuple[object, ...], kwargs: dict[str, object]) -> None:
        self.id = str(uuid.uuid4())
        self.task_id = self.id
        self.name, self.args, self.kwargs = name, args, kwargs


@pytest.fixture(autouse=True)
def queued_tasks(monkeypatch: pytest.MonkeyPatch) -> list[Queued]:
    """No test publishes to a real broker. Every test, no opting in.

    The suite runs against the development machine, whose Redis is the
    developer's own. Registering an account queues a confirmation email, so
    every run left a few hundred `send_email` tasks there, addressed to test
    accounts and waiting for the next worker to start.

    Recorded rather than run eagerly: an eager task would crawl a site or call
    a model in the middle of a test about a sign-up form. A test that cares
    what was queued reads this list.
    """
    from celery.app.task import Task

    sent: list[Queued] = []

    def record(self: Task, args: object = None, kwargs: object = None, **_: object) -> Queued:
        made = Queued(self.name, tuple(args or ()), dict(kwargs or {}))  # type: ignore[call-overload]
        sent.append(made)
        return made

    monkeypatch.setattr(Task, "apply_async", record)
    return sent


@pytest.fixture
def settings() -> Settings:
    return Settings(env="test", log_level="WARNING")


@pytest.fixture
def client(settings: Settings) -> TestClient:
    """A client whose requests look like they came from this machine.

    Starlette's default Host is `testserver`, which the loopback guard treats
    as the internet — correctly, since it is not a loopback name. Pinning the
    base URL to localhost means the suite exercises the same path a developer
    does, rather than a third one that exists only in tests.

    The guard itself is tested from both sides in test_app.py.
    """
    return TestClient(create_app(settings), base_url="http://localhost")


@pytest.fixture(scope="session", autouse=True)
def _purge_test_data() -> Iterator[None]:
    """Remove accounts and workspaces the suite created, once it has finished.

    The tests run against the development database, so without this every run
    leaves users and tenants behind and the dataset grows forever.

    The hard requirement is the other direction, and it was violated once: this
    must never delete anything the suite did not create. The previous version
    deleted every tenant that had no memberships, which sounds like "orphans the
    suite left behind" and is not. Deleting the suite's `@example.com` users
    cascades their memberships away, so a *developer's* workspace whose only
    member happened to be such an account becomes memberless in the same
    transaction and is then deleted too, taking its connected Shopify store with
    it. That is what happened: a real store connection, gone, because the test
    suite ran.

    So the set of tenants that existed before the suite started is recorded up
    front, and nothing in that set is ever touched.
    """
    settings = Settings(env="test", log_level="WARNING")

    pre_existing: set[str] = set()
    try:
        with get_sessionmaker(settings)() as session:
            pre_existing = {str(row[0]) for row in session.execute(text("SELECT id FROM tenants"))}
    except sqlalchemy.exc.SQLAlchemyError:
        # No database here; the tests that needed one will skip.
        yield
        return

    yield

    # Which workspaces this run created. Collected before anything is deleted,
    # because once the rows are gone there is no way to know whose collections
    # and objects to remove — the id is the only handle.
    created: set[str] = set()
    try:
        with get_sessionmaker(settings)() as session:
            created = {
                str(row[0]) for row in session.execute(text("SELECT id FROM tenants"))
            } - pre_existing
    except sqlalchemy.exc.SQLAlchemyError:
        created = set()

    # Drop their Chroma collections.
    #
    # This is why production had 154 orphaned collections against 5 live ones:
    # the suite deleted its tenants from Postgres and nothing ever dropped the
    # vectors, so every run leaked permanently — 97% of collections and 65% of
    # all vectors belonged to workspaces that no longer existed. Postgres was
    # tidy because `tenants` cascades; Chroma has no foreign keys to cascade.
    for tenant_id in created:
        try:
            chroma.drop(settings, uuid.UUID(tenant_id))
        except Exception:  # noqa: BLE001 - teardown must not fail a green run
            continue

    try:
        with get_sessionmaker(settings)() as session:
            # Deleting a user cascades to memberships, email tokens and audit
            # entries. Tenants are not owned by a user, so they go separately.
            session.execute(
                text("DELETE FROM users WHERE email LIKE :pattern"),
                {"pattern": f"%@{TEST_EMAIL_DOMAIN}"},
            )
            # Only tenants that appeared *during* this run are removed.
            #
            # The previous rule was "delete tenants with no memberships", and
            # it could not work: `memberships` has FORCE'd row-level security,
            # this session sets no tenant context, so the table reads as empty
            # and `NOT EXISTS (SELECT 1 FROM memberships ...)` was true for
            # every row. `tenants` carries no RLS, so the suite deleted every
            # tenant it had not snapshotted — including live ones created
            # between runs. That is the same failure as the incident in the
            # DEVLOG, re-entered through a different door, and the snapshot
            # added last time was hiding it rather than fixing it.
            #
            # Do not reintroduce a memberships check here without first giving
            # this session a tenant context; from here that table is invisible,
            # not empty.
            session.execute(
                text("DELETE FROM tenants WHERE id <> ALL(:keep)"),
                {"keep": list(pre_existing)},
            )
            session.commit()
    except sqlalchemy.exc.SQLAlchemyError:
        return
