"""tracked links and tracking events (M17)

Revision ID: b71fc93a8d02
Revises: a28d4e91b63c
Create Date: 2026-11-27 19:05:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b71fc93a8d02"
down_revision: str | None = "a28d4e91b63c"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "sendox_app"
TENANT_SETTING = "app.current_tenant_id"
TENANT_PREDICATE = f"tenant_id = NULLIF(current_setting('{TENANT_SETTING}', true), '')::uuid"


def _protect(table: str) -> None:
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY tenant_isolation ON {table} "
        f"USING ({TENANT_PREDICATE}) WITH CHECK ({TENANT_PREDICATE})"
    )
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO {APP_ROLE}")


def upgrade() -> None:
    op.create_table(
        "tracked_links",
        sa.Column("render_id", sa.UUID(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("label", sa.String(length=200), nullable=False),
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
        sa.ForeignKeyConstraint(["render_id"], ["email_renders.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        # A position must mean one destination for the life of the render, or a
        # click URL in an email sent last month resolves somewhere new.
        sa.UniqueConstraint("render_id", "position", name="uq_tracked_link_position"),
    )
    op.create_index(op.f("ix_tracked_links_tenant_id"), "tracked_links", ["tenant_id"])
    op.create_index(op.f("ix_tracked_links_render_id"), "tracked_links", ["render_id"])
    _protect("tracked_links")

    op.create_table(
        "tracking_events",
        sa.Column("send_id", sa.UUID(), nullable=False),
        sa.Column("kind", sa.String(length=8), nullable=False),
        sa.Column("link_id", sa.UUID(), nullable=True),
        sa.Column("machine", sa.Boolean(), nullable=False),
        sa.Column("user_agent", sa.String(length=512), nullable=False),
        sa.Column("client_network", sa.String(length=64), nullable=False),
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
        sa.ForeignKeyConstraint(["send_id"], ["sends.id"], ondelete="CASCADE"),
        # A deleted link must not delete the click. That a recipient clicked is
        # a fact; which link they clicked is a lookup that may go missing.
        sa.ForeignKeyConstraint(["link_id"], ["tracked_links.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_tracking_events_tenant_id"), "tracking_events", ["tenant_id"])
    op.create_index(op.f("ix_tracking_events_send_id"), "tracking_events", ["send_id"])
    op.create_index(op.f("ix_tracking_events_kind"), "tracking_events", ["kind"])
    op.create_index(op.f("ix_tracking_events_machine"), "tracking_events", ["machine"])
    _protect("tracking_events")


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON tracking_events")
    op.drop_index(op.f("ix_tracking_events_machine"), table_name="tracking_events")
    op.drop_index(op.f("ix_tracking_events_kind"), table_name="tracking_events")
    op.drop_index(op.f("ix_tracking_events_send_id"), table_name="tracking_events")
    op.drop_index(op.f("ix_tracking_events_tenant_id"), table_name="tracking_events")
    op.drop_table("tracking_events")

    op.execute("DROP POLICY IF EXISTS tenant_isolation ON tracked_links")
    op.drop_index(op.f("ix_tracked_links_render_id"), table_name="tracked_links")
    op.drop_index(op.f("ix_tracked_links_tenant_id"), table_name="tracked_links")
    op.drop_table("tracked_links")
