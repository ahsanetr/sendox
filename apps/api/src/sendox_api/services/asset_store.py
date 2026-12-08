"""Where the images we make are kept.

Until now: the local filesystem, served back by two FastAPI routes. That worked
on a laptop and cannot work on Railway, where a service's filesystem is
ephemeral — only `chroma`, `Postgres` and `Redis` have volumes, so every deploy
of `api` or `worker` would silently discard every darkened hero and every
uploaded library image, leaving `<img>` tags pointing at 404s in email that has
already been sent.

So in production this is S3, and the URL stored on the row is the object's
public URL. Two consequences worth stating:

**Objects are world-readable, by necessity.** A mail client fetches an image
months after the send, from a machine we have never seen, with no session. A
signed URL expires; an image in an email does not. The bucket policy therefore
allows anonymous `s3:GetObject` on `/*` and nothing else — no `ListBucket`, so
the set of a brand's images cannot be enumerated by a stranger.

**Keys are tenant-prefixed** — `assets/<tenant_id>/<name>` — even though the
names are content hashes and would collide harmlessly. Two reasons. Deleting a
workspace becomes deleting a prefix, which is one call rather than a join
against every other tenant's rows. And a content-addressed shared file is a
file that two workspaces both believe they own: deleting it for one breaks the
other's rendered email, which is exactly the trap the deletion audit found.

**No credentials means local disk.** A laptop should not need an AWS account to
run the stack, so `configured()` is false and everything falls back to
`assets_dir` with the existing serving routes. That is the same shape as
Sentry's empty-DSN case: the development path stays silent and free.
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

import structlog

from sendox_api.config import Settings

log = structlog.get_logger(__name__)

# Derived images never change under a given name — the name contains a hash of
# the source — so they may be cached for a year. This is the header S3 serves.
IMMUTABLE_CACHE = "public, max-age=31536000, immutable"

# Library images can be replaced under the same slug by an operator, so they
# get a day rather than a year.
LIBRARY_CACHE = "public, max-age=86400"


def configured(settings: Settings) -> bool:
    """Whether S3 is set up. False on a laptop, and that is fine."""
    return bool(
        settings.assets_s3_bucket
        and settings.assets_aws_access_key_id
        and settings.assets_aws_secret_access_key
    )


def asset_key(tenant_id: uuid.UUID, name: str) -> str:
    """Where one workspace's derived image lives."""
    return f"assets/{tenant_id}/{name}"


def library_key(filename: str) -> str:
    """The shared library is not workspace-owned, so it has no tenant prefix.

    Its entries are brand-neutral by construction — that is what makes them
    reference material rather than someone's artwork — so they outlive the
    workspace that contributed them.
    """
    return f"library/{filename}"


def prefix_for(tenant_id: uuid.UUID) -> str:
    """Everything belonging to one workspace, for a purge."""
    return f"assets/{tenant_id}/"


def public_url(settings: Settings, key: str) -> str:
    """The URL that goes in an email.

    Built from a setting rather than from the bucket and region so that putting
    CloudFront in front of the bucket later is one variable, not a migration of
    every stored URL. (Which matters here: Sydney to a European inbox is the
    long way round, and these URLs are already inside sent mail.)
    """
    base = (settings.assets_public_base_url or "").rstrip("/")
    if not base:
        base = f"https://{settings.assets_s3_bucket}.s3.{settings.assets_s3_region}.amazonaws.com"
    return f"{base}/{key}"


def _client(settings: Settings) -> Any:
    """`Any` because boto3 ships no type stubs and `boto3-stubs` is a large
    dependency to add for one call site. `backup.py` does the same."""
    import boto3

    # Its own credentials. The SES key and the backup key are also in this
    # process's environment; neither should be able to write brand images, and
    # this one must not be able to send mail or delete a backup.
    return boto3.client(
        "s3",
        region_name=settings.assets_s3_region,
        aws_access_key_id=settings.assets_aws_access_key_id,
        aws_secret_access_key=settings.assets_aws_secret_access_key,
    )


