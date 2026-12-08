"""Where images go, and what a workspace purge will be able to find.

Two things are worth testing without reaching for AWS. The key layout, because
it is what makes a workspace purge a prefix delete rather than a join against
every other tenant's rows — and the local fallback, because a laptop runs the
stack with no credentials and that path must keep working.

The S3 calls themselves are tested against a stub client rather than a mocked
`boto3`: what matters is the arguments we send (no ACL, the right cache header,
the right key), and a stub records those where a mock would only confirm a call
happened.
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

import pytest

from sendox_api.config import Settings
from sendox_api.services import asset_store

TENANT = uuid.UUID("11111111-2222-3333-4444-555555555555")
OTHER = uuid.UUID("99999999-8888-7777-6666-555555555555")


def local_settings(tmp_path: Path) -> Settings:
    """No credentials: the development path."""
    return Settings(env="test", log_level="WARNING", assets_dir=str(tmp_path))  # type: ignore[arg-type]


def s3_settings(tmp_path: Path) -> Settings:
    return Settings(  # type: ignore[arg-type]
        env="test",
        log_level="WARNING",
        assets_dir=str(tmp_path),
        assets_s3_bucket="sendox-assets",
        assets_s3_region="ap-southeast-2",
        assets_aws_access_key_id="test-key-id",
        assets_aws_secret_access_key="test-secret",
        assets_public_base_url="https://sendox-assets.s3.ap-southeast-2.amazonaws.com",
    )


class StubS3:
    """Records what it was asked to do, in the shape boto3 would accept."""

    def __init__(self, contents: list[str] | None = None) -> None:
        self.puts: list[dict[str, Any]] = []
        self.deleted: list[str] = []
        self.batch_deleted: list[str] = []
        self._contents = contents or []

    def put_object(self, **kwargs: Any) -> None:
        self.puts.append(kwargs)

    def delete_object(self, **kwargs: Any) -> None:
        self.deleted.append(kwargs["Key"])

    def delete_objects(self, **kwargs: Any) -> None:
        self.batch_deleted.extend(o["Key"] for o in kwargs["Delete"]["Objects"])

    def head_object(self, **kwargs: Any) -> None:
        if kwargs["Key"] not in self._contents:
            raise RuntimeError("404")

    def get_object(self, **kwargs: Any) -> Any:
        if kwargs["Key"] not in self._contents:
            raise RuntimeError("NoSuchKey")

        class Body:
            def read(self) -> bytes:
                return b"the bytes behind the key"

        return {"Body": Body()}

    def get_paginator(self, _name: str) -> Any:
        contents = self._contents

        class Paginator:
            def paginate(self, **kwargs: Any) -> list[dict[str, Any]]:
                prefix = kwargs.get("Prefix", "")
                hits = [{"Key": k} for k in contents if k.startswith(prefix)]
                return [{"Contents": hits}] if hits else [{}]

        return Paginator()


@pytest.fixture
def stub(monkeypatch: pytest.MonkeyPatch) -> StubS3:
    client = StubS3()
    monkeypatch.setattr(asset_store, "_client", lambda _s: client)
    return client


# ------------------------------------------------------------- key layout


def test_assets_are_keyed_by_workspace() -> None:
    """The prefix is what makes a purge one call instead of a reference count."""
    key = asset_store.asset_key(TENANT, "abc123-bottom.jpg")
    assert key == f"assets/{TENANT}/abc123-bottom.jpg"


def test_two_workspaces_never_share_a_key_for_the_same_image() -> None:
    """The audit's trap: a content-addressed shared file is one that two
    workspaces both believe they own, so deleting it for one breaks the other."""
    name = "same-content-hash-bottom.jpg"
    assert asset_store.asset_key(TENANT, name) != asset_store.asset_key(OTHER, name)


def test_the_purge_prefix_covers_exactly_one_workspace() -> None:
    prefix = asset_store.prefix_for(TENANT)
    assert asset_store.asset_key(TENANT, "x.jpg").startswith(prefix)
    assert not asset_store.asset_key(OTHER, "x.jpg").startswith(prefix)


def test_library_keys_carry_no_tenant() -> None:
    """Library entries are brand-neutral and outlive the workspace that
    contributed them, so they must not be inside anyone's purge prefix."""
    key = asset_store.library_key("farsdag-sale.png")
    assert key == "library/farsdag-sale.png"
    assert not key.startswith("assets/")


# ---------------------------------------------------------------- the URL


def test_public_url_uses_the_configured_origin(tmp_path: Path) -> None:
    """One variable, so a CDN can be added without rewriting sent email."""
    url = asset_store.public_url(s3_settings(tmp_path), "assets/x/y.jpg")
    assert url == "https://sendox-assets.s3.ap-southeast-2.amazonaws.com/assets/x/y.jpg"


