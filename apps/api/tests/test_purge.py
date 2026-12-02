"""Purging a workspace leaves nothing, in any store.

The audit found the opposite: `DELETE FROM tenants` was complete in Postgres
and touched nothing else, so a deleted workspace kept its vectors, its images
and its Redis keys indefinitely.

The ordering is what these guard most carefully. External references have to
be read while the rows that name them still exist, and the rows deleted last —
reverse those two and you are left with objects nothing points at, which is
the state being cleaned up. So one test deliberately asserts that `collect`
captured a task id *before* the purge, which is only possible if the read
happened first.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text

from sendox_api.clients import chroma
from sendox_api.clients.chroma import BrandChunk
from sendox_api.config import Settings
from sendox_api.db import global_session, tenant_session
from sendox_api.services import purge


def _database(settings: Settings) -> None:
    try:
        with global_session(settings) as session:
            session.execute(text("SELECT 1"))
    except Exception:  # noqa: BLE001 - covered in CI
        pytest.skip("no database")


def _chroma(settings: Settings) -> None:
    try:
        if chroma.heartbeat(settings) <= 0:
            pytest.skip("chroma not reachable")
    except Exception:  # noqa: BLE001
        pytest.skip("chroma not reachable")


@pytest.fixture
def seeded(settings: Settings) -> uuid.UUID:
    """A workspace with rows, vectors and a Celery task id.

    Built through the models rather than with hand-written INSERTs, so the
    fixture cannot drift from the schema — the first version missed a
    NOT NULL column and failed on setup rather than on the thing under test.
    """
    _database(settings)
    _chroma(settings)

    from datetime import UTC, datetime

    from sendox_api.models import BrandPage, Job, JobState, Tenant

    tenant_id = uuid.uuid4()
    with global_session(settings) as session:
        session.add(
            Tenant(
                id=tenant_id,
                name="Purge Test",
                slug=f"purge-{tenant_id.hex[:8]}",
                sandbox=True,
            )
        )

    with tenant_session(settings, tenant_id) as session:
        session.add(
            Job(
                tenant_id=tenant_id,
                kind="render_message",
                state=JobState.DONE,
                task_id=f"task-{tenant_id.hex[:8]}",
            )
        )
        session.add(
            BrandPage(
                tenant_id=tenant_id,
                url=f"https://example.test/{tenant_id.hex[:6]}",
                title="T",
                text="some text about the brand",
                word_count=5,
                crawled_at=datetime.now(UTC),
            )
        )

    chroma.upsert_chunks(
        settings, tenant_id, [BrandChunk(id="p#0", text="a sentence", metadata={})]
    )
    return tenant_id


def _rows_for(settings: Settings, tenant_id: uuid.UUID) -> int:
    """Rows across every tenant-scoped table, counted as the owner.

    Tenant context is required or row-level security reports zero for a
    workspace whose rows are still there — which would make this test pass
    against a purge that deleted nothing.
    """
    tables = ("jobs", "brand_pages", "brand_assets", "messages", "contacts", "memberships")
    total = 0
    with tenant_session(settings, tenant_id) as session:
        for table in tables:
            total += int(session.execute(text(f"SELECT count(*) FROM {table}")).scalar() or 0)
    return total


def test_a_purged_workspace_leaves_nothing(settings: Settings, seeded: uuid.UUID) -> None:
    """The headline requirement."""
    assert _rows_for(settings, seeded) > 0
    assert chroma.count_if_exists(settings, seeded) == 1

    removed = purge.purge(settings, seeded)

    left = purge.leftovers(settings, seeded)
    assert left["rows"] == 0, "the workspace row survived"
    assert left["collection"] is False, "the Chroma collection survived"
    assert left["vectors"] == 0
    assert removed.rows == 1
    assert removed.collection_dropped is True
    assert removed.vectors == 1


def test_the_cascade_removes_every_tenant_scoped_row(settings: Settings, seeded: uuid.UUID) -> None:
    """Postgres was already correct; this is the regression guard for it."""
    purge.purge(settings, seeded)
    with global_session(settings) as session:
        remaining = int(
            session.execute(
                text("SELECT count(*) FROM jobs WHERE tenant_id = :t"), {"t": str(seeded)}
            ).scalar()
            or 0
        )
    assert remaining == 0


def test_external_references_are_collected_before_the_rows_go(
    settings: Settings, seeded: uuid.UUID
) -> None:
    """The ordering constraint, asserted directly.

    A task id lives only on the `jobs` row. If the rows were deleted first,
    this list would be empty and the Celery results would be unreachable
    forever — the bytes stay, the pointer is gone.
    """
    external = purge.collect(settings, seeded)
    assert external.task_ids, "nothing collected; the read happened too late"
    assert external.collection == f"brand-{seeded}"
    assert external.asset_prefix == f"assets/{seeded}/"
    assert external.redis_keys == [f"sendox:ratelimit:ses:{seeded}"]

    purge.purge(settings, seeded)

    # After the purge the same read finds nothing, which is why it had to
    # happen first.
    assert purge.collect(settings, seeded).task_ids == []


def test_purging_twice_is_not_an_error(settings: Settings, seeded: uuid.UUID) -> None:
    """A purge that cannot be retried leaves half-deleted workspaces."""
    first = purge.purge(settings, seeded)
    second = purge.purge(settings, seeded)

    assert first.rows == 1
    assert second.rows == 0, "the second run should find nothing to delete"
    assert second.collection_dropped is False
    assert purge.leftovers(settings, seeded)["rows"] == 0


def test_purging_an_unknown_workspace_is_harmless(settings: Settings) -> None:
    """Retry-safety includes a workspace that never existed."""
    _database(settings)
    _chroma(settings)
    removed = purge.purge(settings, uuid.uuid4())
    assert removed.rows == 0
    assert removed.vectors == 0
    assert removed.collection_dropped is False


def test_a_purge_does_not_touch_another_workspace(settings: Settings, seeded: uuid.UUID) -> None:
    """The failure that matters most: deleting the wrong brand's data."""
    from sendox_api.models import Tenant

    neighbour = uuid.uuid4()
    with global_session(settings) as session:
        session.add(
            Tenant(
                id=neighbour,
                name="Neighbour",
                slug=f"neigh-{neighbour.hex[:8]}",
                sandbox=True,
            )
        )
    chroma.upsert_chunks(settings, neighbour, [BrandChunk(id="n#0", text="theirs", metadata={})])

    try:
        purge.purge(settings, seeded)

        left = purge.leftovers(settings, neighbour)
        assert left["rows"] == 1, "the neighbour's workspace was deleted"
        assert left["collection"] is True
        assert chroma.count_if_exists(settings, neighbour) == 1
    finally:
        purge.purge(settings, neighbour)


