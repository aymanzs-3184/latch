"""legal base: act versions, sections, derived section intervals.

Revision ID: legal_0001
Revises:
Create Date: 2026-09-29

Creates the `vector` (Phase 2 legal_chunks) and `btree_gist` (no_overlap exclusion)
extensions now so nobody has to add extensions later. Downgrade leaves them installed.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "legal_0001"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = ("legal",)
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.execute("CREATE EXTENSION IF NOT EXISTS btree_gist")

    op.create_table(
        "act_sections",
        sa.Column("act_id", sa.String(), nullable=False),
        sa.Column("version_no", sa.Integer(), nullable=False),
        sa.Column("section_id", sa.String(), nullable=False),
        sa.Column("heading", sa.String(), nullable=False),
        sa.Column("body", sa.String(), nullable=False),
        sa.Column("text_sha", sa.String(), nullable=False),
        sa.PrimaryKeyConstraint("act_id", "version_no", "section_id", name=op.f("pk_act_sections")),
        info={"partition": "legal"},
    )
    op.create_table(
        "act_versions",
        sa.Column("act_id", sa.String(), nullable=False),
        sa.Column("version_no", sa.Integer(), nullable=False),
        sa.Column("effective_from", sa.Date(), nullable=False),
        sa.Column("effective_to", sa.Date(), nullable=True),  # exclusive
        sa.Column("source_url", sa.String(), nullable=False),
        sa.Column("retrieved_at", postgresql.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("sha256", sa.String(), nullable=False),
        sa.PrimaryKeyConstraint("act_id", "version_no", name=op.f("pk_act_versions")),
        info={"partition": "legal"},
    )
    op.create_table(
        "section_intervals",
        sa.Column("act_id", sa.String(), nullable=False),
        sa.Column("section_id", sa.String(), nullable=False),
        sa.Column("valid_from", sa.Date(), nullable=False),
        sa.Column("valid_to", sa.Date(), nullable=True),  # exclusive; NULL = current
        sa.Column("text_sha", sa.String(), nullable=False),
        sa.Column("first_ver", sa.Integer(), nullable=False),
        sa.Column("last_ver", sa.Integer(), nullable=False),
        postgresql.ExcludeConstraint(
            (sa.column("act_id"), "="),
            (sa.column("section_id"), "="),
            (sa.text("daterange(valid_from, valid_to, '[)')"), "&&"),
            using="gist",
            name="no_overlap",
        ),
        sa.PrimaryKeyConstraint(
            "act_id", "section_id", "valid_from", name=op.f("pk_section_intervals")
        ),
        info={"partition": "legal"},
    )
    op.create_index(
        "ix_section_intervals_lookup",
        "section_intervals",
        ["act_id", "section_id", "valid_from"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_section_intervals_lookup", table_name="section_intervals")
    op.drop_table("section_intervals")
    op.drop_table("act_versions")
    op.drop_table("act_sections")
