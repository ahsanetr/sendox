"""email renders (M11)

Revision ID: d4a16c5b9e73
Revises: c93b1f0a74d2
Create Date: 2026-11-27 10:20:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "d4a16c5b9e73"
down_revision: str | None = "c93b1f0a74d2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "sendox_app"
TENANT_SETTING = "app.current_tenant_id"
TENANT_PREDICATE = f"tenant_id = NULLIF(current_setting('{TENANT_SETTING}', true), '')::uuid"


def _protect(table: str) -> None:
    """The same FORCE'd policy every tenant-scoped table carries.

    A render holds the brand's finished email — its words, its colours and its
    products — so it is no more shareable than the copy it was built from.
    tests/test_rls.py enumerates the models and fails if one is missed.
    """
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY tenant_isolation ON {table} "
        f"USING ({TENANT_PREDICATE}) WITH CHECK ({TENANT_PREDICATE})"
    )
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO {APP_ROLE}")


def upgrade() -> None:
    op.create_table(
        "email_renders",
        sa.Column("message_id", sa.UUID(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("layout_id", sa.String(length=64), nullable=False),
        sa.Column("layout_version", sa.Integer(), nullable=False),
        sa.Column("chosen_by", sa.String(length=16), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("confidence", sa.String(length=16), nullable=False),
        sa.Column("mjml", sa.Text(), nullable=False),
        sa.Column("html", sa.Text(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("html_bytes", sa.Integer(), nullable=False),
        sa.Column("styling", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("products", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("warnings", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("prompt_log_id", sa.UUID(), nullable=True),
        sa.Column("rendered_by", sa.UUID(), nullable=True),
        sa.Column("rendered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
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
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["message_id"], ["messages.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["prompt_log_id"], ["prompt_logs.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["rendered_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        # One version number per message. Two renders racing for version 2
        # would otherwise both succeed and the history would be a lie.
        sa.UniqueConstraint("message_id", "version", name="uq_email_render_message_version"),
    )
    op.create_index(
        op.f("ix_email_renders_tenant_id"), "email_renders", ["tenant_id"], unique=False
    )
    _protect("email_renders")


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON email_renders")
    op.drop_index(op.f("ix_email_renders_tenant_id"), table_name="email_renders")
    op.drop_table("email_renders")
