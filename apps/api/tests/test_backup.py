"""The nightly dump to S3.

Railway's managed Postgres has its own backups and they are inside Railway.
This one is not — which is the only kind that survives losing the account, a
bad migration replicated into every snapshot, or a deleted project.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from sendox_api.config import Settings
from sendox_api.services import backup


def configured(**overrides: object) -> Settings:
    return Settings(
        env="test",
        backup_s3_bucket="sendox-backups",
        backup_aws_access_key_id="AKIAEXAMPLE",
        backup_aws_secret_access_key="secret",
        **overrides,  # type: ignore[arg-type]
    )


def test_a_dump_is_named_by_the_moment_it_was_taken() -> None:
    """Never overwritten. A backup that replaces the previous one restores
    exactly one failure: the one noticed within a day."""
    when = datetime(2026, 12, 2, 2, 30, tzinfo=UTC)
    key = backup.key_for(configured(), when)
    assert key == "pg/2026/12/02/sendox-20261202T023000Z.sql.gz"


def test_the_prefix_is_optional() -> None:
    key = backup.key_for(configured(backup_s3_prefix=""), datetime(2026, 1, 1, tzinfo=UTC))
    assert key.startswith("2026/01/01/")


def test_pg_dump_is_given_a_dsn_it_understands() -> None:
    """`pg_dump` speaks libpq, which has never heard of SQLAlchemy's driver
    suffix and fails with an unhelpful parse error on it."""
    dsn = backup._dsn_for_pg_dump("postgresql+psycopg://u:p@host:5432/db")
    assert dsn == "postgresql://u:p@host:5432/db"


def test_an_unconfigured_workspace_is_not_an_error() -> None:
    """A laptop has no bucket, and a schedule that errors every night trains
    everybody to ignore it."""
    assert backup.configured(Settings(env="test")) is False


def test_half_configured_counts_as_unconfigured() -> None:
    """A bucket with no key fails at upload time, in the dark, after paying
    for the dump."""
    assert backup.configured(Settings(env="test", backup_s3_bucket="b")) is False


def test_it_refuses_rather_than_guessing_when_there_is_no_bucket() -> None:
    with pytest.raises(backup.BackupUnavailable, match="BACKUP_S3_BUCKET"):
        backup.run(Settings(env="test"))


def test_retention_defaults_to_the_documented_week() -> None:
    assert Settings(env="test").backup_retention_days == 7
