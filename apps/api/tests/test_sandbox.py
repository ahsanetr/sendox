"""Sandbox workspaces and the shared template library.

Most of this file is about the one claim that matters: a workspace built from
a brand's public pages cannot email anybody. That brand was never asked, and
the gap between "we read your shop to test a layout engine" and "we emailed
your customers" is the whole difference between a study and an abuse — so it
is enforced in the send guard and proved here, not left to the UI omitting a
button.

The rest covers the URL parsing, because that value becomes the base of
outbound requests to somebody else's server.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
import sqlalchemy
from sqlalchemy import text

from sendox_api.config import Settings
from sendox_api.db import global_session
from sendox_api.models import EmailTemplate, Tenant
from sendox_api.services import public_brand, sandbox, sender, templates
from sendox_api.services.sender import CannotSend

# ------------------------------------------------------------ the send guard


class FakeSession:
    """Just enough session for `plan` to reach its first guard."""

    def __init__(self, tenant: Tenant | None) -> None:
        self.tenant = tenant

    def get(self, model: type, _id: Any) -> Any:
        return self.tenant if model is Tenant else None


def sandbox_tenant(**overrides: Any) -> Tenant:
    base: dict[str, Any] = {
        "id": uuid.uuid4(),
        "name": "Someone Else's Brand",
        "slug": f"sandbox-{uuid.uuid4().hex[:8]}",
        "sandbox": True,
        "source_url": "https://example.com",
    }
    return Tenant(**(base | overrides))


def test_a_sandbox_workspace_cannot_send(settings: Settings) -> None:
    """The claim this feature rests on."""
    tenant = sandbox_tenant()
    with pytest.raises(CannotSend) as raised:
        sender.plan(settings, FakeSession(tenant), tenant.id, uuid.uuid4())  # type: ignore[arg-type]
    assert "sandbox" in str(raised.value).lower()


def test_the_refusal_says_why_rather_than_blaming_the_domain() -> None:
    """The sandbox check runs before the message and domain are loaded.

    Otherwise the first complaint is "no verified sending domain", which is
    true, beside the point, and sends somebody off to configure DNS for a
    workspace that must never send however much DNS it has.
    """
    settings = Settings(env="test")
    tenant = sandbox_tenant()
    with pytest.raises(CannotSend) as raised:
        sender.plan(settings, FakeSession(tenant), tenant.id, uuid.uuid4())  # type: ignore[arg-type]
    message = str(raised.value).lower()
    assert "never agreed to be emailed" in message
    assert "domain" not in message


def test_a_normal_workspace_is_not_blocked_by_this_guard(settings: Settings) -> None:
    """The guard must not be a switch that quietly stops every send."""
    tenant = sandbox_tenant(sandbox=False, source_url=None)
    with pytest.raises(CannotSend) as raised:
        sender.plan(settings, FakeSession(tenant), tenant.id, uuid.uuid4())  # type: ignore[arg-type]
    # It fails for the ordinary reason — no such message — not the sandbox one.
    assert "sandbox" not in str(raised.value).lower()


def test_a_missing_tenant_does_not_open_the_gate(settings: Settings) -> None:
    """A lookup that returns nothing must not be read as "not a sandbox"."""
    with pytest.raises(CannotSend):
        sender.plan(settings, FakeSession(None), uuid.uuid4(), uuid.uuid4())  # type: ignore[arg-type]


# --------------------------------------------------------- the URL it fetches


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("gymshark.com", "https://gymshark.com"),
        ("https://gymshark.com", "https://gymshark.com"),
        ("http://gymshark.com/collections/all", "https://gymshark.com"),
        ("  WWW.Allbirds.COM  ", "https://www.allbirds.com"),
    ],
)
def test_a_typed_address_becomes_an_origin(raw: str, expected: str) -> None:
    assert public_brand.normalise_url(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "   ",
        "not a url",
        "localhost",
        "localhost:8000",
        "127.0.0.1",
        "10.0.0.5",
        "192.168.1.1",
        "172.16.0.1",
        "169.254.169.254",  # cloud metadata, the classic SSRF target
        "file:///etc/passwd",
        "ftp://example.com",
        "thing.local",
    ],
)
def test_an_address_that_is_not_a_public_website_is_refused(raw: str) -> None:
    """This value becomes the base of outbound requests, so "whatever was
    typed" is not good enough — a malformed host is a request to somewhere
    unintended, and a private one is a request to ourselves."""
    with pytest.raises(public_brand.CannotIngest):
        public_brand.normalise_url(raw)


def test_a_brand_name_is_guessed_from_the_domain() -> None:
    assert public_brand.brand_name_from("https://www.northpeak-outdoor.com") == "Northpeak Outdoor"
    assert public_brand.brand_name_from("https://allbirds.com") == "Allbirds"


# ------------------------------------------------------ reading a catalogue


def product(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": 123,
        "title": "Cadair Hardshell",
        "handle": "cadair-hardshell",
        "body_html": "<p>Three-layer shell with <b>taped</b> seams.</p>",
        "product_type": "Jackets",
        "vendor": "Northpeak",
        "tags": "waterproof, winter",
        "variants": [{"price": "245.00"}],
        "images": [{"src": "https://shop.test/cadair.jpg"}],
    }
    return base | overrides


def test_a_price_survives_shopifys_string_decimals() -> None:
    price, _ = public_brand._first_variant_price(product())
    assert price == pytest.approx(245.00)


def test_a_product_with_no_usable_price_is_not_guessed_at() -> None:
    assert public_brand._first_variant_price(product(variants=[{"price": None}]))[0] is None
    assert public_brand._first_variant_price(product(variants=[]))[0] is None
    assert public_brand._first_variant_price(product(variants="nonsense"))[0] is None


def test_description_html_becomes_readable_text() -> None:
    assert public_brand.plain_text(product()["body_html"]) == "Three-layer shell with taped seams."
    assert public_brand.plain_text("") is None
    assert public_brand.plain_text(None) is None


def test_an_empty_catalogue_is_a_note_not_an_exception() -> None:
    """A shop that is not on Shopify still has writing worth reading, and the
    Design Agent already copes with no products."""
    empty = public_brand.Catalogue(note="no public catalogue")
    assert len(empty) == 0
    assert empty.note


# ---------------------------------------------------------- the progress view


def test_progress_is_six_stages_in_running_order() -> None:
    keys = [key for key, _ in sandbox.STAGE_ORDER]
    assert keys == ["catalogue", "pages", "analysis", "draft", "render", "validation"]


def test_nothing_done_is_not_finished() -> None:
    report = sandbox.Progress(
        stages=[sandbox.Stage(k, lbl, False, "") for k, lbl in sandbox.STAGE_ORDER],
        message_id=None,
    )
    assert not report.finished
    assert report.done_count == 0


def test_every_stage_done_is_finished() -> None:
    report = sandbox.Progress(
        stages=[sandbox.Stage(k, lbl, True, "") for k, lbl in sandbox.STAGE_ORDER],
        message_id=uuid.uuid4(),
    )
    assert report.finished
    assert report.done_count == len(sandbox.STAGE_ORDER)


# ------------------------------------------------------- the template library


def test_every_archetype_is_complete() -> None:
    """A template with no pitfall is a brochure. The failure mode is most of
    the value of writing these down at all."""
    for spec in templates.ARCHETYPES:
        for field in ("slug", "name", "goal", "when_to_use", "pitfall", "layout_id"):
            assert str(spec[field]).strip(), f"{spec['slug']} has an empty {field}"
        assert spec["subject_examples"], f"{spec['slug']} has no example subjects"
        assert spec["structure"], f"{spec['slug']} has no structure"


def test_archetype_slugs_are_unique() -> None:
    slugs = [spec["slug"] for spec in templates.ARCHETYPES]
    assert len(slugs) == len(set(slugs))


def test_every_archetype_points_at_a_real_layout() -> None:
    """`layout_id` is the pointer from an idea to the thing that can build it.
    One that names a layout the Design Agent does not have is a dead end."""
    from sendox_api.services import email_layouts

    known = {row["id"] for row in email_layouts.catalogue()}
    for spec in templates.ARCHETYPES:
        assert spec["layout_id"] in known, f"{spec['slug']} points at {spec['layout_id']}"


def test_the_library_is_not_tenant_scoped() -> None:
    """Deliberate, and the reason is that these rows are ours rather than any
    brand's. The RLS coverage test enumerates TenantScoped models, so this
    records why this one is absent from it."""
    from sendox_api.models import TenantScoped

    assert not issubclass(EmailTemplate, TenantScoped)
    assert not hasattr(EmailTemplate, "tenant_id")


def test_the_application_role_cannot_write_templates(settings: Settings) -> None:
    """The schema grants sendox_app arwd on every new table by default, so the
    migration revokes the write half explicitly. Without the REVOKE a tenant
    session could rewrite the library for everybody."""
    try:
        with global_session(settings) as session:
            session.execute(text("SELECT 1 FROM email_templates LIMIT 1"))
    except sqlalchemy.exc.SQLAlchemyError:
        pytest.skip("Postgres not running — start it with `make up`")

    with pytest.raises(sqlalchemy.exc.ProgrammingError), global_session(settings) as session:
        session.execute(text("DELETE FROM email_templates"))


def test_the_application_role_can_read_templates(settings: Settings) -> None:
    """Seeds first, because a fresh database has no library.

    The earlier version asserted against whatever happened to be in the
    developer's database and passed only because it had been seeded by hand.
    CI builds Postgres from the migrations, which create the table and no
    rows, so it failed there — the same mistake as the RLS test that read
    the laptop instead of the contract. A test that needs state creates it.
    """
    from sendox_api.db import get_sessionmaker

    try:
        with get_sessionmaker(settings)() as owner:
            templates.sync(owner)
            owner.commit()
        with global_session(settings) as session:
            rows = templates.catalogue(session)
    except sqlalchemy.exc.SQLAlchemyError:
        pytest.skip("Postgres not running — start it with `make up`")

    assert len(rows) >= len(templates.ARCHETYPES)
    assert {row.slug for row in rows} >= {str(a["slug"]) for a in templates.ARCHETYPES}


def test_syncing_twice_changes_nothing_the_second_time(settings: Settings) -> None:
    """Editorial rows get rewritten as the writing improves, so sync has to be
    safe to run on every deploy."""
    from sendox_api.db import get_sessionmaker

    try:
        with get_sessionmaker(settings)() as session:
            templates.sync(session)
            session.commit()
            added, updated = templates.sync(session)
            session.commit()
    except sqlalchemy.exc.SQLAlchemyError:
        pytest.skip("Postgres not running — start it with `make up`")

    assert (added, updated) == (0, 0)


# ------------------------------------------------- where the shop really is


@pytest.mark.parametrize(
    ("given", "landed", "expected"),
    [
        # The case this was written for: the same shop under its canonical name.
        ("https://allbirds.com", "https://www.allbirds.com/", "https://www.allbirds.com"),
        ("https://www.allbirds.com", "https://allbirds.com/", "https://allbirds.com"),
        ("https://shop.test", "https://shop.test/", "https://shop.test"),
        # A root redirect to a checkout host is not an invitation to crawl it.
        # gymshark.com really does answer with us.checkout.gymshark.com.
        ("https://gymshark.com", "https://us.checkout.gymshark.com/", "https://gymshark.com"),
        ("https://shop.test", "https://evil.test/", "https://shop.test"),
        ("https://shop.test", "https://cdn.shop.test/", "https://shop.test"),
    ],
)
def test_only_a_www_level_redirect_is_followed(
    monkeypatch: pytest.MonkeyPatch, given: str, landed: str, expected: str
) -> None:
    """Following a root redirect wherever it leads is how a crawler ends up
    reading a payment page, and "it told us to" is not a good enough reason
    to be there."""
    import asyncio

    class FakeResponse:
        url = landed

    class FakeClient:
        async def __aenter__(self) -> FakeClient:
            return self

        async def __aexit__(self, *_: object) -> None:
            return None

        async def get(self, *_: object, **__: object) -> FakeResponse:
            return FakeResponse()

    monkeypatch.setattr(public_brand.httpx, "AsyncClient", lambda **_: FakeClient())
    assert asyncio.run(public_brand.canonical_origin(given)) == expected


def test_an_unreachable_shop_keeps_the_address_it_was_given(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unreachable right now is not the same as wrong."""
    import asyncio

    import httpx as real_httpx

    class Failing:
        async def __aenter__(self) -> Failing:
            return self

        async def __aexit__(self, *_: object) -> None:
            return None

        async def get(self, *_: object, **__: object) -> object:
            raise real_httpx.ConnectError("down")

    monkeypatch.setattr(public_brand.httpx, "AsyncClient", lambda **_: Failing())
    assert asyncio.run(public_brand.canonical_origin("https://shop.test")) == "https://shop.test"


