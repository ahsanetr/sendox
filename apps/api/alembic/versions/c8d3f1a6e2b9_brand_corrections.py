"""brand corrections: the merchant's own version of what Sendox observed

Revision ID: c8d3f1a6e2b9
Revises: b4e7a2c9d1f6
Create Date: 2026-12-05 09:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "c8d3f1a6e2b9"
down_revision: str | None = "b4e7a2c9d1f6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Empty for everyone: no correction means "use what Sendox observed",
    # which is what every workspace did before this column existed.
    op.add_column(
        "brand_profiles",
        sa.Column(
            "corrections",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )


def downgrade() -> None:
    op.drop_column("brand_profiles", "corrections")
