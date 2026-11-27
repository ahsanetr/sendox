"""Committing mid-session must not drop the tenant context.

This is a regression test for a bug that cost an afternoon. The prompt log is
written and committed *before* the model is called, so that a crash or an
outage still leaves a record of the attempt. But `SET LOCAL ROLE` and
`set_config(..., is_local=true)` are transaction-scoped — deliberately, so a
pooled connection cannot carry one request's context into the next — and an
ordinary `session.commit()` therefore ends the transaction that was holding the
tenant context.

Every subsequent write in that session then fails its own RLS policy, and the
error says nothing useful: `StaleDataError: UPDATE statement on table
'prompt_logs' expected to update 1 row(s); 0 were matched`, on a row that is
visibly in the table.
"""

import uuid

import pytest
import sqlalchemy
from fastapi.testclient import TestClient

from sendox_api.config import Settings
from sendox_api.db import checkpoint, current_tenant, get_sessionmaker, tenant_session
from sendox_api.models import PromptLog, PromptStatus
from tests.helpers import first_workspace, register_and_verify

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


def test_a_plain_commit_loses_the_tenant_context(client: TestClient, settings: Settings) -> None:
    """The behaviour that caused the bug, pinned so nobody 'fixes' checkpoint
    by replacing it with session.commit() again."""
    account = register_and_verify(client, prefix="checkpoint-plain", workspace_name="Checkpoint Co")
    tenant_id = uuid.UUID(first_workspace(client, account)["id"])

    with tenant_session(settings, tenant_id) as session:
        assert current_tenant(session) == tenant_id
        session.commit()
        assert current_tenant(session) is None


def test_checkpoint_commits_and_keeps_the_context(client: TestClient, settings: Settings) -> None:
    account = register_and_verify(client, prefix="checkpoint-keeps", workspace_name="Checkpoint Co")
    tenant_id = uuid.UUID(first_workspace(client, account)["id"])

    with tenant_session(settings, tenant_id) as session:
        checkpoint(session, settings)
        assert current_tenant(session) == tenant_id


def test_a_row_committed_early_can_still_be_updated(client: TestClient, settings: Settings) -> None:
    """The exact shape of a generation: write the attempt, commit it so a crash
    cannot lose it, then come back and record the outcome."""
    account = register_and_verify(
        client, prefix="checkpoint-update", workspace_name="Checkpoint Co"
    )
    tenant_id = uuid.UUID(first_workspace(client, account)["id"])

    with tenant_session(settings, tenant_id) as session:
        row = PromptLog(
            tenant_id=tenant_id,
            agent="test",
            template_id="email.copy",
            template_version=1,
            status=PromptStatus.RUNNING,
        )
        session.add(row)
        checkpoint(session, settings)
        row_id = row.id

        # ...the model is called here, and this is where it used to blow up.
        row.status = PromptStatus.OK
        row.response = "it worked"
        checkpoint(session, settings)

    with tenant_session(settings, tenant_id) as session:
        stored = session.get(PromptLog, row_id)
        assert stored is not None
        assert stored.status is PromptStatus.OK
        assert stored.response == "it worked"


def test_the_attempt_survives_a_rollback(client: TestClient, settings: Settings) -> None:
    """Why it is committed early at all: an exception after the model call must
    not take the record of the attempt down with it."""
    account = register_and_verify(
        client, prefix="checkpoint-survives", workspace_name="Checkpoint Co"
    )
    tenant_id = uuid.UUID(first_workspace(client, account)["id"])
    row_id: uuid.UUID | None = None

    with (
        pytest.raises(RuntimeError, match="the model exploded"),
        tenant_session(settings, tenant_id) as session,
    ):
        row = PromptLog(
            tenant_id=tenant_id,
            agent="test",
            template_id="email.copy",
            template_version=1,
            status=PromptStatus.RUNNING,
        )
        session.add(row)
        checkpoint(session, settings)
        row_id = row.id
        raise RuntimeError("the model exploded")

    with tenant_session(settings, tenant_id) as session:
        assert session.get(PromptLog, row_id) is not None
