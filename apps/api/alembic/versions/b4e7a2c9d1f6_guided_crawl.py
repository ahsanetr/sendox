"""guided crawl: a page's role, and what the home page states

Revision ID: b4e7a2c9d1f6
Revises: 162ac41293cf
Create Date: 2026-12-03 10:20:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# Autogenerate emits postgresql.JSONB / postgresql.ENUM without importing the
# dialect, which fails at runtime inside the container rather than at review
# time. Importing it here means every generated migration has it. Ruff's unused
# import rule is waived for this file in pyproject.toml.
from sqlalchemy.dialects import postgresql

revision: str = "b4e7a2c9d1f6"
down_revision: str | None = "162ac41293cf"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Nullable, with no backfill: a page read before the crawl was planned has
    # no role, and inventing one from its URL would claim a decision nobody
    # made. The next crawl fills it in.
    op.add_column("brand_pages", sa.Column("role", sa.String(length=32), nullable=True))
    op.add_column(
        "brand_profiles",
        sa.Column(
            "site_facts",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )


def downgrade() -> None:
    op.drop_column("brand_profiles", "site_facts")
    op.drop_column("brand_pages", "role")
