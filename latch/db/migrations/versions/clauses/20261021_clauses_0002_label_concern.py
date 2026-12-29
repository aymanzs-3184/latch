"""clauses: a review label's concern code (contract 1.4.0, D30).

Revision ID: clauses_0002
Revises: clauses_0001
Create Date: 2026-10-21

Why: `ClauseLabel.concern` says why a clause is worth asking about, and the report words the
flag by it. The api rebuilds reports from stored labels, so the concern has to be stored too.

A plain nullable string, not a Postgres enum like `category`: the concern list will grow, and
`ConcernCode` validates the value whenever a label is loaded. Existing rows stay NULL, which
the report reads as "no specific concern" (the category's wording), as before.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "clauses_0002"
down_revision: str | Sequence[str] | None = "clauses_0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("clause_labels", sa.Column("concern", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("clause_labels", "concern")
