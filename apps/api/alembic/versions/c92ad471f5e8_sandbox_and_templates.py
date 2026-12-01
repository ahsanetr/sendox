"""sandbox workspaces and the shared template library

Revision ID: c92ad471f5e8
Revises: b71fc93a8d02
Create Date: 2026-12-01 12:40:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c92ad471f5e8"
down_revision: str | None = "b71fc93a8d02"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "sendox_app"


def upgrade() -> None:
    # A workspace built from a brand's public pages, which may never send.
    op.add_column(
        "tenants",
        sa.Column("sandbox", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )
    op.add_column("tenants", sa.Column("source_url", sa.String(length=500), nullable=True))

    op.create_table(
        "email_templates",
        sa.Column("slug", sa.String(length=80), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("goal", sa.Text(), nullable=False),
        sa.Column("when_to_use", sa.Text(), nullable=False),
        sa.Column("pitfall", sa.Text(), nullable=False),
        sa.Column("layout_id", sa.String(length=40), nullable=False),
        sa.Column("subject_examples", sa.dialects.postgresql.JSONB(), nullable=False),
        sa.Column("structure", sa.dialects.postgresql.JSONB(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        # The unique index on slug below is the constraint; a second explicit
        # UniqueConstraint would be the same thing twice.
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_email_templates_slug"), "email_templates", ["slug"], unique=True)

    # SELECT and nothing else.
    #
    # The REVOKE is the part that does the work. This schema has a default-ACL
    # entry granting `sendox_app` arwd on every table created in it, so a bare
    # GRANT SELECT here changes nothing — the role already had INSERT, UPDATE
    # and DELETE before this migration ran. Checked, after asserting the
    # opposite in a docstring.
    #
    # These rows are ours, identical for every workspace, and seeded by the
    # owner. No tenant session has any business writing them, so the privilege
    # is removed rather than merely left unused by the current routers.
    op.execute(f"GRANT SELECT ON email_templates TO {APP_ROLE}")
    op.execute(f"REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON email_templates FROM {APP_ROLE}")


def downgrade() -> None:
    op.execute(f"REVOKE ALL ON email_templates FROM {APP_ROLE}")
    op.drop_index(op.f("ix_email_templates_slug"), table_name="email_templates")
    op.drop_table("email_templates")
    op.drop_column("tenants", "source_url")
    op.drop_column("tenants", "sandbox")
