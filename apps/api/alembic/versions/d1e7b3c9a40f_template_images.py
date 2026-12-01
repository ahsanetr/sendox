"""reference designs in the template library

Revision ID: d1e7b3c9a40f
Revises: c92ad471f5e8
Create Date: 2026-12-01 14:20:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d1e7b3c9a40f"
down_revision: str | None = "c92ad471f5e8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "email_templates",
        sa.Column("kind", sa.String(length=20), nullable=False, server_default="archetype"),
    )
    op.add_column("email_templates", sa.Column("image_url", sa.String(length=500), nullable=True))
    op.add_column(
        "email_templates", sa.Column("notes", sa.Text(), nullable=False, server_default="")
    )


def downgrade() -> None:
    op.drop_column("email_templates", "notes")
    op.drop_column("email_templates", "image_url")
    op.drop_column("email_templates", "kind")
