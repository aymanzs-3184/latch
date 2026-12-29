"""clauses base: segmented clauses and classifier labels.

Revision ID: clauses_0001
Revises:
Depends on: core_0001 (FK to documents.id)
Create Date: 2026-09-29
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "clauses_0001"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = ("clauses",)
depends_on: str | Sequence[str] | None = "core_0001"

ENUMS: dict[str, tuple[str, ...]] = {
    "clause_category": (
        "bond",
        "rent_increase",
        "repairs",
        "entry",
        "fees",
        "break_lease",
        "other",
    ),
    "clause_risk": ("ok", "review"),
}


def _enum(name: str) -> postgresql.ENUM:
    return postgresql.ENUM(*ENUMS[name], name=name, create_type=False)


JSONB = postgresql.JSONB(astext_type=sa.Text())


def upgrade() -> None:
    for name, values in ENUMS.items():
        labels = ", ".join(f"'{v}'" for v in values)
        op.execute(f"CREATE TYPE {name} AS ENUM ({labels})")

    op.create_table(
        "clauses",
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("clause_id", sa.String(), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("text_redacted", sa.String(), nullable=False),
        sa.Column("page", sa.Integer(), nullable=True),
        sa.Column("bbox", JSONB, nullable=True),
        sa.Column("item_ref", sa.String(), nullable=True),
        sa.Column("section", sa.String(), nullable=False),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["documents.id"],
            name=op.f("fk_clauses_document_id_documents"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("document_id", "clause_id", name=op.f("pk_clauses")),
        info={"partition": "clauses"},
    )
    op.create_table(
        "clause_labels",
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("clause_id", sa.String(), nullable=False),
        sa.Column("model_id", sa.String(), nullable=False),
        sa.Column("category", _enum("clause_category"), nullable=False),
        sa.Column("risk", _enum("clause_risk"), nullable=False),
        sa.Column("category_scores", JSONB, nullable=False),
        sa.Column("risk_score", sa.Double(), nullable=False),
        sa.ForeignKeyConstraint(
            ["document_id", "clause_id"],
            ["clauses.document_id", "clauses.clause_id"],
            name=op.f("fk_clause_labels_document_id_clauses"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "document_id", "clause_id", "model_id", name=op.f("pk_clause_labels")
        ),
        info={"partition": "clauses"},
    )


def downgrade() -> None:
    op.drop_table("clause_labels")
    op.drop_table("clauses")
    for name in reversed(ENUMS):
        op.execute(f"DROP TYPE {name}")