def test_every_template_column_is_writable_except_its_slug() -> None:
    """`upsert` silently drops anything not in EDITABLE, and it was missing
    `kind`, `image_url` and `notes` — so uploads stored the file, wrote the
    row, and left the design invisible and uncategorised with no error
    anywhere. Pinning the list against the model means the next column added
    cannot repeat it."""
    from sendox_api.models import EmailTemplate
    from sendox_api.services.templates import EDITABLE

    managed = {"id", "slug", "created_at", "updated_at"}
    columns = {c.name for c in EmailTemplate.__table__.columns} - managed
    assert columns == set(EDITABLE), f"not writable: {sorted(columns - set(EDITABLE))}"


def test_upsert_actually_stores_an_image_and_a_kind(settings: Settings) -> None:
    """The behaviour the missing fields broke, end to end."""
    from sendox_api.db import get_sessionmaker
    from sendox_api.services import templates

    try:
        with get_sessionmaker(settings)() as session:
            templates.upsert(
                session,
                "editable-probe",
                {"name": "Probe", "kind": "reference", "image_url": "/x.webp", "notes": "anatomy"},
            )
            session.commit()
            row = next(r for r in templates.catalogue(session) if r.slug == "editable-probe")
            stored = (row.kind, row.image_url, row.notes)
            templates.remove(session, "editable-probe")
            session.commit()
    except sqlalchemy.exc.SQLAlchemyError:
        pytest.skip("Postgres not running — start it with `make up`")

    assert stored == ("reference", "/x.webp", "anatomy")