def test_local_asset_files_are_removed(
    settings: Settings, seeded: uuid.UUID, tmp_path: object
) -> None:
    """In local-disk mode the filenames live on the rows, so they are read
    before the rows go — same constraint as the task ids."""
    from pathlib import Path

    directory = Path(str(tmp_path))
    settings.assets_dir = str(directory)
    name = f"{uuid.uuid4().hex[:24]}-bottom.jpg"
    (directory / name).write_bytes(b"not really a jpeg")

    from sendox_api.models import BrandAsset

    with tenant_session(settings, seeded) as session:
        session.add(
            BrandAsset(
                tenant_id=seeded,
                url="https://example.test/a.jpg",
                source="page",
                sha256=uuid.uuid4().hex,
                phash="0",
                width=1200,
                height=800,
                orientation="landscape",
                darkened_url=f"http://localhost:8000/assets/{name}",
            )
        )

    removed = purge.purge(settings, seeded)
    assert removed.local_files == 1
    assert not (directory / name).exists()


def test_the_operator_delete_path_purges_outside_postgres(
    settings: Settings, seeded: uuid.UUID
) -> None:
    """The wiring, not just the purge.

    `admin.delete_tenant` used to be `session.delete(tenant)` — complete in
    Postgres and touching nothing else, which is the behaviour that filled
    Chroma with 154 orphaned collections. This asserts the collection goes
    with the row, through the operator path rather than by calling the purge
    directly.
    """
    from sendox_api.services import admin

    assert chroma.count_if_exists(settings, seeded) == 1

    with global_session(settings) as session:
        name = admin.delete_tenant(session, seeded, actor_email="operator@example.com")

    assert name == "Purge Test"
    left = purge.leftovers(settings, seeded)
    assert left["rows"] == 0
    assert left["collection"] is False, "the operator path left the collection behind"
