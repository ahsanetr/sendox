"""Creating a knowledge base must be undoable, and asking must not create one.

Two faults found by auditing production, both of which cost storage silently.

The suite leaked a Chroma collection per workspace it created: Postgres stayed
tidy because `tenants` cascades, and Chroma has no foreign keys to cascade
with. By the time anyone looked, 154 of 159 collections — 97% — belonged to
workspaces that no longer existed, holding 65% of all vectors.

And the audit that found it made the problem slightly worse, because
`get_collection` is get-*or-create*: counting vectors for workspaces that had
none brought empty collections into existence. Reading the system changed it.
"""

from __future__ import annotations

import uuid

import pytest

from sendox_api.clients import chroma
from sendox_api.clients.chroma import BrandChunk
from sendox_api.config import Settings


@pytest.fixture
def chroma_settings() -> Settings:
    settings = Settings(env="test", log_level="WARNING")
    try:
        if chroma.heartbeat(settings) <= 0:
            pytest.skip("chroma not reachable")
    except Exception:  # noqa: BLE001 - not running locally; covered in CI
        pytest.skip("chroma not reachable")
    return settings


def test_asking_whether_a_collection_exists_does_not_create_it(
    chroma_settings: Settings,
) -> None:
    """The bug in the audit: reading must not have side effects."""
    absent = uuid.uuid4()

    assert chroma.existing_collection(chroma_settings, absent) is None
    assert chroma.count_if_exists(chroma_settings, absent) == 0

    # Still absent afterwards — which `get_collection` would not leave true.
    names = {c.name for c in chroma.get_client(chroma_settings).list_collections()}
    assert chroma.collection_name(absent) not in names


def test_get_collection_does_create_it_and_drop_removes_it(
    chroma_settings: Settings,
) -> None:
    """The contrast, stated so the difference between the two is not folklore."""
    tenant = uuid.uuid4()
    try:
        chroma.get_collection(chroma_settings, tenant)
        names = {c.name for c in chroma.get_client(chroma_settings).list_collections()}
        assert chroma.collection_name(tenant) in names
        assert chroma.existing_collection(chroma_settings, tenant) is not None
    finally:
        chroma.drop(chroma_settings, tenant)

    assert chroma.existing_collection(chroma_settings, tenant) is None


def test_dropping_a_collection_twice_is_not_an_error(chroma_settings: Settings) -> None:
    """A purge that fails on something already gone cannot be retried."""
    tenant = uuid.uuid4()
    chroma.get_collection(chroma_settings, tenant)
    chroma.drop(chroma_settings, tenant)
    chroma.drop(chroma_settings, tenant)
    assert chroma.count_if_exists(chroma_settings, tenant) == 0


def test_dropping_removes_the_vectors_not_just_the_name(
    chroma_settings: Settings,
) -> None:
    """Counting the collection away is not the same as deleting its contents."""
    tenant = uuid.uuid4()
    try:
        chroma.upsert_chunks(
            chroma_settings,
            tenant,
            [BrandChunk(id="page#0", text="a sentence about earplugs", metadata={})],
        )
        assert chroma.count_if_exists(chroma_settings, tenant) == 1
    finally:
        chroma.drop(chroma_settings, tenant)

    # Re-created empty rather than returning the old vectors, which would mean
    # the drop removed the handle and left the data.
    assert chroma.count_if_exists(chroma_settings, tenant) == 0
    try:
        assert chroma.get_collection(chroma_settings, tenant).count() == 0
    finally:
        chroma.drop(chroma_settings, tenant)


def test_the_teardown_fixture_drops_what_the_suite_created(
    chroma_settings: Settings,
) -> None:
    """The leak itself.

    This cannot assert on the session fixture's own behaviour from inside the
    session, so it asserts the mechanism the fixture relies on: given the set
    of workspaces a run created, dropping each one's collection leaves none
    behind. If `chroma.drop` stopped working, or the fixture stopped being
    given the ids, this is the shape that breaks.
    """
    created = {uuid.uuid4() for _ in range(3)}
    for tenant in created:
        chroma.get_collection(chroma_settings, tenant)

    names = {c.name for c in chroma.get_client(chroma_settings).list_collections()}
    assert all(chroma.collection_name(t) in names for t in created)

    for tenant in created:
        chroma.drop(chroma_settings, tenant)

    after = {c.name for c in chroma.get_client(chroma_settings).list_collections()}
    leaked = [chroma.collection_name(t) for t in created if chroma.collection_name(t) in after]
    assert leaked == [], f"the teardown would have leaked {leaked}"