def test_an_unknown_field_is_refused_rather_than_ignored(settings: Settings) -> None:
    """Silence here already cost one round of "the upload does nothing": three
    fields were missing from EDITABLE and every upload dropped them without
    an error anywhere."""
    from sendox_api.db import get_sessionmaker
    from sendox_api.services import templates

    try:
        with (
            get_sessionmaker(settings)() as session,
            pytest.raises(templates.NotEditable) as raised,
        ):
            templates.upsert(session, "whatever", {"name": "X", "colour": "red"})
    except sqlalchemy.exc.SQLAlchemyError:
        pytest.skip("Postgres not running — start it with `make up`")

    assert "colour" in str(raised.value)
    # And it says what it would have accepted.
    assert "image_url" in str(raised.value)


def test_renaming_a_slug_is_refused_with_its_own_reason(settings: Settings) -> None:
    """The field somebody will actually try: it is on every template object
    the API returns, so spreading one back into an edit is the obvious move."""
    from sendox_api.db import get_sessionmaker
    from sendox_api.services import templates

    try:
        with (
            get_sessionmaker(settings)() as session,
            pytest.raises(templates.NotEditable) as raised,
        ):
            templates.upsert(session, "launch", {"slug": "renamed", "name": "X"})
    except sqlalchemy.exc.SQLAlchemyError:
        pytest.skip("Postgres not running — start it with `make up`")

    message = str(raised.value)
    assert "slug cannot be changed" in message
    assert "Delete it and add it again" in message


def test_a_field_left_out_is_not_blanked(settings: Settings) -> None:
    """An edit form that submits only the fields it showed must not clear the
    ones it did not."""
    from sendox_api.db import get_sessionmaker
    from sendox_api.services import templates

    try:
        with get_sessionmaker(settings)() as session:
            templates.upsert(
                session, "keep-probe", {"name": "Before", "notes": "keep me", "goal": "g"}
            )
            session.commit()
            templates.upsert(session, "keep-probe", {"name": "After"})
            session.commit()
            row = next(r for r in templates.catalogue(session) if r.slug == "keep-probe")
            kept = (row.name, row.notes, row.goal)
            templates.remove(session, "keep-probe")
            session.commit()
    except sqlalchemy.exc.SQLAlchemyError:
        pytest.skip("Postgres not running — start it with `make up`")

    assert kept == ("After", "keep me", "g")
