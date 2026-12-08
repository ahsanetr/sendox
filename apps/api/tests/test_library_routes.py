"""Who can reach the importer, and what approval refuses.

The isolation tests asked for by name. A merchant must not be able to reach
any of it — and, because the operator list comes from configuration rather
than from the database, the app is built here with its own list, which is also
the proof that nothing a merchant can write grants it.

Every route is checked, not a sample: a reviewer added later would have to add
it here too, and a route that forgot the dependency is otherwise invisible
until somebody finds it.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

from sendox_api.config import Settings
from sendox_api.db import owner_session
from sendox_api.main import create_app
from sendox_api.models import ImportKind, ImportStatus, LibraryImport

from .helpers import register_and_verify

def app_for(*admins: str) -> TestClient:
    settings = Settings(env="test", log_level="WARNING", platform_admins=",".join(admins))
    return TestClient(create_app(settings), base_url="http://localhost")


def an_operator(prefix: str) -> tuple[TestClient, object]:
    """Register on an installation with no operators, then build one where
    this account is the operator.

    The same shape as `test_admin.py`: the list comes from configuration, and
    building the app around the account is the proof that nothing the account
    itself can write grants it.
    """
    opened = app_for("")
    user = register_and_verify(opened, prefix=prefix)
    return app_for(user.email), user


def an_import(status: ImportStatus = ImportStatus.READY) -> uuid.UUID:
    """A row straight into the table: the processing path has its own tests."""
    settings = Settings(env="test", log_level="WARNING")
    with owner_session(settings) as session:
        row = LibraryImport(
            kind=ImportKind.IMAGE,
            status=status,
            subject="A library import under test",
            source_brand="Testbrand",
            email_type="sale",
            industry="beauty",
            layout_pattern="grid-led",
            why_it_works="A principle, written as one.",
            spec={
                "title": "A library import under test",
                "preview": "",
                "sections": [{"block": "logo_header"}, {"block": "letter_text", "body": "words"}],
            },
            structure=["a logo", "a letter"],
        )
        session.add(row)
        session.flush()
        return row.id


def remove(import_id: uuid.UUID) -> None:
    settings = Settings(env="test", log_level="WARNING")
    with owner_session(settings) as session:
        row = session.get(LibraryImport, import_id)
        if row is not None:
            session.delete(row)


# Every route the router exposes, as (method, path template).
ROUTES = [
    ("get", "/admin/library/imports"),
    ("get", "/admin/library/imports/{id}"),
    ("get", "/admin/library/imports/{id}/shot/wide"),
    ("patch", "/admin/library/imports/{id}"),
    ("post", "/admin/library/imports/{id}/approve"),
    ("post", "/admin/library/imports/{id}/reject"),
    ("post", "/admin/library/imports/{id}/retry"),
    ("get", "/admin/library/overview"),
]


@pytest.mark.parametrize(("method", "path"), ROUTES)
def test_a_merchant_cannot_reach_any_of_it(method: str, path: str) -> None:
    """404, not 403. A refusal that distinguishes "you may not" from "there is
    nothing here" tells a merchant the dashboard exists."""
    client = app_for("somebody-else@example.com")
    merchant = register_and_verify(client, prefix="merchant", workspace_name="Theirs")
    url = path.format(id=uuid.uuid4())

    # `json=` only where the method takes a body: TestClient.get refuses it.
    extra = {"json": {}} if method in ("post", "patch") else {}
    answer = getattr(client, method)(url, headers=merchant.auth, **extra)

    assert answer.status_code == 404, f"{method} {path} answered {answer.status_code}"


@pytest.mark.parametrize(("method", "path"), ROUTES)
def test_a_stranger_cannot_reach_any_of_it(method: str, path: str) -> None:
    client = app_for("somebody-else@example.com")
    url = path.format(id=uuid.uuid4())

    extra = {"json": {}} if method in ("post", "patch") else {}
    answer = getattr(client, method)(url, **extra)

    assert answer.status_code in (401, 403, 404)


def test_uploading_is_closed_to_merchants_too() -> None:
    client = app_for("somebody-else@example.com")
    merchant = register_and_verify(client, prefix="uploader", workspace_name="Theirs")

    answer = client.post(
        "/admin/library/imports",
        headers=merchant.auth,
        files={"files": ("x.png", b"\x89PNG", "image/png")},
    )

    assert answer.status_code == 404


