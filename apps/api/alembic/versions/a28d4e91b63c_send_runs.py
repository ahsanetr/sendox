"""send runs and sends (M16 FE-5, FE-7)

Revision ID: a28d4e91b63c
Revises: f3c81a7e02d5
Create Date: 2026-11-27 17:10:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a28d4e91b63c"
down_revision: str | None = "f3c81a7e02d5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "sendox_app"
TENANT_SETTING = "app.current_tenant_id"
TENANT_PREDICATE = f"tenant_id = NULLIF(current_setting('{TENANT_SETTING}', true), '')::uuid"


def _protect(table: str) -> None:
    """The same FORCE'd policy every tenant-scoped table carries.

    `sends` holds one row per subscriber per campaign — the single most
    sensitive table in the product once it has real data in it, because it is
    a list of who was emailed what and when. tests/test_rls.py enumerates the
    models and fails if one is missed.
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
        "send_runs",
        sa.Column("message_id", sa.UUID(), nullable=False),
        sa.Column("render_id", sa.UUID(), nullable=True),
        sa.Column("sending_domain_id", sa.UUID(), nullable=True),
        sa.Column("sender", sa.String(length=384), nullable=False),
        sa.Column("subject", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("total", sa.Integer(), nullable=False),
        sa.Column("sent_count", sa.Integer(), nullable=False),
        sa.Column("failed_count", sa.Integer(), nullable=False),
        sa.Column("suppressed_count", sa.Integer(), nullable=False),
        sa.Column("stop_reason", sa.Text(), nullable=False),
        sa.Column("requested_by", sa.UUID(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.ForeignKeyConstraint(["render_id"], ["email_renders.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["sending_domain_id"], ["sending_domains.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["requested_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_send_runs_tenant_id"), "send_runs", ["tenant_id"], unique=False)
    op.create_index(op.f("ix_send_runs_status"), "send_runs", ["status"], unique=False)
    _protect("send_runs")

    op.create_table(
        "sends",
        sa.Column("run_id", sa.UUID(), nullable=False),
        sa.Column("contact_id", sa.UUID(), nullable=True),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("ses_message_id", sa.String(length=128), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.ForeignKeyConstraint(["run_id"], ["send_runs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["contact_id"], ["contacts.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        # The retry path exists to re-send what failed, and the one thing
        # worse than not sending is sending twice. This turns a double
        # dispatch into an error at the moment it is attempted.
        sa.UniqueConstraint("run_id", "email", name="uq_send_run_email"),
    )
    op.create_index(op.f("ix_sends_tenant_id"), "sends", ["tenant_id"], unique=False)
    op.create_index(op.f("ix_sends_status"), "sends", ["status"], unique=False)
    # How an SNS notification in M18 finds the row it is about.
    op.create_index(op.f("ix_sends_ses_message_id"), "sends", ["ses_message_id"], unique=False)
    _protect("sends")


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON sends")
    op.drop_index(op.f("ix_sends_ses_message_id"), table_name="sends")
    op.drop_index(op.f("ix_sends_status"), table_name="sends")
    op.drop_index(op.f("ix_sends_tenant_id"), table_name="sends")
    op.drop_table("sends")

    op.execute("DROP POLICY IF EXISTS tenant_isolation ON send_runs")
    op.drop_index(op.f("ix_send_runs_status"), table_name="send_runs")
    op.drop_index(op.f("ix_send_runs_tenant_id"), table_name="send_runs")
    op.drop_table("send_runs")
