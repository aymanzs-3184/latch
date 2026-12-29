"""Partition `clauses` (depends on `core`): segmented clauses and labels.
Owner: classifier (bundle C)."""

from typing import Any
from uuid import UUID

from sqlalchemy import ForeignKey, ForeignKeyConstraint
from sqlalchemy.orm import Mapped, mapped_column

from latch.contracts import ClauseCategory, Risk
from latch.db.base import Base, partition, pg_enum


class ClauseRow(Base):
    __tablename__ = "clauses"
    __table_args__ = partition("clauses")
    document_id: Mapped[UUID] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), primary_key=True
    )
    clause_id: Mapped[str] = mapped_column(primary_key=True)
    ordinal: Mapped[int]
    text_redacted: Mapped[str]
    page: Mapped[int | None]
    bbox: Mapped[dict[str, Any] | None]
    item_ref: Mapped[str | None]
    section: Mapped[str]


class ClauseLabelRow(Base):
    __tablename__ = "clause_labels"
    __table_args__ = partition(
        "clauses",
        ForeignKeyConstraint(
            ["document_id", "clause_id"],
            ["clauses.document_id", "clauses.clause_id"],
            ondelete="CASCADE",
        ),
    )
    document_id: Mapped[UUID] = mapped_column(primary_key=True)
    clause_id: Mapped[str] = mapped_column(primary_key=True)
    model_id: Mapped[str] = mapped_column(primary_key=True)
    category: Mapped[ClauseCategory] = mapped_column(pg_enum(ClauseCategory, "clause_category"))
    risk: Mapped[Risk] = mapped_column(pg_enum(Risk, "clause_risk"))
    category_scores: Mapped[dict[str, Any]]
    risk_score: Mapped[float]
    # ConcernCode value (contract 1.4.0); a plain string so the list can grow without an
    # enum migration. NULL = no specific concern.
    concern: Mapped[str | None]