def test_public_url_falls_back_to_the_bucket_and_region(tmp_path: Path) -> None:
    settings = s3_settings(tmp_path)
    settings.assets_public_base_url = None
    assert asset_store.public_url(settings, "a/b.jpg") == (
        "https://sendox-assets.s3.ap-southeast-2.amazonaws.com/a/b.jpg"
    )


# ------------------------------------------------------------------- put


def test_put_sends_no_acl(tmp_path: Path, stub: StubS3) -> None:
    """Object Ownership is bucket-owner-enforced, so ACLs are disabled and
    passing one is an error rather than a no-op."""
    asset_store.put(s3_settings(tmp_path), "assets/t/a.jpg", b"bytes")
    assert "ACL" not in stub.puts[0]


def test_put_sets_the_content_type_and_cache_header(tmp_path: Path, stub: StubS3) -> None:
    asset_store.put(
        s3_settings(tmp_path),
        "library/x.png",
        b"bytes",
        content_type="image/png",
        cache_control=asset_store.LIBRARY_CACHE,
    )
    sent = stub.puts[0]
    assert sent["ContentType"] == "image/png"
    assert sent["CacheControl"] == asset_store.LIBRARY_CACHE
    assert sent["Key"] == "library/x.png"


def test_derived_images_are_cached_for_a_year_by_default(tmp_path: Path, stub: StubS3) -> None:
    """They are named by a hash of their source, so they cannot change."""
    asset_store.put(s3_settings(tmp_path), "assets/t/a.jpg", b"bytes")
    assert stub.puts[0]["CacheControl"] == asset_store.IMMUTABLE_CACHE
    assert "immutable" in asset_store.IMMUTABLE_CACHE


def test_put_returns_the_public_url(tmp_path: Path, stub: StubS3) -> None:
    url = asset_store.put(s3_settings(tmp_path), "assets/t/a.jpg", b"bytes")
    assert url.startswith("https://sendox-assets.s3.")
    assert url.endswith("/assets/t/a.jpg")


# -------------------------------------------------------- local fallback


def test_no_credentials_means_local_disk(tmp_path: Path) -> None:
    """A laptop must run the stack without an AWS account."""
    settings = local_settings(tmp_path)
    assert asset_store.configured(settings) is False

    url = asset_store.put(settings, asset_store.asset_key(TENANT, "a-bottom.jpg"), b"bytes")
    assert url == "/assets/a-bottom.jpg"
    assert (tmp_path / "a-bottom.jpg").read_bytes() == b"bytes"


def test_locally_the_key_is_flattened_to_a_basename(tmp_path: Path) -> None:
    """The serving routes match a filename pattern; a key with slashes in it is
    a directory traversal away from being a file server."""
    settings = local_settings(tmp_path)
    asset_store.put(settings, "assets/../../etc/passwd", b"bytes")
    assert (tmp_path / "passwd").is_file()
    assert not (tmp_path.parent / "passwd").exists()


def test_library_keys_serve_from_the_library_path_locally(tmp_path: Path) -> None:
    settings = local_settings(tmp_path)
    url = asset_store.put(settings, asset_store.library_key("x.png"), b"bytes")
    assert url == "/library/x.png"


def test_partial_credentials_are_not_configured(tmp_path: Path) -> None:
    """A half-set bucket must fall back rather than fail at the first upload."""
    settings = local_settings(tmp_path)
    settings.assets_s3_bucket = "sendox-assets"
    assert asset_store.configured(settings) is False


# ---------------------------------------------------------------- delete


def test_delete_removes_one_object(tmp_path: Path, stub: StubS3) -> None:
    assert asset_store.delete(s3_settings(tmp_path), "assets/t/a.jpg") is True
    assert stub.deleted == ["assets/t/a.jpg"]


def test_deleting_something_absent_is_not_an_error(tmp_path: Path) -> None:
    """Every delete has to be idempotent or the purge cannot be retried."""
    asset_store.delete(local_settings(tmp_path), "assets/t/never-existed.jpg")


def test_delete_prefix_removes_only_that_workspace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mine = [f"assets/{TENANT}/a.jpg", f"assets/{TENANT}/b.jpg"]
    theirs = [f"assets/{OTHER}/c.jpg"]
    library = ["library/shared.png"]
    client = StubS3(contents=mine + theirs + library)
    monkeypatch.setattr(asset_store, "_client", lambda _s: client)

    removed = asset_store.delete_prefix(s3_settings(tmp_path), asset_store.prefix_for(TENANT))

    assert removed == 2
    assert sorted(client.batch_deleted) == sorted(mine)
    assert all(k not in client.batch_deleted for k in theirs + library)


def test_delete_prefix_on_an_empty_prefix_removes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = StubS3(contents=[])
    monkeypatch.setattr(asset_store, "_client", lambda _s: client)
    assert asset_store.delete_prefix(s3_settings(tmp_path), asset_store.prefix_for(TENANT)) == 0


