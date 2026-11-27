"""sending domains (M16)

Revision ID: f3c81a7e02d5
Revises: e5b27d4f1a98
Create Date: 2026-11-27 16:30:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "f3c81a7e02d5"
down_revision: str | None = "e5b27d4f1a98"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "sendox_app"
TENANT_SETTING = "app.current_tenant_id"
TENANT_PREDICATE = f"tenant_id = NULLIF(current_setting('{TENANT_SETTING}', true), '')::uuid"


def _protect(table: str) -> None:
    """The same FORCE'd policy every tenant-scoped table carries.

    A sending domain is the identity a brand's mail goes out under. Leaking
    one across tenants would let a workspace address its own campaigns from
    somebody else's authenticated domain, which is the whole threat model this
    module exists inside. tests/test_rls.py enumerates the models and fails if
    one is missed.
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
        "sending_domains",
        sa.Column("domain", sa.String(length=253), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("ses_verified", sa.Boolean(), nullable=False),
        sa.Column("dkim_status", sa.String(length=32), nullable=False),
        sa.Column("dkim_tokens", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("dkim_hosted_zone", sa.String(length=255), nullable=False),
        sa.Column("dns_findings", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("from_address", sa.String(length=320), nullable=True),
        sa.Column("from_name", sa.String(length=128), nullable=True),
        sa.Column("note", sa.Text(), nullable=False),
        sa.Column("last_checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.UUID(), nullable=True),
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
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "domain", name="uq_sending_domain_tenant_domain"),
    )
    op.create_index(
        op.f("ix_sending_domains_tenant_id"), "sending_domains", ["tenant_id"], unique=False
    )
    op.create_index(op.f("ix_sending_domains_domain"), "sending_domains", ["domain"], unique=False)
    op.create_index(op.f("ix_sending_domains_status"), "sending_domains", ["status"], unique=False)
    _protect("sending_domains")


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON sending_domains")
    op.drop_index(op.f("ix_sending_domains_status"), table_name="sending_domains")
    op.drop_index(op.f("ix_sending_domains_domain"), table_name="sending_domains")
    op.drop_index(op.f("ix_sending_domains_tenant_id"), table_name="sending_domains")
    op.drop_table("sending_domains")
