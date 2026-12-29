"""legal: legal_chunks, the retrieval index (retrieval.md "Table").

Revision ID: legal_0003
Revises: legal_0002
Create Date: 2026-10-05

Derived data, rebuilt by `python -m latch.retrieval index` from `section_intervals` +
`act_sections`, so downgrade simply drops it. The `vector` extension was created in
legal_0001. `ix_legal_chunks_identity` makes a chunk unique per (section, interval, piece),
which is what an incremental refresh matches on.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

revision: str = "legal_0003"
down_revision: str | Sequence[str] | None = "legal_0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "legal_chunks",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("act_id", sa.String(), nullable=False),
        sa.Column("section_id", sa.String(), nullable=False),
        sa.Column("text_sha", sa.String(), nullable=False),
        sa.Column("valid_from", sa.Date(), nullable=False),
        sa.Column("valid_to", sa.Date(), nullable=True),  # exclusive; NULL = in force
        sa.Column("chunk_ix", sa.Integer(), nullable=False),
        sa.Column("heading", sa.String(), nullable=False),
        sa.Column("body", sa.String(), nullable=False),
        sa.Column("content_sha", sa.String(), nullable=False),
        sa.Column(
            "tsv",
            postgresql.TSVECTOR(),
            sa.Computed(
                "setweight(to_tsvector('english', heading), 'A') || to_tsvector('english', body)",
                persisted=True,
            ),
            nullable=True,
        ),
        sa.Column("embedding", Vector(384), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_legal_chunks")),
        info={"partition": "legal"},
    )
    op.create_index("ix_legal_chunks_tsv", "legal_chunks", ["tsv"], postgresql_using="gin")
    op.create_index(
        "ix_legal_chunks_embedding",
        "legal_chunks",
        ["embedding"],
        postgresql_using="hnsw",
        postgresql_with={"m": 16, "ef_construction": 64},
        postgresql_ops={"embedding": "vector_cosine_ops"},
    )
    op.create_index("ix_legal_chunks_validity", "legal_chunks", ["valid_from", "valid_to"])
    op.create_index(
        "ix_legal_chunks_identity",
        "legal_chunks",
        ["act_id", "section_id", "valid_from", "chunk_ix"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_table("legal_chunks")  # drops its indexes with it
