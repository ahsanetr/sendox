"""Nightly database backup to S3.

Railway's managed Postgres has its own backups, and they are inside Railway.
This one is not: it is a `pg_dump` written to a bucket in a different
company's account, which is the only kind that survives losing the Railway
account, a bad migration that is replicated into every snapshot, or a
mistaken project deletion.

Seven days of retention, which is what the scope document says and is the
right trade for a prototype: long enough to notice a corruption, short
enough to cost almost nothing.

The dump is streamed to a temporary file and uploaded, rather than held in
memory. A dump of a database with a hundred thousand rows is not large, but
"not large" is an assumption that expires, and the worker has a memory limit.
"""

from __future__ import annotations

import gzip
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import structlog

from sendox_api.config import Settings

log = structlog.get_logger(__name__)

# A dump that has not finished in this long is a dump that is not going to.
# The alternative is a backup task that never returns and a beat schedule
# that quietly stops firing.
DUMP_TIMEOUT_SECONDS = 900


class BackupUnavailable(RuntimeError):
    """Not configured, or the tools are not installed. Not an error."""


@dataclass(frozen=True)
class Backup:
    key: str
    bytes: int
    took_seconds: float

    def as_dict(self) -> dict[str, object]:
        return {"key": self.key, "bytes": self.bytes, "took_seconds": self.took_seconds}


def _dsn_for_pg_dump(database_url: str) -> str:
    """`pg_dump` speaks libpq, which does not know SQLAlchemy's driver suffix."""
    return database_url.replace("postgresql+psycopg://", "postgresql://")


def _source_url(settings: Settings) -> str:
    """Which database to dump. See `Settings.backup_database_url`."""
    return settings.backup_database_url or settings.database_url


def _major(version: str) -> int | None:
    match = re.match(r"\s*(\d+)", version)
    return int(match.group(1)) if match else None


