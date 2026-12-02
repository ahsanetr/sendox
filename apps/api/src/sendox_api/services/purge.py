"""Deleting a workspace everywhere, not just from Postgres.

`DELETE FROM tenants` has always been complete *in Postgres* — all 22
tenant-scoped tables cascade, and an audit of `pg_constraint` found no table
carrying a `tenant_id` without that cascade. Everything outside Postgres was
left behind: the Chroma collection, the derived images, the rate-limit bucket,
the Celery results. That is how production reached 154 orphaned collections
against 5 live ones.

**The order is the whole design.** External references have to be collected
while the rows that name them still exist, and the rows have to be deleted
last:

1. Collect what lives elsewhere — the Celery task ids on `jobs`, and in
   local-disk mode the derived image filenames on `brand_assets`. Neither is
   derivable from the tenant id alone, and once the rows are gone the bytes
   are unreachable forever.
2. Delete the external data: the Chroma collection, the `assets/<tenant_id>/`
   prefix, the Redis keys, the Celery results.
3. Delete the Postgres rows, and let the cascade do the rest.

Reversing steps 2 and 3 is the trap: it leaves objects nothing points at,
which is exactly the state being cleaned up.

**Every step is idempotent**, because a purge that cannot be retried is a
purge that leaves a half-deleted workspace the first time anything times out.
An absent collection, a missing object and an already-deleted row are all
success.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from pathlib import Path

import structlog
from sqlalchemy import text

from sendox_api.clients import chroma
from sendox_api.config import Settings
from sendox_api.db import global_session, tenant_session
from sendox_api.services import asset_store

log = structlog.get_logger(__name__)

# Redis keys a workspace owns, as format strings. Listed rather than matched
# with a wildcard: `KEYS sendox:*<tenant>*` would be a blocking scan of the
# whole keyspace, and a pattern is one typo away from deleting another
# workspace's bucket.
REDIS_KEYS = ("sendox:ratelimit:ses:{tenant}",)


@dataclass
class External:
    """What lives outside Postgres, collected before any row is deleted."""

    collection: str
    asset_prefix: str
    redis_keys: list[str] = field(default_factory=list)
    task_ids: list[str] = field(default_factory=list)
    local_files: list[str] = field(default_factory=list)


@dataclass
class Removed:
    """What the purge actually removed, for the log and the caller."""

    tenant_id: str
    collection_dropped: bool = False
    vectors: int = 0
    objects: int = 0
    local_files: int = 0
    redis_keys: int = 0
    task_results: int = 0
    rows: int = 0

    def as_dict(self) -> dict[str, object]:
        return {
            "tenant_id": self.tenant_id,
            "collection_dropped": self.collection_dropped,
            "vectors": self.vectors,
            "objects": self.objects,
            "local_files": self.local_files,
            "redis_keys": self.redis_keys,
            "task_results": self.task_results,
            "rows": self.rows,
        }


def collect(settings: Settings, tenant_id: uuid.UUID) -> External:
    """Everything outside Postgres that this workspace owns.

    Most of it is derivable from the id alone — that is why the S3 keys are
    tenant-prefixed and the collection name is derived. The two that are not
    are read here, while the rows still exist.
    """
    found = External(
        collection=chroma.collection_name(tenant_id),
        asset_prefix=asset_store.prefix_for(tenant_id),
        redis_keys=[key.format(tenant=tenant_id) for key in REDIS_KEYS],
    )

    try:
        with tenant_session(settings, tenant_id) as session:
            found.task_ids = [
                str(row[0])
                for row in session.execute(
                    text("SELECT task_id FROM jobs WHERE task_id IS NOT NULL")
                )
            ]
            # Only needed when images are on local disk; on S3 the prefix
            # covers them. Collected anyway, because which backend is in use
            # is a deployment detail and this runs in both.
            if not asset_store.configured(settings):
                found.local_files = [
                    url.rsplit("/", 1)[-1].split("?")[0]
                    for (url,) in session.execute(
                        text("SELECT darkened_url FROM brand_assets WHERE darkened_url IS NOT NULL")
                    )
                    if url
                ]
    except Exception as exc:  # noqa: BLE001 - a purge must survive a gone workspace
        log.warning("purge.collect_failed", tenant=str(tenant_id), error=str(exc)[:200])

    return found


def purge(settings: Settings, tenant_id: uuid.UUID) -> Removed:
    """Remove a workspace from every store. Safe to run twice."""
    removed = Removed(tenant_id=str(tenant_id))
    external = collect(settings, tenant_id)

    # --- Chroma. Counted before dropping, so the log says what was removed
    # rather than that something was attempted.
    removed.vectors = chroma.count_if_exists(settings, tenant_id)
    had_collection = chroma.existing_collection(settings, tenant_id) is not None
    chroma.drop(settings, tenant_id)
    removed.collection_dropped = had_collection

    # --- Images. One prefix, which is the reason the keys carry the tenant:
    # a content-addressed shared file is one that two workspaces both believe
    # they own, and deleting it for one breaks the other's rendered email.
    try:
        removed.objects = asset_store.delete_prefix(settings, external.asset_prefix)
    except Exception as exc:  # noqa: BLE001
        log.warning("purge.assets_failed", tenant=str(tenant_id), error=str(exc)[:200])

    for name in external.local_files:
        try:
            path = Path(settings.assets_dir) / name
            if path.is_file():
                path.unlink()
                removed.local_files += 1
        except OSError:
            continue

    # --- Redis: the rate-limit bucket, and the Celery result for every job
    # this workspace ran. Results expire on their own after an hour, so this
    # is about not leaving a readable record of what somebody deleted.
    removed.redis_keys, removed.task_results = _purge_redis(settings, external)

    # --- Postgres last. The cascade covers all 22 tenant-scoped tables.
    removed.rows = _delete_rows(settings, tenant_id)

    log.info("purge.done", **removed.as_dict())
    return removed


def _purge_redis(settings: Settings, external: External) -> tuple[int, int]:
    try:
        import redis

        client = redis.Redis.from_url(settings.redis_url, socket_timeout=5)
    except Exception as exc:  # noqa: BLE001
        log.warning("purge.redis_unavailable", error=str(exc)[:200])
        return 0, 0

    keys = 0
    results = 0
    try:
        for key in external.redis_keys:
            keys += int(client.delete(key) or 0)
        # Celery stores a result per task id under this prefix.
        for task_id in external.task_ids:
            results += int(client.delete(f"celery-task-meta-{task_id}") or 0)
    except Exception as exc:  # noqa: BLE001
        log.warning("purge.redis_failed", error=str(exc)[:200])
    finally:
        client.close()
    return keys, results


def _delete_rows(settings: Settings, tenant_id: uuid.UUID) -> int:
    """Delete the workspace row. Returns 1, or 0 if it was already gone.

    A global session, because `tenants` carries no policy and this is the one
    operation that is legitimately about a workspace rather than inside one.
    """
    try:
        with global_session(settings) as session:
            # `rowcount` is not on the generic Result protocol, so it is
            # read via CursorResult. A plain DELETE always yields one.
            result = session.execute(
                text("DELETE FROM tenants WHERE id = :id"), {"id": str(tenant_id)}
            )
            return int(getattr(result, "rowcount", 0) or 0)
    except Exception as exc:
        log.warning("purge.rows_failed", tenant=str(tenant_id), error=str(exc)[:200])
        raise


def leftovers(settings: Settings, tenant_id: uuid.UUID) -> dict[str, object]:
    """What is still there. For the test, and for an operator checking a purge.

    Deliberately uses the non-creating Chroma lookup: asking whether a
    collection exists must not create one, or this reports a failure it caused.
    """
    objects = 0
    if asset_store.configured(settings):
        try:
            import boto3  # noqa: F401  (only to confirm the dependency is present)

            objects = _count_objects(settings, asset_store.prefix_for(tenant_id))
        except Exception:  # noqa: BLE001
            objects = -1

    rows = 0
    try:
        with global_session(settings) as session:
            rows = int(
                session.execute(
                    text("SELECT count(*) FROM tenants WHERE id = :id"),
                    {"id": str(tenant_id)},
                ).scalar()
                or 0
            )
    except Exception:  # noqa: BLE001
        rows = -1

    return {
        "vectors": chroma.count_if_exists(settings, tenant_id),
        "collection": chroma.existing_collection(settings, tenant_id) is not None,
        "objects": objects,
        "rows": rows,
    }


def _count_objects(settings: Settings, prefix: str) -> int:
    client = asset_store._client(settings)
    total = 0
    pages = client.get_paginator("list_objects_v2").paginate(
        Bucket=settings.assets_s3_bucket, Prefix=prefix
    )
    for page in pages:
        total += len(page.get("Contents", []))
    return total


__all__ = ["External", "Removed", "collect", "leftovers", "purge"]