def test_exists_reports_what_is_there(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    client = StubS3(contents=["assets/t/a.jpg"])
    monkeypatch.setattr(asset_store, "_client", lambda _s: client)
    settings = s3_settings(tmp_path)
    assert asset_store.exists(settings, "assets/t/a.jpg") is True
    assert asset_store.exists(settings, "assets/t/missing.jpg") is False


def test_a_stored_image_can_be_read_back_on_a_laptop(tmp_path: Path) -> None:
    """The QA screenshots are served by the API, which means reading them back.

    Everything stored before them was fetched by a recipient's mail client
    from a public URL, so nothing needed this direction.
    """
    settings = local_settings(tmp_path)
    key = asset_store.asset_key(TENANT, "review-abc123abc123-r1-600.png")
    asset_store.put(settings, key, b"a photograph", content_type="image/png")

    assert asset_store.fetch(settings, key) == b"a photograph"


def test_fetching_something_that_was_never_stored_is_none_not_an_error(tmp_path: Path) -> None:
    settings = local_settings(tmp_path)

    assert asset_store.fetch(settings, asset_store.asset_key(TENANT, "nothing.png")) is None


def test_fetching_from_the_bucket_asks_for_the_key_it_was_given(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = s3_settings(tmp_path)
    key = asset_store.asset_key(TENANT, "review-abc123abc123-r1-600.png")
    stub = StubS3(contents=[key])
    monkeypatch.setattr(asset_store, "_client", lambda _settings: stub)

    assert asset_store.fetch(settings, key) == b"the bytes behind the key"
    assert asset_store.fetch(settings, asset_store.asset_key(OTHER, "x.png")) is None


# ------------------------------------------- serving one workspace's QA shots


def test_a_qa_screenshot_is_served_to_its_own_workspace_and_to_nobody_else(
    client: Any, settings: Settings
) -> None:
    """The route rebuilds the key from the workspace in the path.

    These are photographs of drafts — unapproved copy, prices, an offer that
    has not run — so the question is not only "can the owner see it" but
    "does the same filename reach another workspace". It must not: the key is
    rebuilt from the authenticated workspace rather than taken from the
    caller, so an identical filename is a different object per tenant.
    """
    from tests.helpers import first_workspace, register_and_verify

    mine = register_and_verify(client, prefix="shots-mine", workspace_name="Mine")
    theirs = register_and_verify(client, prefix="shots-theirs", workspace_name="Theirs")
    my_workspace = first_workspace(client, mine)["id"]
    their_workspace = first_workspace(client, theirs)["id"]

    name = f"review-{uuid.UUID(my_workspace).hex[:12]}-abcdef123456-r1-600.png"
    key = asset_store.asset_key(uuid.UUID(my_workspace), name)
    asset_store.put(settings, key, b"\x89PNG a photograph", content_type="image/png")

    try:
        served = client.get(
            f"/workspaces/{my_workspace}/review-shots/{name}", headers=mine.auth
        )
        assert served.status_code == 200
        assert served.headers["content-type"] == "image/png"
        # Private: one workspace's draft must not sit in a shared cache.
        assert "private" in served.headers["cache-control"]

        # The same name asked for under another workspace. With no bucket the
        # file is one flat basename on disk, so this is the request that used
        # to return 200 — the route rebuilds the name from the session and
        # refuses it.
        theirs_asked = client.get(
            f"/workspaces/{their_workspace}/review-shots/{name}", headers=theirs.auth
        )
        assert theirs_asked.status_code == 404

        # And a member of one workspace cannot read another's by path.
        crossed = client.get(
            f"/workspaces/{my_workspace}/review-shots/{name}", headers=theirs.auth
        )
        assert crossed.status_code in (403, 404)
    finally:
        asset_store.delete(settings, key)


def test_a_name_that_is_not_a_review_shot_is_not_served(client: Any, settings: Settings) -> None:
    """A filename is matched, never trusted: `..` in a segment is how a file
    server becomes a filesystem browser."""
    from tests.helpers import first_workspace, register_and_verify

    owner = register_and_verify(client, prefix="shots-bad", workspace_name="Bad names")
    workspace = first_workspace(client, owner)["id"]

    prefix = uuid.UUID(workspace).hex[:12]
    for name in (
        "passwd",
        "review-zzz-r1-600.png",
        f"review-{prefix}-abcdef123456-r1-900.png",
        # A well-formed name belonging to somebody else.
        "review-000000000000-abcdef123456-r1-600.png",
    ):
        answer = client.get(
            f"/workspaces/{workspace}/review-shots/{name}", headers=owner.auth
        )
        assert answer.status_code == 404, name


def test_a_qa_screenshot_needs_a_session(client: Any) -> None:
    answer = client.get(
        "/workspaces/00000000-0000-0000-0000-000000000000/review-shots/"
        "review-abcdef123456-r1-600.png"
    )
    assert answer.status_code in (401, 403)