def _refuse_on_version_mismatch(settings: Settings) -> None:
    """Fail with the two version numbers rather than with libpq's wording.

    A `pg_dump` older than the server aborts and writes nothing. That is the
    right behaviour — a dump taken by a client that does not understand the
    catalogue would be a dump you cannot restore — but the error only reaches
    the worker's stderr in the middle of the night.
    """
    import subprocess

    try:
        client = subprocess.run(
            ["pg_dump", "--version"], capture_output=True, text=True, timeout=30, check=False
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return

    import sqlalchemy

    try:
        engine = sqlalchemy.create_engine(_source_url(settings))
        with engine.connect() as connection:
            server = str(connection.execute(sqlalchemy.text("SHOW server_version")).scalar())
    except Exception:  # noqa: BLE001 - let `pg_dump` report a connection problem
        return

    client_major, server_major = _major(client.split()[-1] if client else ""), _major(server)
    if client_major is None or server_major is None:
        return
    if client_major < server_major:
        raise BackupUnavailable(
            f"pg_dump is version {client_major} but the server is {server_major}; "
            "the dump would abort. Install postgresql-client-"
            f"{server_major} in the image."
        )


def key_for(settings: Settings, when: datetime | None = None) -> str:
    """Where tonight's dump goes.

    Named by timestamp rather than overwritten, because a backup that
    overwrites the previous one restores exactly one failure: the one you
    noticed within a day.
    """
    moment = when or datetime.now(UTC)
    prefix = settings.backup_s3_prefix.strip("/")
    stamp = moment.strftime("%Y/%m/%d/sendox-%Y%m%dT%H%M%SZ.sql.gz")
    return f"{prefix}/{stamp}" if prefix else stamp


def run(settings: Settings) -> Backup:
    """Dump, compress, upload. Raises `BackupUnavailable` when not set up."""
    import time

    if not settings.backup_s3_bucket:
        raise BackupUnavailable("BACKUP_S3_BUCKET is not set")
    if shutil.which("pg_dump") is None:
        raise BackupUnavailable("pg_dump is not installed in this image")

    # `pg_dump` refuses to run against a server newer than itself, and says so
    # rather than producing a short dump — but it says so on stderr at 02:30,
    # where nobody is reading. Checking first turns that into one clear
    # sentence naming both versions.
    _refuse_on_version_mismatch(settings)

    started = time.perf_counter()
    key = key_for(settings)

    with tempfile.TemporaryDirectory() as workspace:
        plain = Path(workspace) / "dump.sql"
        with plain.open("wb") as handle:
            # `--no-owner` and `--no-acl`: the roles on a restore target are
            # not the roles here, and a dump that refuses to restore without
            # them is a dump that refuses to restore.
            done = subprocess.run(
                [
                    "pg_dump",
                    "--no-owner",
                    "--no-acl",
                    "--format=plain",
                    _dsn_for_pg_dump(_source_url(settings)),
                ],
                stdout=handle,
                stderr=subprocess.PIPE,
                timeout=DUMP_TIMEOUT_SECONDS,
                check=False,
            )
        if done.returncode != 0:
            raise RuntimeError(f"pg_dump failed: {done.stderr.decode()[:400]}")

        compressed = Path(workspace) / "dump.sql.gz"
        with plain.open("rb") as source, gzip.open(compressed, "wb") as target:
            shutil.copyfileobj(source, target)

        size = compressed.stat().st_size
        _upload(settings, compressed, key)

    took = round(time.perf_counter() - started, 1)
    log.info("backup.uploaded", key=key, bytes=size, took_seconds=took)
    return Backup(key=key, bytes=size, took_seconds=took)


def _upload(settings: Settings, path: Path, key: str) -> None:
    import boto3

    # Its own credentials, not the ambient ones. The SES key is also in this
    # process's environment and can send mail as the brand; this operation
    # should not be able to.
    client = boto3.client(
        "s3",
        region_name=settings.aws_region,
        aws_access_key_id=settings.backup_aws_access_key_id,
        aws_secret_access_key=settings.backup_aws_secret_access_key,
    )
    with path.open("rb") as handle:
        client.put_object(
            Bucket=settings.backup_s3_bucket,
            Key=key,
            Body=handle,
            ContentType="application/gzip",
            # Belt to the bucket's braces. A lifecycle rule can be edited
            # away; this travels with the object.
            Metadata={"retention-days": str(settings.backup_retention_days)},
        )


def prune(settings: Settings) -> int:
    """Delete dumps past the retention window.

    The bucket's lifecycle rule does this too. This exists because a rule
    that was never created looks exactly like a rule that is working, and
    the count ends up in our own logs where somebody reads it.
    """
    import boto3

    if not settings.backup_s3_bucket:
        raise BackupUnavailable("BACKUP_S3_BUCKET is not set")

    cutoff = datetime.now(UTC).timestamp() - settings.backup_retention_days * 86400
    client = boto3.client(
        "s3",
        region_name=settings.aws_region,
        aws_access_key_id=settings.backup_aws_access_key_id,
        aws_secret_access_key=settings.backup_aws_secret_access_key,
    )

    removed = 0
    pages = client.get_paginator("list_objects_v2").paginate(
        Bucket=settings.backup_s3_bucket, Prefix=settings.backup_s3_prefix.strip("/")
    )
    for page in pages:
        stale = [
            {"Key": item["Key"]}
            for item in page.get("Contents", [])
            if item["LastModified"].timestamp() < cutoff
        ]
        if stale:
            client.delete_objects(Bucket=settings.backup_s3_bucket, Delete={"Objects": stale})
            removed += len(stale)

    log.info("backup.pruned", removed=removed, retention_days=settings.backup_retention_days)
    return removed


def configured(settings: Settings) -> bool:
    return bool(
        settings.backup_s3_bucket
        and settings.backup_aws_access_key_id
        and settings.backup_aws_secret_access_key
    )


__all__ = ["Backup", "BackupUnavailable", "configured", "key_for", "prune", "run"]