def test_nobody_is_an_operator_when_the_list_is_empty() -> None:
    """The safe default: an installation that never sets the variable has no
    importer at all."""
    client = app_for()
    user = register_and_verify(client, prefix="nolist")

    assert client.get("/admin/library/overview", headers=user.auth).status_code == 404


def test_the_router_is_not_in_the_schema() -> None:
    """A merchant reading the docs must not find it."""
    app = create_app(
        Settings(env="test", log_level="WARNING", platform_admins="op@example.com")
    )
    paths = app.openapi().get("paths", {})

    assert not [path for path in paths if path.startswith("/admin/library")]


# ------------------------------------------------------- what approval checks


def test_an_operator_sees_the_queue_and_the_overview() -> None:
    client, operator = an_operator("op")

    queue = client.get("/admin/library/imports", headers=operator.auth)
    overview = client.get("/admin/library/overview", headers=operator.auth)

    assert queue.status_code == 200 and "imports" in queue.json()
    assert overview.status_code == 200
    # The zeroes are the point: every type in the vocabulary is reported,
    # including the ones nothing has yet.
    assert "launch" in overview.json()["email_type"]
    assert overview.json()["email_type"]["launch"] == 0


def test_approving_refuses_a_specification_that_would_not_build() -> None:
    """The whole bargain of the importer. A reference the composer cannot
    borrow from still gets shown and still spends attention."""
    client, operator = an_operator("op2")
    import_id = an_import()
    try:
        settings = Settings(env="test", log_level="WARNING")
        with owner_session(settings) as session:
            session.get(LibraryImport, import_id).spec = {"not": "a spec"}

        answer = client.post(
            f"/admin/library/imports/{import_id}/approve", headers=operator.auth
        )

        assert answer.status_code == 422
        assert "never build" in answer.json()["detail"]
    finally:
        remove(import_id)


def test_approving_refuses_an_untagged_reference() -> None:
    client, operator = an_operator("op3")
    import_id = an_import()
    try:
        settings = Settings(env="test", log_level="WARNING")
        with owner_session(settings) as session:
            session.get(LibraryImport, import_id).email_type = ""

        answer = client.post(
            f"/admin/library/imports/{import_id}/approve", headers=operator.auth
        )

        assert answer.status_code == 422
    finally:
        remove(import_id)


def test_a_correction_has_to_be_in_the_vocabulary() -> None:
    """A free-text fix would reintroduce the four spellings of "sale" that the
    closed list exists to prevent."""
    client, operator = an_operator("op4")
    import_id = an_import()
    try:
        refused = client.patch(
            f"/admin/library/imports/{import_id}",
            headers=operator.auth,
            json={"email_type": "vibes"},
        )
        accepted = client.patch(
            f"/admin/library/imports/{import_id}",
            headers=operator.auth,
            json={"email_type": "promotion", "why_it_works": "A better principle."},
        )

        assert refused.status_code == 422
        assert "must be one of" in refused.json()["detail"]
        # And a correct answer in other words is kept, not refused.
        assert accepted.status_code == 200
        assert accepted.json()["email_type"] == "sale"
        assert accepted.json()["why_it_works"] == "A better principle."
    finally:
        remove(import_id)


def test_approving_a_ready_import_puts_it_in_the_library() -> None:
    client, operator = an_operator("op5")
    import_id = an_import()
    try:
        answer = client.post(
            f"/admin/library/imports/{import_id}/approve", headers=operator.auth
        )

        assert answer.status_code == 200, answer.text
        body = answer.json()
        assert body["status"] == "approved"
        assert body["approved_slug"].startswith("testbrand-sale")

        # And it is a reference with a spec, which is what the library was
        # short of: six of the first fourteen had one.
        overview = client.get("/admin/library/overview", headers=operator.auth).json()
        assert overview["with_spec"] >= 1
    finally:
        settings = Settings(env="test", log_level="WARNING")
        with owner_session(settings) as session:
            row = session.get(LibraryImport, import_id)
            if row is not None and row.approved_slug:
                from sendox_api.services import templates

                templates.remove(session, row.approved_slug)
        remove(import_id)


def test_an_import_that_is_not_ready_cannot_be_approved() -> None:
    client, operator = an_operator("op6")
    import_id = an_import(status=ImportStatus.FAILED)
    try:
        answer = client.post(
            f"/admin/library/imports/{import_id}/approve", headers=operator.auth
        )

        assert answer.status_code == 409
    finally:
        remove(import_id)