def put(
    settings: Settings,
    key: str,
    data: bytes,
    *,
    content_type: str = "image/jpeg",
    cache_control: str = IMMUTABLE_CACHE,
) -> str:
    """Store the bytes and return the URL to serve them from.

    Falls back to the local directory when S3 is not configured, so the caller
    does not branch and development keeps working unchanged.
    """
    if not configured(settings):
        return _put_local(settings, key, data)

    _client(settings).put_object(
        Bucket=settings.assets_s3_bucket,
        Key=key,
        Body=data,
        ContentType=content_type,
        CacheControl=cache_control,
        # No ACL argument: the bucket has Object Ownership set to bucket-owner
        # enforced, so ACLs are disabled and passing one is an error. Public
        # read comes from the bucket policy instead.
    )
    log.info("assets.stored", key=key, bytes=len(data))
    return public_url(settings, key)


def _put_local(settings: Settings, key: str, data: bytes) -> str:
    """Development: the last path segment, in `assets_dir`.

    Only the basename, because the serving routes match a filename pattern and
    a key with slashes in it would be a directory traversal away from being a
    file server. The prefix is what S3 needs; locally the flat directory is
    what the routes already expect.
    """
    name = key.rsplit("/", 1)[-1]
    directory = Path(settings.assets_dir)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / name).write_bytes(data)
    served = "/library/" if key.startswith("library/") else "/assets/"
    return f"{served}{name}"


def fetch(settings: Settings, key: str) -> bytes | None:
    """The bytes behind a key, or None if nothing is there.

    `put` is one-way for everything that came before this: an email's images
    are fetched by the recipient's mail client from a public URL, so nothing
    needed to read them back. QA screenshots are different — they are ours,
    they are nobody's business but the workspace's, and so they are served by
    the API rather than from a public bucket URL. That needs a read.
    """
    if not configured(settings):
        name = key.rsplit("/", 1)[-1]
        path = Path(settings.assets_dir) / name
        try:
            return path.read_bytes()
        except OSError:
            return None
    try:
        answer = _client(settings).get_object(Bucket=settings.assets_s3_bucket, Key=key)
        return bytes(answer["Body"].read())
    except Exception as exc:  # noqa: BLE001 — boto3's ClientError covers a missing
        # key, a denied bucket and a broken credential, and none of them should
        # stop a review card from loading.
        log.info("assets.not_fetched", key=key, why=str(exc)[:120])
        return None


def delete(settings: Settings, key: str) -> bool:
    """Remove one object. True when S3 handled it.

    Absent is success: a purge that fails because something was already gone is
    a purge that cannot be retried, and every delete here has to be idempotent.
    """
    if not configured(settings):
        name = key.rsplit("/", 1)[-1]
        path = Path(settings.assets_dir) / name
        path.unlink(missing_ok=True)
        return False

    _client(settings).delete_object(Bucket=settings.assets_s3_bucket, Key=key)
    return True


def delete_prefix(settings: Settings, prefix: str) -> int:
    """Remove everything under a prefix. Returns how many objects went.

    This is a workspace purge: `delete_prefix(settings, prefix_for(tenant))`.
    Paginated because a brand with a large catalogue can exceed the
    thousand-key page, and `delete_objects` takes a thousand at a time.
    """
    if not configured(settings):
        return 0

    client = _client(settings)
    removed = 0
    pages = client.get_paginator("list_objects_v2").paginate(
        Bucket=settings.assets_s3_bucket, Prefix=prefix
    )
    for page in pages:
        keys = [{"Key": item["Key"]} for item in page.get("Contents", [])]
        if not keys:
            continue
        for batch in (keys[i : i + 1000] for i in range(0, len(keys), 1000)):
            client.delete_objects(Bucket=settings.assets_s3_bucket, Delete={"Objects": batch})
            removed += len(batch)

    log.info("assets.prefix_deleted", prefix=prefix, objects=removed)
    return removed


def exists(settings: Settings, key: str) -> bool:
    """Whether an object is already there, so an upload can be skipped."""
    if not configured(settings):
        return (Path(settings.assets_dir) / key.rsplit("/", 1)[-1]).is_file()
    try:
        _client(settings).head_object(Bucket=settings.assets_s3_bucket, Key=key)
        return True
    except Exception:  # noqa: BLE001 - any failure here means "upload it"
        return False


__all__ = [
    "IMMUTABLE_CACHE",
    "LIBRARY_CACHE",
    "asset_key",
    "configured",
    "delete",
    "delete_prefix",
    "exists",
    "library_key",
    "prefix_for",
    "public_url",
    "put",
]
