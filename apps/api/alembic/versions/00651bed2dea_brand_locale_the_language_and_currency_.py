"""brand locale: the language and currency a brand sells in

Revision ID: 00651bed2dea
Revises: c8d3f1a6e2b9
Create Date: 2026-12-07 17:50:17.681407
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# Autogenerate emits postgresql.JSONB / postgresql.ENUM without importing the
# dialect, which fails at runtime inside the container rather than at review
# time. Importing it here means every generated migration has it. Ruff's unused
# import rule is waived for this file in pyproject.toml.
from sqlalchemy.dialects import postgresql

revision: str = "00651bed2dea"
down_revision: str | None = "c8d3f1a6e2b9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # What the crawl read, replaced whole each time, with its provenance.
    op.add_column(
        "brand_profiles",
        sa.Column(
            "locale_observed",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default="{}",
        ),
    )
    # What the merchant stated. Nullable because unknown and empty are the
    # same thing here, and a re-crawl must never overwrite one of these.
    op.add_column("brand_profiles", sa.Column("language", sa.String(length=16), nullable=True))
    op.add_column("brand_profiles", sa.Column("currency", sa.String(length=3), nullable=True))
    op.add_column("brand_profiles", sa.Column("display_name", sa.String(length=200), nullable=True))
    op.add_column("brand_profiles", sa.Column("sender_name", sa.String(length=200), nullable=True))
    op.add_column("brand_profiles", sa.Column("sender_email", sa.String(length=320), nullable=True))
    op.add_column("brand_profiles", sa.Column("footer_text", sa.Text(), nullable=True))


def downgrade() -> None:
    for column in (
        "footer_text",
        "sender_email",
        "sender_name",
        "display_name",
        "currency",
        "language",
        "locale_observed",
    ):
        op.drop_column("brand_profiles", column)
