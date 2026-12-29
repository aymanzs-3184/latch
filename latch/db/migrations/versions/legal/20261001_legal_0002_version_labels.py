"""legal: key versions by label, not by number.

Revision ID: legal_0002
Revises: legal_0001
Create Date: 2026-10-01

Why: the Victorian legislation site numbers the Act's versions 010-114 with 17 numbers
missing and one lettered version, 079A. `version_no` as an integer primary key cannot hold
079A, and silently maps it onto 079 — a different consolidation four months earlier.

So `version_label` (the site's own string) joins the primary key of `act_versions` and
`act_sections`, and `version_no` stays as an ordinary integer column for ordering and for
`Citation.act_version`, which the frozen contract types as `int`. `section_intervals`
likewise records first/last version as labels.

Also adds `act_versions.document_url`: the file actually downloaded, which is not derivable
from the version page URL (the real links carry a UUID prefix).

The tables are derived data, rebuilt by `python -m latch.legal ingest` + `derive`, so this
migration recreates them rather than trying to convert rows in place. Downgrade restores
the integer-keyed shape.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "legal_0002"
down_revision: str | Sequence[str] | None = "legal_0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Derived tables: drop and recreate rather than convert. `ingest` + `derive` rebuild
    # them from data/legal/raw in a couple of minutes.
    op.drop_table("section_intervals")
    op.drop_table("act_sections")
    op.drop_table("act_versions")

    op.create_table(
        "act_versions",
        sa.Column("act_id", sa.String(), nullable=False),
        sa.Column("version_label", sa.String(), nullable=False),
        sa.Column("version_no", sa.Integer(), nullable=False),
        sa.Column("effective_from", sa.Date(), nullable=False),
        sa.Column("effective_to", sa.Date(), nullable=True),  # exclusive
        sa.Column("source_url", sa.String(), nullable=False),
        sa.Column("document_url", sa.String(), nullable=False),
        sa.Column("retrieved_at", postgresql.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("sha256", sa.String(), nullable=False),
        sa.PrimaryKeyConstraint("act_id", "version_label", name=op.f("pk_act_versions")),
        info={"partition": "legal"},
    )
    op.create_table(
        "act_sections",
        sa.Column("act_id", sa.String(), nullable=False),
        sa.Column("version_label", sa.String(), nullable=False),
        sa.Column("section_id", sa.String(), nullable=False),
        sa.Column("heading", sa.String(), nullable=False),
        sa.Column("body", sa.String(), nullable=False),
        sa.Column("text_sha", sa.String(), nullable=False),
        sa.PrimaryKeyConstraint(
            "act_id", "version_label", "section_id", name=op.f("pk_act_sections")
        ),
        info={"partition": "legal"},
    )
    op.create_table(
        "section_intervals",
        sa.Column("act_id", sa.String(), nullable=False),
        sa.Column("section_id", sa.String(), nullable=False),
        sa.Column("valid_from", sa.Date(), nullable=False),
        sa.Column("valid_to", sa.Date(), nullable=True),  # exclusive; NULL = current
        sa.Column("text_sha", sa.String(), nullable=False),
        sa.Column("first_ver", sa.String(), nullable=False),
        sa.Column("last_ver", sa.String(), nullable=False),
        postgresql.ExcludeConstraint(
            (sa.column("act_id"), "="),
            (sa.column("section_id"), "="),
            (sa.literal_column("daterange(valid_from, valid_to, '[)')"), "&&"),
            name="no_overlap",
            using="gist",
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
    )


def downgrade() -> None:
    op.drop_index("ix_section_intervals_lookup", table_name="section_intervals")
    op.drop_table("section_intervals")
    op.drop_table("act_sections")
    op.drop_table("act_versions")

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
        sa.Column("effective_to", sa.Date(), nullable=True),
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
        sa.Column("valid_to", sa.Date(), nullable=True),
        sa.Column("text_sha", sa.String(), nullable=False),
        sa.Column("first_ver", sa.Integer(), nullable=False),
        sa.Column("last_ver", sa.Integer(), nullable=False),
        postgresql.ExcludeConstraint(
            (sa.column("act_id"), "="),
            (sa.column("section_id"), "="),
            (sa.literal_column("daterange(valid_from, valid_to, '[)')"), "&&"),
            name="no_overlap",
            using="gist",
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
    )
