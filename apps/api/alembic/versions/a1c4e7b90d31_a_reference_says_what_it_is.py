"""a reference says what it is: industry, type, pattern, and whose it is

Nothing could be selected or counted by industry or by email type, because
neither was a column. The December audit of the library had to derive both by
reading slugs and goals — which is how "26 references" survived in the SRS
note when the real number was 14, one industry and eight sale emails.

`provenance`, `source_brand` and `consent` are here for the import flow and
for merchant-approved emails. They are not decoration:

* `consent` defaults to **false**, so an email cannot be shown to another
  workspace until somebody says it may be. A merchant's email is their design
  and their offer.
* `source_brand` is what lets a brand's own emails be kept out of its own
  moodboard. Six of the fourteen references are Louvera's, so an email
  designed for Louvera is otherwise inspired by Louvera.
* `provenance` separates what we curated from what a merchant approved, so
  our own output can be capped as a fraction of any moodboard. Without it the
  learning loop converges on its own habits and nobody can see it happening.

Revision ID: a1c4e7b90d31
Revises: ce8773562e99
Create Date: 2026-12-08 17:05:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# Autogenerate emits postgresql.JSONB / postgresql.ENUM without importing the
# dialect, which fails at runtime inside the container rather than at review
# time. Importing it here means every generated migration has it. Ruff's unused
# import rule is waived for this file in pyproject.toml.
from sqlalchemy.dialects import postgresql

revision: str = "a1c4e7b90d31"
down_revision: str | None = "ce8773562e99"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Empty rather than null for the four descriptive fields: "not tagged yet"
    # and "deliberately blank" are the same thing for a library entry, and a
    # nullable text column would mean every reader handles both.
    op.add_column(
        "email_templates",
        sa.Column("industry", sa.String(length=60), server_default="", nullable=False),
    )
    op.add_column(
        "email_templates",
        sa.Column("email_type", sa.String(length=40), server_default="", nullable=False),
    )
    op.add_column(
        "email_templates",
        sa.Column("layout_pattern", sa.String(length=40), server_default="", nullable=False),
    )
    op.add_column(
        "email_templates",
        sa.Column("why_it_works", sa.Text(), server_default="", nullable=False),
    )
    # Everything that exists today was put there by us.
    op.add_column(
        "email_templates",
        sa.Column("provenance", sa.String(length=20), server_default="curated", nullable=False),
    )
    op.add_column(
        "email_templates",
        sa.Column("source_brand", sa.String(length=120), server_default="", nullable=False),
    )
    # False for every existing row, including ours: the ones we curated are
    # other brands' emails too.
    op.add_column(
        "email_templates",
        sa.Column("consent", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    # Selection reads these two together — "a beauty launch email" — so one
    # index on the pair rather than two.
    op.create_index(
        "ix_email_templates_industry_type",
        "email_templates",
        ["industry", "email_type"],
    )


def downgrade() -> None:
    op.drop_index("ix_email_templates_industry_type", table_name="email_templates")
    op.drop_column("email_templates", "consent")
    op.drop_column("email_templates", "source_brand")
    op.drop_column("email_templates", "provenance")
    op.drop_column("email_templates", "why_it_works")
    op.drop_column("email_templates", "layout_pattern")
    op.drop_column("email_templates", "email_type")
    op.drop_column("email_templates", "industry")
